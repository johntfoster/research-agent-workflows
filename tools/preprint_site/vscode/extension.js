// Preprint Preview: starts a paper's live HTML preview (start_preview.py) and
// opens it in VS Code's Simple Browser, and delivers questions asked in the
// preview (select text -> Ask) to the agent terminal or chat you used last.
// Installed once per machine by install_vscode_extension.py; active in any
// workspace that holds the shared workflow core's preprint-site tools.
//
// It signs this window in to the same session registry as the Claude Code hooks
// (ask_router.py), so one rule decides across both:
// the most recent activity wins. Claiming goes through the router, under the
// same locks, so a question is delivered once.
//
// Activity this window can see: switching to a terminal that runs an agent
// (claude, codex, copilot, ...), activating a Codex chat tab, or picking a
// target from the status-bar item. Chats docked in a side bar are not visible
// to extensions: pin them from the status-bar item. Activating a Claude Code
// tab makes this window step aside: Claude Code's own hooks deliver there and
// wake the session without a key press.
"use strict";

const vscode = require("vscode");
const cp = require("child_process");
const fs = require("fs");
const path = require("path");

const AGENT_RE = /(^|[\/\s])(claude|codex|copilot|gemini|aider)(\s|$|\.js)/i;
const CLAUDE_VIEW_RE = /claude/i;
const CODEX_VIEW_RE = /chatgpt|codex/i;

let log, statusItem, root, tools, router, sid, inbox;
let startedPreview = false;
let target = null;          // {kind: 'terminal'|'codex-tab'|'codex-panel'|'copilot'|'claude-hooks', ...}
let lastSig = "", lastCheck = 0, busy = false;

let logFile = null;
function note(msg) {
  const line = `[${new Date().toLocaleTimeString()}] ${msg}`;
  log.appendLine(line);
  if (logFile) try { fs.appendFileSync(logFile, `${sid} ${line}\n`); } catch (e) { /* ignore */ }
}

// Resolve to the promise's value, or reject after ms: a command that never returns must not stall delivery.
function within(ms, promise, what) {
  return Promise.race([promise, new Promise((_, rej) => setTimeout(() => rej(new Error(`${what} did not finish in ${ms} ms`)), ms))]);
}
const cmd = (id, ...args) => within(4000, Promise.resolve(vscode.commands.executeCommand(id, ...args)), id);

function runTool(script, args, timeout = 10000) {
  const py = vscode.workspace.getConfiguration("preprintPreview").get("python", "python3");
  return new Promise((resolve) => {
    cp.execFile(py, [path.join(tools, script), ...args], { cwd: root, env: { ...process.env, PREPRINT_SITE_ROOT: root }, timeout },
      (err, stdout, stderr) => {
        if (err) note(`${script} ${args[0] || ""} failed: ${err.message} ${stderr || ""}`.trim());
        resolve(err ? null : stdout);
      });
  });
}
const runRouter = (args) => runTool("ask_router.py", args);

// ------------------------------------------------------------- preview
async function startPreview(open) {
  const out = await runTool("start_preview.py", ["--json"], 60000);
  if (!out) {
    vscode.window.showWarningMessage("The live preview did not start: see Preprint Preview: Show Log.");
    return;
  }
  const state = JSON.parse(out);
  startedPreview = startedPreview || state.started;
  note(`preview ${state.started ? "started" : "already running"} at ${state.url}`);
  if (open) await cmd("simpleBrowser.show", state.url).catch((e) => note(e.message));
}

// ------------------------------------------------------------ processes
function children() {
  const kids = new Map();
  for (const d of fs.readdirSync("/proc")) {
    if (!/^\d+$/.test(d)) continue;
    try {
      const stat = fs.readFileSync(`/proc/${d}/stat`, "utf8");
      const ppid = Number(stat.slice(stat.lastIndexOf(")") + 2).split(" ")[1]);
      if (!kids.has(ppid)) kids.set(ppid, []);
      kids.get(ppid).push(Number(d));
    } catch (e) { /* process exited */ }
  }
  return kids;
}

// Name of the agent running in a terminal, or null for a plain shell.
async function agentIn(terminal) {
  let pid;
  try { pid = await terminal.processId; } catch (e) { return null; }
  if (!pid) return null;
  const kids = children();
  const stack = [...(kids.get(pid) || [])];
  while (stack.length) {
    const p = stack.pop();
    try {
      const cmd = fs.readFileSync(`/proc/${p}/cmdline`, "utf8").replace(/\0/g, " ");
      const m = AGENT_RE.exec(cmd);
      if (m) return m[2].toLowerCase();
    } catch (e) { /* gone */ }
    stack.push(...(kids.get(p) || []));
  }
  return null;
}

// --------------------------------------------------------------- target
function describe(t) {
  if (!t) return "nowhere";
  if (t.kind === "terminal") return `terminal "${t.terminal.name}" (${t.agent})`;
  if (t.kind === "codex-tab") return `Codex tab "${t.label}"`;
  return { "claude-hooks": "Claude Code (its hooks)", "codex-panel": "Codex side bar", copilot: "Copilot Chat" }[t.kind];
}

