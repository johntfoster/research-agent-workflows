// hex-dictate: the desktop half of the microphone in a paper's live HTML preview Ask box.
//
// Hex (local voice dictation) runs on the machine of the OpenCode desktop app, and its local
// API is closed to web pages. The preview page therefore posts /__dictate to the preview
// server, which writes .agent-runtime/preview/dictate-request.json:
//   {"id": "...", "action": "start" | "stop" | "cancel", "epoch_ms": ...}
// This window half polls that file through the OpenCode server (GET /api/fs/read in the
// directory of the session the window shows, so it works when the server is remote), runs
// the hex control CLI on this machine for each new request, and writes the outcome to
// .agent-runtime/preview/dictate-state.json, which the page reads back:
//   {"id": "...", "state": "listening" | "transcribing" | "done" | "no-speech" | "cancelled" | "error",
//    "text": "...", "error": "..."}
// `stop` uses `hex dictation stop --print`, so the transcript returns to the page instead of
// being pasted into whatever has focus. A request already present when polling starts for a
// directory is recorded, not run, so reloading never replays an old click.
const plugin = require("@opencode/plugin")

const REQUEST = ".agent-runtime/preview/dictate-request.json"
const STATE = ".agent-runtime/preview/dictate-state.json"
const POLL_SECONDS = 0.3

module.exports = plugin.defineWindow((ctx) => {
  const Server = ctx.GetService("Server")
  const App = ctx.GetService("App")
  const Toast = ctx.GetService("Toast")
  const Process = ctx.GetService("Process")
  const last = new Map() // directory -> id of the last request seen there
  const announced = new Set()
  let busy = false

  async function report(dir, state) {
    await Server.RequestAsync("POST", "/api/experimental/fs/write?path=" + encodeURIComponent(STATE),
      { ...state, epoch_ms: Date.now() }, { directory: dir, timeout: 5 })
  }

  // Run `hex <args>`: from PATH, else ~/.local/bin (a desktop launcher's PATH often lacks it).
  async function hex(args, timeout) {
    let res = await Process.RunAsync({ program: "hex", args, timeout })
    if (res.error) {
      res = await Process.RunAsync({ program: "/bin/sh", args: ["-c", 'exec "$HOME/.local/bin/hex" "$@"', "hex", ...args], timeout })
      if (res.code === 127) res.error = "hex is not on the PATH of the OpenCode desktop app"
    }
    return res
  }

  function failure(res) {
    if (res.error) return res.error
    if (res.timedOut) return "hex did not answer in time"
    return (res.stderr || res.stdout || "hex exited with code " + res.code).trim().split("\n").pop()
  }

  async function run(dir, req) {
    if (req.action === "start") {
      const res = await hex(["dictation", "start"], 15)
      await report(dir, res.ok ? { id: req.id, state: "listening" } : { id: req.id, state: "error", error: failure(res) })
    } else if (req.action === "stop") {
      await report(dir, { id: req.id, state: "transcribing" })
      const res = await hex(["dictation", "stop", "--print"], 75)
      if (res.ok) await report(dir, { id: req.id, state: "done", text: res.stdout.trim() })
      else if (res.code === 4) await report(dir, { id: req.id, state: "no-speech" })
      else await report(dir, { id: req.id, state: "error", error: failure(res) })
    } else if (req.action === "cancel") {
      await hex(["dictation", "cancel"], 15)
      await report(dir, { id: req.id, state: "cancelled" })
    }
  }

  async function check() {
    if (busy) return
    const route = App.Route()
    if (!route || route.kind !== "session" || !route.directory) return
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
          Toast.Show({ title: "Hex dictation", description: "The preview's Ask microphone dictates with Hex here.", duration: 3 })
        }
        return
      }
      if (!id || id === last.get(dir)) return
      last.set(dir, id)
      await run(dir, req)
    } catch (e) {
      Toast.Error("Hex dictation", String(e && e.message ? e.message : e))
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
