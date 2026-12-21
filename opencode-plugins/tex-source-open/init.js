// tex-source-open: the desktop half of Ctrl-click in a paper's live HTML preview.
//
// The preview server (tools/preprint_site/watch.py) locates a Ctrl-clicked word or
// equation in the TeX sources and writes .agent-runtime/preview/open-request.json:
//   {"id": "...", "file": "paper/sections/x.tex", "line": 12, "end_line": 12, ...}
// This window half polls that file through the OpenCode server (GET /api/fs/read in the
// directory of the session the window shows, so it works when the server is remote) and
// opens each new request at the line: by default in a new terminal of that session whose
// program is the request's editor argv (["/path/nvim", "+N", "file"]), or, with open_in "panel" or without
// the terminal capability, in the session's side-panel file view. A request already
// present when polling starts for a directory is recorded, not opened, so reloading
// never reopens an old click and no clock comparison between machines is needed.
const plugin = require("@opencode/plugin")

const REQUEST = ".agent-runtime/preview/open-request.json"
const POLL_SECONDS = 1

module.exports = plugin.defineWindow((ctx) => {
  const Server = ctx.GetService("Server")
  const Workspace = ctx.GetService("Workspace")
  const App = ctx.GetService("App")
  const Toast = ctx.GetService("Toast")
  let Terminal = null
  try {
    Terminal = ctx.GetService("Terminal") // needs the "terminal" capability; else the file view
  } catch (e) {
    Terminal = null
  }
  const last = new Map() // directory -> id of the last request seen there
  const announced = new Set()
  let busy = false

  async function check() {
    if (busy) return
    const route = App.Route()
    if (!route || route.kind !== "session" || !route.sessionId || !route.directory) return
    busy = true
    try {
      const dir = route.directory
      const res = await Server.RequestAsync("GET", "/api/fs/read/" + REQUEST, undefined, { directory: dir, timeout: 5 })
      let req = null
      if (res && res.ok) {
        try {
          req = res.json && typeof res.json === "object" ? res.json : JSON.parse(res.text)
        } catch (e) {
          req = null // half-written
        }
      } else if (!res || res.status !== 404) {
        return // transient failure: keep the last id
      }
      const id = req && typeof req.id === "string" ? req.id : ""
      if (!last.has(dir)) {
        last.set(dir, id)
        if (res && res.ok && !announced.has(dir)) {
          announced.add(dir)
          Toast.Show({ title: "TeX source open", description: "Ctrl-click in the preview opens the source here.", duration: 3 })
        }
        return
      }
      if (!id || id === last.get(dir)) return
      last.set(dir, id)
      if (!req.file || !req.line) return
      if (req.open_in === "terminal" && Array.isArray(req.argv) && req.argv.length && Terminal && Terminal.Available()) {
        // A new terminal of the session whose program is the editor itself (no shell, so a
        // login shell that starts tmux or prints a banner cannot swallow the command); quitting
        // the editor ends the terminal. Then show its tab and give it the keyboard.
        const made = await Server.RequestAsync("POST", "/api/experimental/session/" + Server.EncodeUri(route.sessionId) + "/terminal",
          { command: req.argv[0], args: req.argv.slice(1), cwd: dir, title: req.file.split("/").pop() + ":" + req.line, env: {} },
          { directory: dir, timeout: 10 })
        const info = made && made.ok && made.json ? made.json.data || made.json : null
        if (info && info.id) {
          for (let i = 0; i < 20 && !Terminal.Attach(info.id); i++) await new Promise((r) => task.delay(0.1, r)) // until the window lists it
          Terminal.Select(route.sessionId, info.id, false)
          await Terminal.OpenAsync(route.sessionId, false)
          Terminal.Select(route.sessionId, info.id, true)
          return
        }
        Toast.Error("TeX source open", "Could not start the editor terminal (" + (made ? made.status : "no answer") + "); opening the file view.")
      }
      Workspace.OpenFile(route.sessionId, req.file, { startLine: req.line, endLine: req.end_line || req.line })
    } catch (e) {
      Toast.Error("TeX source open", String(e && e.message ? e.message : e))
    } finally {
      busy = false
    }
  }

  function poll() {
    task.spawn(check)
    task.delay(POLL_SECONDS, poll)
  }
  poll()
})