async function setTarget(t, why) {
  target = t;
  statusItem.text = `$(comment-discussion) Ask → ${t ? describe(t).replace(/ \(.*\)$/, "") : "off"}`;
  statusItem.tooltip = `Preview questions go to: ${describe(t)}${why ? "\n(" + why + ")" : ""}\nClick to choose.`;
  note(`target: ${describe(t)}${why ? " — " + why : ""}`);
  const deliverHere = t && t.kind !== "claude-hooks";
  await runRouter(deliverHere ? ["--register", sid, "--pid", String(process.pid), "--active", "--target", describe(t)]
                     : ["--register", sid, "--pid", String(process.pid), "--idle"]);
}

function tabTarget(tab) {
  if (!tab || !tab.input) return null;
  const vt = tab.input.viewType || "";
  if (!(tab.input instanceof vscode.TabInputWebview || tab.input instanceof vscode.TabInputCustom)) return null;
  if (CLAUDE_VIEW_RE.test(vt)) return { kind: "claude-hooks", label: tab.label, viewType: vt };
  if (CODEX_VIEW_RE.test(vt)) return { kind: "codex-tab", label: tab.label, viewType: vt };
  return null;
}

function findTab(t) {
  for (const g of vscode.window.tabGroups.all)
    for (const [i, tab] of g.tabs.entries())
      if (tab.label === t.label && (tab.input && tab.input.viewType) === t.viewType) return { group: g, index: i, tab };
  return null;
}

async function onTerminal(terminal, why) {
  if (!terminal) return;
  const agent = await agentIn(terminal);
  if (agent === "claude") await setTarget({ kind: "claude-hooks" }, why + " (claude: its hooks deliver)");
  else if (agent) await setTarget({ kind: "terminal", terminal, agent }, why);
}

