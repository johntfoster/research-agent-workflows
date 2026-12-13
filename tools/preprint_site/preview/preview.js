// Live-preview helpers, injected by watch.py only (never part of the published site):
// a build-status badge, reload after each rebuild with the scroll position kept,
// and "Ask": select text, type a question, and it is queued for the agent.
(() => {
  "use strict";
  const KEY = "preview-scroll:" + location.pathname;
  let version = null;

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
      if (version === null) version = state.version;
      else if (state.version !== version) {
        sessionStorage.setItem(KEY, String(window.scrollY));
        location.reload();
        return;
      }
      show(state);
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

  const panel = document.createElement("div");
  panel.id = "preview-ask-panel";
  panel.hidden = true;
  panel.innerHTML = `
    <blockquote class="pa-quote"></blockquote>
    <div class="pa-where"></div>
    <textarea rows="3" placeholder="Your question about this passage (Ctrl+Enter sends)"></textarea>
    <div class="pa-row"><button type="button" class="pa-send">Send to agent</button>
      <button type="button" class="pa-cancel">Cancel</button><span class="pa-note"></span></div>`;
  document.body.appendChild(panel);
  const quote = panel.querySelector(".pa-quote"), where = panel.querySelector(".pa-where");
  const box = panel.querySelector("textarea"), note = panel.querySelector(".pa-note");
  let pending = null;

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
    let section = "", equation = "";
    for (const h of article.querySelectorAll("h3, h4")) if (before(h, start)) section = h.textContent.replace(/\s+/g, " ").trim();
    let block = null;
    for (const b of article.querySelectorAll(".eqblock")) if (before(b, start) || b.contains(start)) block = b;
    if (block) {
      const tex = texOf(block.querySelector("mjx-container") || block);
      const tag = /\\tag\s*\{([^}]*)\}/.exec(tex);
      equation = (tag ? "(" + tag[1] + ") " : "") + (block.dataset.label || block.id || "");
    }
    return { section, equation };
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
  button.addEventListener("click", () => {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed) return;
    const range = sel.getRangeAt(0);
    const ctx = context(range);
    pending = { text: selectionText(range), section: ctx.section, equation: ctx.equation, page: location.pathname };
    quote.textContent = pending.text;
    where.textContent = [ctx.section && "Section: " + ctx.section, ctx.equation && "After equation " + ctx.equation].filter(Boolean).join(" · ");
    note.textContent = "";
    panel.style.top = button.style.top;
    panel.hidden = false;
    button.hidden = true;
    box.value = "";
    box.focus();
  });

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
    note.textContent = "sending…";
    try {
      const res = await fetch("/__ask", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...pending, question: box.value }) });
      if (!res.ok) throw new Error(res.status);
      const q = await res.json();
      const copied = await copy(q.prompt);
      const loc = q.source ? ` (${q.source.file}:${q.source.lines[0]})` : "";
      note.textContent = `queued #${q.id}${loc}. ${copied ? "Prompt copied: paste it in any agent's chat, or" : "In"} ` +
        "Claude Code just send a message and it arrives with it.";
      pending = null;
      setTimeout(() => { if (!pending) panel.hidden = true; }, 6000);
    } catch (e) {
      note.textContent = "could not reach the preview server: " + e.message;
    }
  }
  panel.querySelector(".pa-send").addEventListener("click", send);
  panel.querySelector(".pa-cancel").addEventListener("click", () => { panel.hidden = true; pending = null; });
  box.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); send(); }
    if (ev.key === "Escape") { panel.hidden = true; pending = null; }
  });
})();
