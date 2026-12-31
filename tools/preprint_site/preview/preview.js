// Live-preview helpers, injected by watch.py only (never part of the published site):
// a build-status badge, reload after each rebuild with the scroll position kept,
// and "Ask": select text, type a question, and it is queued for the agent.
(() => {
  "use strict";
  // watch.py marks its script tag when it drives the desktop itself (PREVIEW_DESKTOP_ROUTE=direct).
  const DIRECT = !!document.currentScript && document.currentScript.dataset.desktop === "direct";
  const KEY = "preview-scroll:" + location.pathname;
  const MARKED = location.pathname === "/marked" || location.pathname.startsWith("/marked/");
  let version = null, markedVersion = null;

  // ---- status badge and reload
  const badge = document.createElement("div");
  badge.id = "preview-badge";
  badge.textContent = "preview";
  document.body.appendChild(badge);

  function show(state) {
    badge.className = "s-" + state.status;
    const label = { building: "building", updated: "updated", error: "build failed", starting: "starting",
      waiting: "waiting", held: "on hold", stale: "out of date" };
    badge.textContent = `${label[state.status] || state.status}${state.message ? " · " + state.message.split("\n")[0] : ""}`;
    badge.title = state.message || "";
  }
  badge.addEventListener("click", () => badge.classList.toggle("open"));

  function restore() {
    if (jumpToSaved()) return;
    const y = sessionStorage.getItem(KEY);
    if (y !== null) window.scrollTo(0, +y);
  }
  window.addEventListener("load", () => {
    restore();
    if (window.MathJax && MathJax.startup && MathJax.startup.promise) MathJax.startup.promise.then(restore);
  });
  window.addEventListener("scroll", () => sessionStorage.setItem(KEY, String(window.scrollY)), { passive: true });

  function connect() {
    const es = new EventSource("/__events");
    es.onmessage = (ev) => {
      const state = JSON.parse(ev.data);
      const mv = state.marked && state.marked.status === "updated" ? state.marked.version : null;
      if (MARKED) {
        if (markedVersion === null) markedVersion = mv;
        else if (mv !== null && mv !== markedVersion) {
          sessionStorage.setItem(KEY, String(window.scrollY));
          location.reload();
          return;
        }
        show(state);
        review(state);
        return;
      }
      if (version === null) version = state.version;
      else if (state.version !== version) {
        sessionStorage.setItem(KEY, String(window.scrollY));
        location.reload();
        return;
      }
      show(state);
      review(state);
    };
    es.onerror = () => { badge.className = "s-error"; badge.textContent = "preview server stopped"; };
  }
  connect();

  // ---- Ask about a selection
  const article = document.querySelector("article") || document.body;
  const button = document.createElement("button");
  button.id = "preview-ask";
  button.type = "button";
  button.textContent = "Ask";
  button.hidden = true;
  document.body.appendChild(button);

  // Outline microphone and stop glyphs (24-unit grid, current colour), as in the OpenCode prompt box.
  const MIC_ICON = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" '
    + 'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="2" width="6" height="12" rx="3"/>'
    + '<path d="M19 10v1a7 7 0 0 1-14 0v-1"/><line x1="12" y1="18" x2="12" y2="22"/></svg>';
  const STOP_ICON = '<svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor" aria-hidden="true">'
    + '<rect x="6" y="6" width="12" height="12" rx="2"/></svg>';

  const panel = document.createElement("div");
  panel.id = "preview-ask-panel";
  panel.hidden = true;
  panel.innerHTML = `
    <blockquote class="pa-quote"></blockquote>
    <div class="pa-where"></div>
    <div class="pa-where pa-target"></div>
    <textarea rows="3" placeholder="Your question about this passage (Enter sends, Shift+Enter new line, Esc closes)"></textarea>
    <div class="pa-row"><button type="button" class="pa-send">Send to agent</button>
      <button type="button" class="pa-cancel">Cancel</button>
      <button type="button" class="pa-mic" hidden title="Dictate (Alt+M)" aria-label="Dictate">${MIC_ICON}</button><span class="pa-note"></span></div>`;
  document.body.appendChild(panel);
  const quote = panel.querySelector(".pa-quote"), where = panel.querySelector(".pa-where");
  const box = panel.querySelector("textarea"), note = panel.querySelector(".pa-note");
  const aim = panel.querySelector(".pa-target");
  let pending = null;

  // Name the chat the question will go to, or why it would stay queued.
  async function showTarget() {
    const mine = pending;
    aim.textContent = "To: …";
    let t;
    try { t = await (await fetch("/__target")).json(); } catch (e) { t = { error: "the preview server did not answer" }; }
    if (pending !== mine) return;
    mine.session = t.session || "";              // the question goes to the chat named here
    aim.textContent = t.error ? `To: ${t.app || "nobody yet"} (${t.error})` : `To: ${t.app}, “${t.title}”`;
    aim.title = t.session || "";
  }

  // The selected text with soft hyphens from the line breaking removed and
  // typeset formulas replaced by their TeX source.
  function texOf(container) {
    try {
      const items = MathJax.startup.document.getMathItemsWithin(container);
      for (const item of items) if (item.typesetRoot === container || item.typesetRoot?.contains(container)) return item.math;
    } catch (e) { /* MathJax not ready */ }
    return container.textContent;
  }
  function selectionText(range) {
    let out = "";
    const root = range.commonAncestorContainer.nodeType === 1 ? range.commonAncestorContainer : range.commonAncestorContainer.parentNode;
    const math = root.closest && root.closest("mjx-container");
    if (math) return "\\(" + texOf(math) + "\\)";
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
      acceptNode(n) {
        if (!range.intersectsNode(n)) return NodeFilter.FILTER_REJECT;
        // Deleted text of the marked view is not in the current sources: leave it out.
        if (n.nodeType === 1 && n.matches(".diffdel, .diffdel-block, mjx-container.diffdel")) return NodeFilter.FILTER_REJECT;
        if (n.nodeType === 1 && (n.classList.contains("hy") || n.matches(".marginnote, .sidenote, .note"))) return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      },
    });
    for (let n = walker.currentNode; n; n = walker.nextNode()) {
      if (n.nodeType === 1) {
        if (n.tagName === "MJX-CONTAINER") {
          const display = n.getAttribute("display") === "true";
          out += display ? "\u2029\\[" + texOf(n) + "\\]\u2029" : "\\(" + texOf(n) + "\\)";
          // skip the formula's own nodes: continue from its last descendant
          let last = n; while (last.lastChild) last = last.lastChild;
          walker.currentNode = last;
        } else if (n.matches("p, div, li, h3, h4, .tl, br")) {
          out += n.matches("p, div, li, h3, h4") ? "\u2029" : " ";
        }
        continue;
      }
      let t = n.nodeValue;
      if (n === range.endContainer) t = t.slice(0, range.endOffset);
      if (n === range.startContainer) t = t.slice(range.startOffset);
      out += t;
    }
    // Lines of a paragraph join with spaces; paragraph and display boundaries become newlines.
    return out.replace(/\s+/g, (ws) => (ws.includes("\u2029") ? "\u2029" : " "))
      .replace(/\u2029+/g, "\n").replace(/\s+\n|\n\s+/g, "\n").trim();
  }

  function before(el, node) {
    return !!(el.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING);
  }
  function context(range) {
    const start = range.startContainer;
    let section = "", equation = "", anchor = "";
    for (const h of article.querySelectorAll("h3, h4")) if (before(h, start)) section = h.textContent.replace(/\s+/g, " ").trim();
    for (const a of article.querySelectorAll("[id]")) if (before(a, start) || a.contains(start)) anchor = a.id;
    let block = null;
    for (const b of article.querySelectorAll(".eqblock")) if (before(b, start) || b.contains(start)) block = b;
    if (block) {
      const tex = texOf(block.querySelector("mjx-container") || block);
      const tag = /\\tag\s*\{([^}]*)\}/.exec(tex);
      equation = (tag ? "(" + tag[1] + ") " : "") + (block.dataset.label || block.id || "");
    }
    return { section, equation, anchor };
  }

  document.addEventListener("mouseup", (ev) => {
    if (panel.contains(ev.target) || ev.target === button) return;
    setTimeout(() => {
      const sel = window.getSelection();
      if (!sel || sel.isCollapsed || !article.contains(sel.anchorNode)) { button.hidden = true; return; }
      const rect = sel.getRangeAt(0).getBoundingClientRect();
      button.style.top = `${window.scrollY + rect.bottom + 6}px`;
      button.style.left = `${window.scrollX + Math.max(8, rect.right - 40)}px`;
      button.hidden = false;
    }, 0);
  });

  button.addEventListener("mousedown", (ev) => ev.preventDefault());   // keep the selection
  // A selection inside the manuscript, or null.
  function articleSelection() {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || !sel.rangeCount || !article.contains(sel.anchorNode)) return null;
    return sel;
  }
  function openPanel() {
    const sel = articleSelection();
    if (!sel) return;
    const range = sel.getRangeAt(0);
    const ctx = context(range);
    pending = { text: selectionText(range), section: ctx.section, equation: ctx.equation, page: location.pathname, anchor: ctx.anchor, view: MARKED ? "marked" : "clean" };
    quote.textContent = pending.text;
    where.textContent = [ctx.section && "Section: " + ctx.section, ctx.equation && "After equation " + ctx.equation].filter(Boolean).join(" · ");
    note.textContent = "";
    panel.style.top = button.style.top;
    panel.hidden = false;
    button.hidden = true;
    box.value = "";
    box.focus();
    showTarget();
  }
  button.addEventListener("click", openPanel);
  function closePanel() { cancelDictation(); panel.hidden = true; pending = null; box.value = ""; note.textContent = ""; }

  // Dictation with Hex (local voice dictation) on the machine of the OpenCode desktop app.
  // Hex's API is closed to web pages, so the page posts /__dictate to the preview server and
  // the hex-dictate desktop plugin runs `hex dictation start` / `stop --print` there, writing
  // the state and transcript back for GET /__dictate (see the preprint-preview skill).
  // In direct mode the server runs hex itself, over ssh, behind the same two requests.
  const mic = panel.querySelector(".pa-mic");
  mic.hidden = false;
  let dictation = null;          // { phase: "starting" | "listening" | "stopping", id }
  const pause = (ms) => new Promise((r) => setTimeout(r, ms));
  function setMic(on) {
    mic.classList.toggle("on", on);
    mic.innerHTML = on ? STOP_ICON : MIC_ICON;
    mic.title = on ? "Finish dictation (Alt+M)" : "Dictate with Hex (Alt+M)";
    mic.setAttribute("aria-label", on ? "Finish dictation" : "Dictate with Hex");
  }
  setMic(false);
  async function dictateRequest(action) {
    const res = await fetch("/__dictate", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action }), keepalive: DIRECT });
    const req = DIRECT ? await res.json().catch(() => ({})) : null;
    if (req && req.error) throw new Error("Dictation: " + req.error);
    if (!res.ok) throw new Error("preview server " + res.status);
    return req || await res.json();
  }
  // Wait until the plugin (or, in direct mode, the server) reports request `id` in one of
  // `states`; null on timeout.
  async function dictateAwait(id, states, ms) {
    for (const end = Date.now() + ms; Date.now() < end; await pause(250)) {
      try {
        const s = await (await fetch("/__dictate")).json();
        if (s.id === id && states.includes(s.state)) return s;
      } catch (e) { /* retry */ }
    }
    return null;
  }
  function insertText(text) {
    const a = box.selectionStart ?? box.value.length, b = box.selectionEnd ?? a;
    const pre = box.value.slice(0, a), post = box.value.slice(b);
    const t = (pre && !/\s$/.test(pre) ? " " : "") + text;
    box.value = pre + t + post;
    box.selectionStart = box.selectionEnd = pre.length + t.length;
  }
  async function startDictation() {
    if (dictation) return;
    const mine = dictation = { phase: "starting" };
    setMic(true); note.textContent = "starting Hex…";
    try {
      const req = await dictateRequest("start");
      const id = mine.id = req.id;
      const s = await dictateAwait(id, ["listening", "error"], req.wait_ms || 6000);
      if (DIRECT && dictation !== mine) return;     // cancelled meanwhile
      if (!s && DIRECT) {
        dictateRequest("cancel").catch(() => {});
        throw new Error("The desktop did not answer; dictation cancelled");
      }
      if (!s) {
        throw new Error("No dictation: this preview relies on the OpenCode desktop plugin hex-dictate, and no plugin "
          + "answered. Type here or start Hex yourself; in a browser, use PREVIEW_DESKTOP_ROUTE=direct");
      }
      if (s.state === "error") throw new Error("Hex: " + s.error);
      if (!dictation) return;                       // cancelled meanwhile
      dictation.phase = "listening";
      note.textContent = "Hex is listening; click ■ or press Alt+M to finish";
    } catch (e) {
      if (DIRECT && dictation !== mine) return;
      dictation = null; setMic(false); note.textContent = e.message;
      if (!panel.hidden) box.focus();               // text typed by Hex itself still lands here
    }
  }
  // Finish the recording and insert the transcript at the cursor.
  async function stopDictation() {
    if (!dictation || dictation.phase !== "listening") return;
    const mine = dictation;
    dictation.phase = "stopping";
    note.textContent = "transcribing…";
    try {
      const req = await dictateRequest("stop");
      const s = await dictateAwait(req.id, ["done", "no-speech", "error"], req.wait_ms || 80000);
      if (DIRECT && dictation !== mine) return;     // the box was closed: drop the text
      if (!s) note.textContent = "Hex did not return a transcript";
      else if (s.state === "done") { insertText(s.text); note.textContent = ""; }
      else note.textContent = s.state === "no-speech" ? "Hex heard no speech" : "Hex: " + s.error;
    } catch (e) {
      note.textContent = e.message;
    } finally {
      if (!DIRECT || dictation === mine) { dictation = null; setMic(false); box.focus(); }
    }
  }
  function cancelDictation() {
    if (!dictation) return;
    dictation = null; setMic(false);
    const sent = dictateRequest("cancel");
    if (!DIRECT) { sent.catch(() => {}); return; }
    sent.then((req) => dictateAwait(req.id, ["cancelled", "error"], req.wait_ms))
      .then((s) => { if (s && s.state === "error") throw new Error(s.error); })
      .catch((e) => showToast("Hex may still be recording: " + e.message));
  }
  // A page that closes or reloads leaves no recording running.
  if (DIRECT) window.addEventListener("pagehide", cancelDictation);
  function toggleDictation() {
    if (!dictation) startDictation();
    else if (dictation.phase === "listening") stopDictation();
  }
  mic.addEventListener("mousedown", (ev) => ev.preventDefault());   // keep focus in the box
  mic.addEventListener("click", toggleDictation);

  // A short confirmation after the panel closes on sending.
  const toast = document.createElement("div");
  toast.id = "preview-ask-toast";
  toast.hidden = true;
  Object.assign(toast.style, { position: "fixed", bottom: "1rem", left: "50%", transform: "translateX(-50%)",
    maxWidth: "36rem", padding: "0.5rem 0.8rem", borderRadius: "6px", background: "#222", color: "#fff",
    font: "0.85rem/1.35 system-ui, sans-serif", zIndex: "10000", boxShadow: "0 2px 8px rgba(0,0,0,.3)" });
  document.body.appendChild(toast);
  let toastTimer = null;
  function showToast(text, ms = 5000) {
    toast.textContent = text; toast.hidden = false;
    clearTimeout(toastTimer); toastTimer = setTimeout(() => { toast.hidden = true; }, ms);
  }

  async function copy(text) {
    try { await navigator.clipboard.writeText(text); return true; } catch (e) { /* webview without clipboard permission */ }
    const ta = document.createElement("textarea");
    ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    let ok = false; try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    ta.remove();
    return ok;
  }

  async function send() {
    if (!pending) return;
    if (dictation && dictation.phase === "starting") cancelDictation();     // typed text need not wait for Hex
    if (dictation) {               // Enter while dictating finishes the dictation; a second Enter sends
      if (dictation.phase === "listening") stopDictation();
      return;
    }
    // Delivery takes seconds: close at once, so that a second Enter cannot send a second copy.
    const asked = pending, question = box.value, top = panel.style.top;
    closePanel();
    window.getSelection()?.removeAllRanges();      // nor reopen the box on the same passage
    showToast("Sending the question…", 60000);
    // Not sent: give the text back, unless another question is being written meanwhile.
    const giveBack = async (why) => {
      if (panel.hidden) {
        toast.hidden = true;
        pending = asked; quote.textContent = asked.text;
        where.textContent = [asked.section && "Section: " + asked.section, asked.equation && "After equation " + asked.equation].filter(Boolean).join(" · ");
        panel.style.top = top; panel.hidden = false; button.hidden = true;
        box.value = question; note.textContent = why; box.focus();
      } else {
        const copied = await copy(question);
        box.focus();
        showToast(`${why}. Your question: “${question}”${copied ? " (copied to the clipboard)" : ""}`, 60000);
      }
    };
    try {
      const res = await fetch("/__ask", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...asked, question }) });
      if (res.status === 403) { await giveBack("Not sent: " + (await res.json()).error); return; }
      if (!res.ok) throw new Error(res.status);
      const q = await res.json();
      const loc = q.source ? ` (${q.source.file}:${q.source.lines[0]})` : "";
      const app = q.target === "openclaw" ? "OpenClaw" : "OpenCode";
      if (q.delivery && q.delivery.delivered) {
        const d = q.delivery;
        if (q.target === "openclaw") {
          showToast(`Question #${q.id}${loc} queued in OpenClaw chat “${d.title || d.session}”`
            + (d.moved ? "; the chat shown in the box can no longer take it." : "."), d.moved ? 20000 : 5000);
        } else showToast(`Question #${q.id}${loc} queued in ${app} session ${d.session}${d.created ? " (new)" : ""}.`);
      } else {
        const copied = await copy(q.prompt);
        if (!panel.hidden) box.focus();              // copying may have taken the focus from a new question
        showToast(`Question #${q.id}${loc} saved, not delivered to ${app} (${(q.delivery && q.delivery.error) || "unknown"}). `
          + `It is retried with the next question${copied ? "; prompt copied to the clipboard" : ""}.`, 20000);
      }
    } catch (e) {
      await giveBack("could not reach the preview server: " + e.message);
    }
  }
  panel.querySelector(".pa-send").addEventListener("click", send);
  panel.querySelector(".pa-cancel").addEventListener("click", closePanel);
  // In the box: Enter sends and closes, Shift+Enter starts a new line, Esc clears and closes.
  box.addEventListener("keydown", (ev) => {
    if (ev.isComposing) return;
    if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); send(); }
    else if (ev.key === "Escape") { ev.preventDefault(); closePanel(); }
    else if (ev.altKey && ev.code === "KeyM") { ev.preventDefault(); toggleDictation(); }
  });
  // Elsewhere: Enter with manuscript text selected opens the box; Esc closes an open box.
  document.addEventListener("keydown", (ev) => {
    if (ev.isComposing || ev.target === box) return;
    if (ev.key === "Escape" && !panel.hidden) { ev.preventDefault(); closePanel(); return; }
    if (ev.key !== "Enter" || ev.shiftKey || ev.ctrlKey || ev.metaKey || ev.altKey || !panel.hidden) return;
    if (ev.target.closest && ev.target.closest("input, textarea, select, button, a, [contenteditable]")) return;
    if (!articleSelection()) return;
    ev.preventDefault();
    openPanel();
  });
  // ---- Ctrl-click (Cmd-click): open the TeX source of a word or equation in the editor.
  // The server locates it and the OpenCode desktop plugin tex-source-open opens the file
  // at that line in the session's side panel; in direct mode the server opens a terminal
  // window with the editor on the desktop. Links keep their own Ctrl-click.
  const SKIP = ".hy, .marginnote, .sidenote, .note, .diffdel, .diffdel-block, mjx-container, #preview-review, #preview-ask";
  function plainText(range) {
    const frag = range.cloneContents();
    frag.querySelectorAll(SKIP).forEach((n) => n.replaceWith(" "));
    return frag.textContent.replace(/\u00ad/g, "");
  }
  function caretAt(x, y) {
    if (document.caretRangeFromPoint) return document.caretRangeFromPoint(x, y);
    const p = document.caretPositionFromPoint && document.caretPositionFromPoint(x, y);
    if (!p) return null;
    const r = document.createRange(); r.setStart(p.offsetNode, p.offset); return r;
  }
  function clickedWord(ev) {
    const caret = caretAt(ev.clientX, ev.clientY);
    if (!caret || caret.startContainer.nodeType !== 3) return null;
    const node = caret.startContainer, text = node.nodeValue.replace(/\u00ad/g, " ");
    let a = caret.startOffset, b = caret.startOffset;
    while (a > 0 && /[\w'’]/.test(text[a - 1])) a--;
    while (b < text.length && /[\w'’]/.test(text[b])) b++;
    if (a === b) return null;
    const block = node.parentElement.closest("p, li, figcaption, h3, h4, td, div") || article;
    const pre = document.createRange(); pre.setStart(block, 0); pre.setEnd(node, a);
    const post = document.createRange(); post.setStart(node, b); post.setEndAfter(block.lastChild || block);
    return { word: node.nodeValue.slice(a, b), before: plainText(pre), after: plainText(post) };
  }
  article.addEventListener("click", async (ev) => {
    if (!(ev.ctrlKey || ev.metaKey) || ev.button !== 0) return;
    if (ev.target.closest && ev.target.closest("a, button, input, textarea, select, #preview-review, #preview-ask")) return;
    const eq = ev.target.closest && ev.target.closest(".eqblock[data-label]");
    const payload = eq ? { label: eq.getAttribute("data-label") } : clickedWord(ev);
    if (!payload) return;
    ev.preventDefault();
    payload.view = MARKED ? "marked" : "clean";
    if (DIRECT) showToast("Opening the source…");
    try {
      const r = await fetch("/__open", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
      const req = await r.json();
      if (req.error) showToast(`Could not open ${req.file ? req.file + ":" + req.line : "the source"}: ${req.error}`);
      else showToast(req.located ? `Opening ${req.file}:${req.line}` : "Could not find this passage in the TeX sources");
    } catch (e) {
      showToast("could not reach the preview server: " + e.message);
    }
  });

  // ---- Clean | Marked: the review copy with the changes since a baseline (latexdiff)
  const bar = document.createElement("div");
  bar.id = "preview-review";
  bar.hidden = true;
  bar.innerHTML = `<span class="pr-toggle"><button type="button" data-view="clean">Clean</button><button type="button" data-view="marked">Marked</button></span>
    <span class="pr-nav" hidden><button type="button" class="pr-prev" title="Previous change (p)">◀</button><span class="pr-count"></span><button type="button" class="pr-next" title="Next change (n)">▶</button></span>
    <label class="pr-unexp" hidden title="Step through and highlight only changes no review point explains"><input type="checkbox"> only unexplained</label>
    <a class="pr-pdf" hidden href="/__marked.pdf" target="_blank" title="Marked copy as PDF">PDF</a>
    <span class="pr-info"></span>`;
  document.body.appendChild(bar);
  bar.querySelector(`[data-view="${MARKED ? "marked" : "clean"}"]`).classList.add("on");
  const info = bar.querySelector(".pr-info");

  function review(state) {
    if (!state.baseline && !MARKED) { bar.hidden = true; return; }
    bar.hidden = false;
    const m = state.marked || {};
    const base = String(state.baseline || m.baseline || "?");
    // A commit hash is shown by its first six characters (full hash in the hover text); names stay whole.
    const parts = [`vs ${/^[0-9a-f]{7,40}$/i.test(base) ? base.slice(0, 6) : base}`];
    if (m.status === "building") parts.push("marked view rebuilding…");
    else if (m.status === "error") parts.push("marked build failed (last good view kept)");
    if (m.built) parts.push("marked built " + m.built.slice(11, 16));
    if (m.method && !/whole/.test(m.method)) parts.push(m.method);
    info.textContent = parts.join(" · ");
    info.title = [`baseline ${base}`, m.message || (m.fallbacks || []).join("\n")].filter(Boolean).join("\n");
    bar.querySelector(".pr-pdf").hidden = !(MARKED && m.pdf);
  }

  // Scroll anchor: the label nearest above the top third of the window, and its offset.
  function anchorHere() {
    const line = window.innerHeight / 3;
    let best = null;
    for (const el of article.querySelectorAll("h2[id], h3[id], h4[id], .eqblock[id], .lbl[id], [id^='sec:'], [id^='x1-']")) {
      const top = el.getBoundingClientRect().top;
      if (top <= line) best = { id: el.id, offset: top };
      else break;
    }
    return best;
  }
  function jumpToSaved() {
    const raw = sessionStorage.getItem("preview-jump");
    if (!raw) return false;
    const j = JSON.parse(raw);
    if (j.path !== location.pathname) return false;
    const el = j.id && document.getElementById(j.id);
    if (!el) { if (j.ratio != null) window.scrollTo(0, j.ratio * document.documentElement.scrollHeight); return true; }
    window.scrollTo(0, window.scrollY + el.getBoundingClientRect().top - (j.offset || 0));
    return true;
  }
  window.addEventListener("load", () => setTimeout(() => sessionStorage.removeItem("preview-jump"), 4000));
  bar.querySelector(".pr-toggle").addEventListener("click", (ev) => {
    const view = ev.target.dataset && ev.target.dataset.view;
    if (!view || (view === "marked") === MARKED) return;
    const rest = MARKED ? location.pathname.replace(/^\/marked/, "") || "/" : location.pathname;
    const path = view === "marked" ? "/marked" + rest : rest;
    const a = anchorHere();
    sessionStorage.setItem("preview-jump", JSON.stringify({ path, id: a && a.id, offset: a && a.offset,
      ratio: window.scrollY / document.documentElement.scrollHeight }));
    location.href = path;
  });

  // Colour whole changed blocks between latexdiff's begin/end markers (math included),
  // then group adjacent deletions and additions into changes for navigation.
  const changes = [], groups = [];
  let notes = null, onlyUnexplained = false;
  // Mark the equation numbers of the given rows (1-based; all when empty) of a typeset display.
  // Rows come from the assistive MathML (mtr, or mlabeledtr when numbered); the k-th numbered
  // row owns the k-th tag (an id "mjx-eqn…" in both SVG and CHTML output).
  function markNumbers(container, rows) {
    const tags = [...container.querySelectorAll('[id^="mjx-eqn"]')];
    const table = container.querySelector("mjx-assistive-mml > math > mtable");
    const trs = table ? [...table.children].filter((r) => /^(mtr|mlabeledtr)$/i.test(r.tagName)) : [];
    let k = 0;
    trs.forEach((tr, i) => {
      if (!/^mlabeledtr$/i.test(tr.tagName)) return;
      const tag = tags[k++];
      if (!tag || (rows.length && !rows.includes(i + 1))) return;
      tag.classList.add("diffnum");
      if (tag instanceof SVGGraphicsElement && tag.getBBox) {      // SVG: draw the underline
        const b = tag.getBBox();
        const u = document.createElementNS("http://www.w3.org/2000/svg", "rect");
        u.setAttribute("x", b.x); u.setAttribute("width", b.width);
        u.setAttribute("y", b.y - 90); u.setAttribute("height", 45);
        u.setAttribute("class", "diffnum-rule");
        tag.appendChild(u);
      }
    });
  }
  function markBlocks() {
    const marks = [...article.querySelectorAll("span.difmark")];
    const open = {};
    for (const mk of marks) {
      const [kind, edge] = mk.dataset.dif.split("-");
      if (edge === "begin") { open[kind] = mk; continue; }
      const start = open[kind];
      open[kind] = null;
      if (!start) continue;
      const range = document.createRange();
      range.setStartAfter(start); range.setEndBefore(mk);
      const hunk = mk.dataset.hunk;
      if (kind === "num") {          // a display that only gained numbers: mark those numbers alone
        const rows = (start.dataset.rows || "").split(",").map(Number).filter(Boolean);
        for (const eb of article.querySelectorAll(".eqblock")) {
          if (!range.intersectsNode(eb)) continue;
          eb.classList.add("diffnum-block");
          if (hunk) eb.dataset.hunk = hunk;
          start._target = start._target || eb;
          for (const c of eb.querySelectorAll("mjx-container")) markNumbers(c, rows);
        }
        continue;
      }
      const cls = kind === "add" ? "diffadd" : "diffdel";
      const walker = document.createTreeWalker(article, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
        acceptNode(n) { return range.intersectsNode(n) ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT; } });
      const texts = [];
      for (let n = walker.nextNode(); n; n = walker.nextNode()) {
        if (n.nodeType === 1) {
          if (n.tagName === "MJX-CONTAINER") {
            n.classList.add(cls);
            if (hunk) n.dataset.hunk = hunk;
            if (n.closest(".eqblock")) n.closest(".eqblock").classList.add(cls + "-block");
            let last = n; while (last.lastChild) last = last.lastChild;
            walker.currentNode = last;
          } else if (n.matches("img, table, figure")) n.classList.add(cls + "-block");
          continue;
        }
        if (!n.nodeValue.trim() || n.parentNode.closest(".diffadd, .diffdel, mjx-container")) continue;
        texts.push(n);
      }
      for (const sp of article.querySelectorAll("span.diffadd, span.diffdel")) {
        if (!sp.dataset.hunk && hunk && range.intersectsNode(sp)) sp.dataset.hunk = hunk;
      }
      for (const t of texts) {
        const w = document.createElement("span");
        w.className = cls;
        if (hunk) w.dataset.hunk = hunk;
        t.parentNode.insertBefore(w, t); w.appendChild(t);
      }
    }
    // Changes: a begin marker starts a new change unless only white space separates it
    // from the end of the previous one (a replacement: deletion then addition).
    let prevEnd = null;
    for (const mk of marks) {
      const edge = mk.dataset.dif.split("-")[1];
      if (edge === "end") { prevEnd = mk; continue; }
      let joined = false;
      if (prevEnd && changes.length) {
        const r = document.createRange();
        r.setStartAfter(prevEnd); r.setEndBefore(mk);
        joined = !r.toString().trim() && r.cloneContents().querySelectorAll("p, div, h3, h4, mjx-container").length === 0;
      }
      if (!joined) { changes.push(mk); groups.push([]); }
      if (mk.dataset.hunk && groups.length) groups[groups.length - 1].push(mk.dataset.hunk);
    }
    const nav = bar.querySelector(".pr-nav");
    nav.hidden = false;
    count();
  }
  let current = -1;
  const explained = (h) => !notes || !notes.hunks || (notes.hunks[h] && notes.hunks[h].explained);
  const groupUnexplained = (i) => notes && notes.hunks && groups[i].some((h) => !explained(h));
  function eligible(i) { return !onlyUnexplained || groupUnexplained(i); }
  function count() {
    const n = changes.filter((_, i) => eligible(i)).length;
    const pos = current >= 0 ? changes.slice(0, current + 1).filter((_, i) => eligible(i)).length + " / " : "";
    const un = notes && notes.hunks ? groups.filter((_, i) => groupUnexplained(i)).length : null;
    bar.querySelector(".pr-count").textContent = (changes.length ? `${pos}${n} ${onlyUnexplained ? "unexplained" : "changes"}` : "no changes")
      + (un !== null && !onlyUnexplained ? ` (${un} unexplained)` : "");
  }
  function target(mk) {
    if (mk._target) return mk._target;
    let el = mk.nextElementSibling && mk.nextElementSibling.matches(".diffadd, .diffdel") ? mk.nextElementSibling : mk.parentElement;
    return el.closest(".eqblock") || el;
  }
  function go(step) {
    if (!changes.length) return;
    if (current < 0) {            // from the window: the first change below (or above) its middle
      const mid = window.innerHeight / 2;
      const idx = changes.findIndex((mk) => target(mk).getBoundingClientRect().top > mid - (step > 0 ? 0 : -1));
      current = step > 0 ? (idx < 0 ? 0 : idx) : (idx <= 0 ? changes.length - 1 : idx - 1);
    } else current = (current + step + changes.length) % changes.length;
    for (let k = 0; k < changes.length && !eligible(current); k++) current = (current + step + changes.length) % changes.length;
    if (!eligible(current)) return;
    const el = target(changes[current]);
    el.scrollIntoView({ block: "center", behavior: "smooth" });
    el.classList.remove("diff-flash"); void el.offsetWidth; el.classList.add("diff-flash");
    count();
  }
  bar.querySelector(".pr-next").addEventListener("click", () => go(1));
  bar.querySelector(".pr-prev").addEventListener("click", () => go(-1));
  document.addEventListener("keydown", (ev) => {
    if (!MARKED || ev.ctrlKey || ev.metaKey || ev.altKey || !panel.hidden) return;
    if (ev.target.closest && ev.target.closest("input, textarea, select, [contenteditable]")) return;
    if (ev.key === "n" || ev.key === "]") { ev.preventDefault(); go(1); }
    else if (ev.key === "p" || ev.key === "[") { ev.preventDefault(); go(-1); }
  });
  // ---- Hover explanations (private sidecar, served by the local preview only)
  const pop = document.createElement("div");
  pop.id = "preview-why";
  pop.hidden = true;
  document.body.appendChild(pop);
  let popTimer = null, popFor = null;
  function explain(h) {
    const rec = notes && notes.hunks && notes.hunks[h];
    pop.replaceChildren();
    if (!rec) return false;
    if (!rec.explained) {
      const d = document.createElement("div");
      d.className = "pw-none";
      d.textContent = "Unexplained change: no review point or note covers it" + (rec.context.length ? ` (near ${rec.context[0]})` : "") + ".";
      pop.appendChild(d);
    }
    for (const id of rec.points) {
      const p = notes.points[id] || { id };
      const d = document.createElement("div");
      d.className = "pw-point";
      const head = document.createElement("b");
      head.textContent = [p.reviewer, p.point != null ? "point " + p.point : "", `(${p.id})`].filter(Boolean).join(", ");
      d.appendChild(head);
      const q = (p.request || "").length > 220 ? p.request.slice(0, 220) + "…" : (p.request || "");
      if (q) d.append(": “" + q + "”");
      if (p.response) { const r = document.createElement("div"); r.className = "pw-resp"; r.textContent = "→ " + (p.response.length > 320 ? p.response.slice(0, 320) + "…" : p.response); d.appendChild(r); }
      const href = p.link || (notes.letter ? "/__review/letter" + (p.anchor ? "#" + p.anchor : "") : "");
      if (href) { const a = document.createElement("a"); a.href = href; a.target = "_blank"; a.textContent = "response letter"; d.append(" "); d.appendChild(a); }
      pop.appendChild(d);
    }
    if (rec.note) { const d = document.createElement("div"); d.className = "pw-note"; d.textContent = rec.note; pop.appendChild(d); }
    const by = document.createElement("div"); by.className = "pw-by"; by.textContent = "matched by " + rec.by; pop.appendChild(by);
    return true;
  }
  function showWhy(el, x, y) {
    const h = el.dataset.hunk;
    if (h === popFor && !pop.hidden) return;
    if (!explain(h)) return;
    popFor = h;
    pop.hidden = false;
    const w = Math.min(420, window.innerWidth - 16);
    pop.style.left = `${Math.max(8, Math.min(x - 20, window.innerWidth - w - 8)) + window.scrollX}px`;
    pop.style.top = `${y + 18 + window.scrollY}px`;
  }
  function hideWhy() { pop.hidden = true; popFor = null; }
  if (MARKED) {
    document.addEventListener("mouseover", (ev) => {
      const el = ev.target.closest && ev.target.closest("article [data-hunk]");
      clearTimeout(popTimer);
      if (ev.buttons) return;                       // selecting: no popups in the way of Ask
      if (!el) { if (!pop.contains(ev.target)) popTimer = setTimeout(hideWhy, 300); return; }
      popTimer = setTimeout(() => showWhy(el, ev.clientX, ev.clientY), 250);
    });
    document.addEventListener("click", (ev) => {     // tap on touch screens
      const el = ev.target.closest && ev.target.closest("article [data-hunk]");
      const sel = window.getSelection();
      if (el && (!sel || sel.isCollapsed)) showWhy(el, ev.clientX, ev.clientY);
      else if (!pop.contains(ev.target)) hideWhy();
    });
    document.addEventListener("mousedown", (ev) => { if (!pop.contains(ev.target)) hideWhy(); });
  }
  const unexpBox = bar.querySelector(".pr-unexp input");
  unexpBox.addEventListener("change", () => {
    onlyUnexplained = unexpBox.checked;
    document.documentElement.classList.toggle("preview-only-unexplained", onlyUnexplained);
    current = -1;
    count();
  });
  async function loadNotes() {
    try { notes = await (await fetch("/__review/annotations.json")).json(); } catch (e) { notes = null; }
    if (!notes || !notes.hunks) { notes = null; return; }
    for (const el of article.querySelectorAll("[data-hunk]")) {
      const rec = notes.hunks[el.dataset.hunk];
      if (rec && !rec.explained && !el.classList.contains("difmark")) el.classList.add("unexplained");
    }
    bar.querySelector(".pr-unexp").hidden = false;
    count();
  }
  if (MARKED) {
    document.documentElement.classList.add("preview-marked");
    const ready = () => (window.MathJax && MathJax.startup && MathJax.startup.promise) ? MathJax.startup.promise : Promise.resolve();
    window.addEventListener("load", () => ready().then(() => { markBlocks(); restore(); return loadNotes(); }));
  }
  window.__previewReview = { changes, go, anchorHere };
})();