// ------------------------------------------------------------- delivery
async function stillValid(t) {
  if (!t) return false;
  if (t.kind === "terminal") return vscode.window.terminals.includes(t.terminal) && !!(await agentIn(t.terminal));
  if (t.kind === "codex-tab") return !!findTab(t);
  return true;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function pasteIntoFocus(text) {
  await vscode.env.clipboard.writeText(text);
  await sleep(150);
  await cmd("editor.action.clipboardPasteAction");
}

async function revealTab(t) {
  const hit = findTab(t);
  if (!hit) return false;
  const n = hit.group.viewColumn;
  const names = ["First", "Second", "Third", "Fourth", "Fifth", "Sixth", "Seventh", "Eighth"];
  if (n >= 1 && n <= 8) await cmd(`workbench.action.focus${names[n - 1]}EditorGroup`);
  await cmd("workbench.action.openEditorAtIndex", hit.index);
  await sleep(250);
  return true;
}

async function deliver(t, text) {
  note(`delivering to ${describe(t)}`);
  if (t.kind === "terminal") {
    t.terminal.show(false);
    // Bracketed paste: the agent's input box takes the whole multi-line prompt as one paste.
    t.terminal.sendText("\x1b[200~" + text.replace(/\n+$/, "") + "\x1b[201~", false);
    if (vscode.workspace.getConfiguration("preprintPreview").get("submitInTerminal", true)) {
      await sleep(300);
      t.terminal.sendText("\r", false);
    }
    return;
  }
  if (t.kind === "copilot") {
    await cmd("workbench.action.chat.open", { query: text, isPartialQuery: true });
    return;
  }
  if (t.kind === "codex-panel") {
    // A side-bar webview cannot be typed into from outside: open it and leave the prompt on the clipboard.
    await vscode.env.clipboard.writeText(text);
    try { await cmd("chatgpt.openSidebar"); } catch (e) { note(e.message); }
    vscode.window.showInformationMessage("Preview question copied: paste it into Codex (Ctrl+V) and press Enter.");
    return;
  }
  if (t.kind === "codex-tab") await revealTab(t);
  await sleep(250);
  await pasteIntoFocus(text);
  vscode.window.setStatusBarMessage("Preview question pasted: press Enter to send", 8000);
}

async function poll() {
  if (busy || !target || target.kind === "claude-hooks") return;
  let sig = "";
  try { const st = fs.statSync(inbox); sig = `${st.mtimeMs}:${st.size}`; } catch (e) { return; }
  const now = Date.now();
  if (sig === lastSig && now - lastCheck < 15000) return;
  lastSig = sig; lastCheck = now;
  busy = true;
  try {
    if (!(await stillValid(target))) { note(`${describe(target)} is gone`); await setTarget(null, "target closed"); return; }
    const out = await runRouter(["--claim-for", sid]);
    const rows = out ? JSON.parse(out) : [];
    if (!rows.length) return;
    const text = rows.map((r) => r.prompt.trimEnd()).join("\n\n");
    try {
      await within(15000, deliver(target, text), "delivery");
      note(`delivered ${rows.map((r) => r.id).join(", ")}`);
    } catch (e) {
      // Give the questions back and step aside, so another session can take them.
      note(`delivery to ${describe(target)} failed (${e.message}); requeued, stepping aside`);
      await runRouter(["--requeue", rows.map((r) => r.id).join(",")]);
      await setTarget(null, "delivery failed");
      vscode.window.showWarningMessage(`Preview question could not be delivered; it went back to the queue.`);
    }
  } catch (e) {
    note(`poll failed: ${e.message}`);
  } finally {
    busy = false;
  }
}

// ----------------------------------------------------------- choose UI
async function choose() {
  const items = [];
  for (const term of vscode.window.terminals) {
    const agent = await agentIn(term);
    if (agent && agent !== "claude") items.push({ label: `$(terminal) ${term.name}`, description: agent, t: { kind: "terminal", terminal: term, agent } });
  }
  for (const g of vscode.window.tabGroups.all)
    for (const tab of g.tabs) { const t = tabTarget(tab); if (t) items.push({ label: `$(window) ${tab.label}`, description: "chat tab", t }); }
  items.push({ label: "$(comment) Claude Code", description: "its hooks deliver and wake the session you typed in last", t: { kind: "claude-hooks" } });
  items.push({ label: "$(comment) Codex side bar", t: { kind: "codex-panel" } });
  items.push({ label: "$(copilot) Copilot Chat", description: "fills the chat input", t: { kind: "copilot" } });
  items.push({ label: "$(circle-slash) Stop receiving in this window", t: null });
  const pick = await vscode.window.showQuickPick(items, { placeHolder: `Preview questions now go to: ${describe(target)}` });
  if (pick) await setTarget(pick.t, "chosen");
}

// ------------------------------------------------------------ activate
async function activate(context) {
  log = vscode.window.createOutputChannel("Preprint Preview");
  const folder = (vscode.workspace.workspaceFolders || []).find((f) =>
    fs.existsSync(path.join(f.uri.fsPath, ".agent/shared/tools/preprint_site/ask_router.py")));
  if (!folder) return;
  root = folder.uri.fsPath;
  tools = path.join(root, ".agent/shared/tools/preprint_site");
  router = path.join(tools, "ask_router.py");
  inbox = path.join(root, ".agent-runtime/preview/questions.jsonl");
  logFile = path.join(root, ".agent-runtime/preview/vscode-ask-router.log");
  sid = "vscode-" + vscode.env.sessionId.replace(/[^\w-]/g, "").slice(0, 36);

  statusItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 100);
  statusItem.command = "preprintPreview.choose";
  statusItem.text = "$(comment-discussion) Ask → off";
  statusItem.tooltip = "Preview questions are not delivered in this window yet. Click to choose.";
  statusItem.show();
  note(`window ${sid}; router ${router}`);

  const sub = (d) => context.subscriptions.push(d);
  sub(log); sub(statusItem);
  sub(vscode.commands.registerCommand("preprintPreview.choose", choose));
  sub(vscode.commands.registerCommand("preprintPreview.start", () => startPreview(true)));
  sub(vscode.commands.registerCommand("preprintPreview.stop", async () => {
    note((await runTool("start_preview.py", ["--stop"])) || "no watcher started by start_preview.py");
    startedPreview = false;
  }));
  sub(vscode.commands.registerCommand("preprintPreview.showLog", () => log.show()));
  sub(vscode.commands.registerCommand("preprintPreview.clearTarget", () => setTarget(null, "stopped")));
  sub(vscode.commands.registerCommand("preprintPreview.status", async () => {
    log.appendLine(await runRouter(["--status"]) || "(router failed)"); log.show();
  }));
  sub(vscode.window.onDidChangeActiveTerminal((t) => onTerminal(t, "switched to terminal")));
  sub(vscode.window.onDidChangeTerminalState((t) => { if (t === vscode.window.activeTerminal) onTerminal(t, "typed in terminal"); }));
  sub(vscode.window.onDidCloseTerminal((t) => { if (target && target.terminal === t) setTarget(null, "terminal closed"); }));
  sub(vscode.window.tabGroups.onDidChangeTabs((e) => {
    const active = vscode.window.tabGroups.activeTabGroup.activeTab;
    if (!active || !e.changed.includes(active) || !active.isActive) return;
    const input = active.input || {};
    note(`active tab "${active.label}" (${input.constructor && input.constructor.name} ${input.viewType || ""})`);
    const t = tabTarget(active);
    if (t && !(target && target.kind === t.kind && target.label === t.label))
      setTarget(t.kind === "claude-hooks" ? { kind: "claude-hooks" } : t, "activated chat tab");
  }));

  const timer = setInterval(poll, 1000);
  sub({ dispose: () => clearInterval(timer) });

  const cfg = vscode.workspace.getConfiguration("preprintPreview");
  if (cfg.get("startPreview", true) && fs.existsSync(path.join(root, "site"))) startPreview(cfg.get("openPreview", true));
}

async function deactivate() {
  if (router && sid) await runRouter(["--register", sid, "--pid", String(process.pid), "--idle"]);
  if (startedPreview && vscode.workspace.getConfiguration("preprintPreview").get("stopPreviewOnClose", true))
    await runTool("start_preview.py", ["--stop"]);
}

module.exports = { activate, deactivate };
