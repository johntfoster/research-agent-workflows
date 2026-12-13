// Margin notes and the inspector panel for the manuscript page.

// PDF line breaks: when paragraphs carry the PDF's lines and the window fits the
// PDF measure, show them line for line; a header button switches to reflow.
(function () {
  if (!document.querySelector(".tex-lines")) return;
  const KEY = "preprint-site.line-breaks";
  const probe = document.createElement("div");
  probe.style.cssText = "position:absolute;visibility:hidden;width:var(--tex-textwidth)";
  document.body.append(probe);
  const measure = probe.getBoundingClientRect().width;
  probe.remove();
  const links = document.querySelector("header.paper-head .links");
  const button = document.createElement("button");
  button.className = "linebreaks";
  links && links.append(button);
  // A line that is still wider than the measure (TeX also compresses glyphs
  // slightly through microtype) is tightened: first its spaces, then its
  // letters by at most 2 %.
  // Blocks with their own measure (list items, the abstract, captions) start
  // --tl-x from the left edge of the text block, as in the PDF.
  function place() {
    const article = document.querySelector("article");
    if (!article) return;
    const cs = getComputedStyle(article);
    const left = article.getBoundingClientRect().left + parseFloat(cs.paddingLeft) +
                 parseFloat(cs.borderLeftWidth);
    const blocks = [...document.querySelectorAll(".tex-lines.tl-measure")];
    blocks.forEach(el => el.style.removeProperty("--tl-dx"));
    for (const el of blocks) {
      const x = parseFloat(el.style.getPropertyValue("--tl-x")) * 96 / 72 || 0;
      const dx = left + x - el.getBoundingClientRect().left;
      el.style.setProperty("--tl-dx", `${dx.toFixed(2)}px`);
    }
  }
  // The right edge of what a line shows, and its text outside formulas.
  // MathJax keeps a visually hidden MathML copy of every formula for screen
  // readers; it is laid out in the text font and can reach past the visible
  // formula, so formulas are measured by their own box only.
  function extent(line) {
    let right = -Infinity, text = "";
    const walker = document.createTreeWalker(line, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT, {
      acceptNode: n => n.parentElement.closest("mjx-container, .msp")
        ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT,
    });
    const range = document.createRange();
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      let rects;
      if (n.nodeType === 1) {
        if (!n.matches("mjx-container")) continue;
        rects = [n.getBoundingClientRect()];
      } else {
        text += n.data;
        if (!n.data.trim()) continue;
        range.selectNodeContents(n);
        rects = range.getClientRects();
      }
      for (const r of rects) if (r.width > 0 && r.right > right) right = r.right;
    }
    return { right, text };
  }
  function fit() {
    if (!document.body.classList.contains("pdf-lines")) return;
    place();
    for (const line of document.querySelectorAll(".tex-lines .tl")) {
      line.style.wordSpacing = line.style.letterSpacing = "";
      line.querySelectorAll("mjx-container[style]").forEach(m => { m.style.fontSize = ""; });
      const box = line.getBoundingClientRect();
      const { right, text } = extent(line);
      const excess = right - box.right;
      if (excess <= 0.5) continue;
      const spaces = (text.trim().match(/\s+/g) || []).length;
      const fontPx = parseFloat(getComputedStyle(line).fontSize);
      const wordCut = Math.min(excess / Math.max(spaces, 1), 0.06 * fontPx);
      line.style.wordSpacing = `calc(-0.111em - ${wordCut.toFixed(2)}px)`;
      const left = excess - wordCut * spaces;
      if (left > 0.5) {
        const letters = text.replace(/\s/g, "").length || 1;
        line.style.letterSpacing = `-${Math.min(left / letters, 0.02 * fontPx).toFixed(3)}px`;
      }
      // MathJax may set inline math a little wider than TeX: scale it by at most 5 %.
      const still = extent(line).right - box.right;
      const maths = line.querySelectorAll("mjx-container");
      if (still > 0.5 && maths.length) {
        const mathW = [...maths].reduce((w, m) => w + m.getBoundingClientRect().width, 0);
        const scale = Math.max(0.95, 1 - still / mathW);
        maths.forEach(m => { m.style.fontSize = `${(scale * 100).toFixed(1)}%`; });
      }
    }
  }
  function apply() {
    const fits = document.documentElement.clientWidth >= measure + 48;
    const wanted = localStorage.getItem(KEY) !== "reflow";
    document.body.classList.toggle("pdf-lines", fits && wanted);
    if (!(fits && wanted)) {
      for (const line of document.querySelectorAll(".tex-lines .tl[style]")) {
        line.style.wordSpacing = line.style.letterSpacing = "";
      }
      document.querySelectorAll(".tex-lines mjx-container[style]").forEach(m => { m.style.fontSize = ""; });
    }
    button.hidden = !fits;
    button.textContent = wanted ? "Line breaks: as in the PDF (switch to reflow)"
                                : "Line breaks: reflowed (switch to the PDF's)";
    fit();
  }
  button.onclick = () => {
    localStorage.setItem(KEY, localStorage.getItem(KEY) === "reflow" ? "pdf" : "reflow");
    apply();
  };
  window.addEventListener("resize", apply);
  apply();
  // Fit once the fonts are in and MathJax has typeset the inline math.
  const typeset = () => (window.MathJax && MathJax.startup && MathJax.startup.promise) || Promise.resolve();
  window.addEventListener("load", () => {
    Promise.all([document.fonts.ready, typeset()]).then(fit);
  });
})();

(async function () {
  const base = document.body.dataset.base || ".";
  const [anchors, repro, derivations, siteInfo] = await Promise.all([
    fetch(`${base}/data/equation-anchors.json`).then(r => r.ok ? r.json() : []),
    fetch(`${base}/data/examples.json`).then(r => r.ok ? r.json() : []),
    fetch(`${base}/data/derivation-checks.json`).then(r => r.ok ? r.json() : []),
    fetch(`${base}/data/site.json`).then(r => r.ok ? r.json() : {}),
  ]);

  const panel = document.querySelector(".inspector");
  const frame = panel.querySelector("iframe");
  const titleEl = panel.querySelector(".title");
  const tabsEl = panel.querySelector(".tabs");
  const roleEl = panel.querySelector(".role");
  const newTab = panel.querySelector("a.newtab");
  let activeButton = null;

  function viewerUrl(impl) {
    const q = new URLSearchParams({ file: impl.file });
    if (impl.line) q.set("line", impl.line);
    if (impl.line_end) q.set("end", impl.line_end);
    return `${base}/code/viewer.html?${q}&embed=1`;
  }

  function open(title, items, button) {
    if (activeButton) activeButton.classList.remove("active");
    activeButton = button; button.classList.add("active");
    titleEl.textContent = title;
    tabsEl.replaceChildren();
    const show = (item, tab) => {
      frame.src = item.url;
      newTab.href = item.url.replace(/[&?]embed=1/, "");
      roleEl.textContent = item.role || "";
      tabsEl.querySelectorAll("button").forEach(b => b.classList.toggle("on", b === tab));
    };
    if (items.length > 1) {
      items.forEach((item, i) => {
        const tab = document.createElement("button");
        tab.textContent = item.tab;
        tab.onclick = () => show(item, tab);
        tabsEl.append(tab);
        if (i === 0) show(item, tab);
      });
    } else {
      show(items[0], null);
    }
    document.body.classList.add("inspecting");
    shiftPage();
  }

  // Slide the text left into free space so the inspector covers as little of it as possible.
  const pageEl = document.querySelector(".page");
  const article = document.querySelector("article");
  function shiftPage() {
    if (!document.body.classList.contains("inspecting")) { pageEl.style.transform = ""; return; }
    pageEl.style.transform = "";
    const rect = article.getBoundingClientRect();
    const panelLeft = window.innerWidth - panel.getBoundingClientRect().width;
    const need = rect.right + 24 - panelLeft;
    const room = rect.left - 16;
    const shift = Math.max(0, Math.min(need, room));
    pageEl.style.transform = shift ? `translateX(${-shift}px)` : "";
  }
  window.addEventListener("resize", shiftPage);

  function close() {
    document.body.classList.remove("inspecting");
    pageEl.style.transform = "";
    if (activeButton) activeButton.classList.remove("active");
    activeButton = null;
  }
  panel.querySelector("button.close").onclick = close;
  document.addEventListener("keydown", e => { if (e.key === "Escape") close(); });

  function note(host, kind, glyph, what, where, onClick) {
    host.classList.add("mnote-host");
    // One margin column per host; several notes stack inside it.
    let aside = [...host.children].find(c => c.matches("aside.mnote"));
    if (!aside) { aside = document.createElement("aside"); aside.className = "mnote"; host.prepend(aside); }
    const b = document.createElement("button");
    b.className = `inspect ${kind}`;
    b.innerHTML = `<span class="glyph">${glyph}</span><span><span class="what"></span><span class="where"></span></span>`;
    b.querySelector(".what").textContent = what;
    b.querySelector(".where").textContent = where;
    b.onclick = () => onClick(b);
    aside.append(b);
  }

  const eqBlock = id => { const el = document.getElementById(id); return el && (el.closest(".eqblock") || el); };

  // Equations with an implementation in code.
  for (const eq of anchors) {
    const impls = (eq.implementations || []).filter(i => i.line);
    if (!impls.length) continue;
    const block = eqBlock(eq.label);
    if (!block) continue;
    const objs = [...new Set(impls.map(i => i.object))];
    const first = impls[0];
    note(block, "code", siteInfo.code_label || "CODE", objs.join(", "), `${first.file.split("/").pop()}:${first.line}`, btn =>
      open(`Eq. ${eq.number || ""} — ${objs.join(", ")}`,
        impls.map(i => ({
          tab: `${i.object}${i.method ? "::" + i.method : ""}`,
          url: viewerUrl(i),
          role: i.role,
        })), btn));
  }

  // Equations with a symbolic (SymPy) derivation check.
  const byLabel = new Map();
  for (const d of derivations) for (const l of d.labels) {
    if (!byLabel.has(l)) byLabel.set(l, []);
    byLabel.get(l).push(d);
  }
  const numberOf = new Map(anchors.map(a => [a.label, a.number]));
  for (const [label, checks] of byLabel) {
    const block = eqBlock(label);
    if (!block) continue;
    const scripts = [...new Set(checks.map(c => c.script.split("/").pop()))];
    note(block, "proof", "SymPy", checks.length === 1 ? checks[0].name : `${checks.length} symbolic checks`,
      scripts.join(", "), btn =>
      open(`Eq. ${numberOf.get(label) || ""} — derivation check`,
        checks.map(c => ({
          tab: c.name,
          url: viewerUrl({ file: c.script, line: c.line }),
          role: `${c.statement} Run: ${c.run}`,
        })), btn));
  }

  // Figures and tables produced by a reproducible example.
  for (const ex of repro) {
    for (const label of ex.labels || []) {
      const marker = document.getElementById(label);
      if (!marker) continue;
      const host = marker.closest(".figure, .table, div.float") || marker.parentElement;
      const url = `${base}/reproduce/${ex.id}.html?embed=1`;
      note(host, "repro", ex.status === "complete" ? "RUN" : "RUN…",
        `Reproduce: ${ex.title}`, `${(ex.files || []).length} files · ${ex.status}`,
        btn => open(`Reproduce — ${ex.title}`, [{ tab: "instructions", url, role: "" }], btn));
    }
  }

  // Deep link: ?inspect=<label> opens that label's margin note.
  const want = new URLSearchParams(location.search).get("inspect");
  if (want) {
    const host = document.getElementById(want);
    const kind = new URLSearchParams(location.search).get("kind");
    const pick = h => h && (kind ? h.querySelector(`.mnote button.${kind}`) : h.querySelector(".mnote button"));
    const btn = host && (pick(host) ||
      host.closest(".mnote-host")?.querySelector(".mnote button"));
    if (btn) { if (!new URLSearchParams(location.search).get("noscroll")) host.scrollIntoView({ block: "center" }); btn.click(); }
  }

  // Equation reference links: hovering 1 s shows the equation in a popup.
  const HOVER_MS = 1000, LEAVE_MS = 250;
  const pop = document.createElement("div");
  pop.className = "eqpop"; pop.setAttribute("role", "tooltip"); pop.hidden = true;
  document.body.append(pop);
  let showTimer = 0, hideTimer = 0, popFor = null;
  function showPop(a) {
    const el = document.getElementById(decodeURIComponent(a.hash.slice(1)));
    const target = el && (el.closest(".eqblock") || el);
    const math = target && target.querySelector("mjx-container");
    if (!math) return;
    const copy = math.cloneNode(true);
    copy.querySelectorAll("[id]").forEach(el => el.removeAttribute("id"));
    copy.removeAttribute("id");
    const head = document.createElement("div");
    head.className = "eqpop-head";
    head.textContent = `Equation ${a.textContent.trim()}`;
    pop.replaceChildren(head, copy);
    pop.hidden = false; popFor = a;
    a.setAttribute("aria-describedby", "eqpop");
    pop.id = "eqpop";
    // Place below the link, or above it when there is no room; keep inside the window.
    const r = a.getBoundingClientRect();
    const w = Math.min(pop.scrollWidth, window.innerWidth - 16);
    const left = Math.max(8, Math.min(r.left, window.innerWidth - w - 8));
    const below = r.bottom + 6, h = pop.offsetHeight;
    const top = below + h > window.innerHeight - 8 && r.top - 6 - h > 8 ? r.top - 6 - h : below;
    pop.style.left = `${left + scrollX}px`;
    pop.style.top = `${top + scrollY}px`;
  }
  function hidePop() {
    clearTimeout(showTimer); clearTimeout(hideTimer);
    if (popFor) popFor.removeAttribute("aria-describedby");
    pop.hidden = true; popFor = null;
  }
  function arm(a) {
    clearTimeout(hideTimer);
    if (popFor === a) return;
    clearTimeout(showTimer);
    showTimer = setTimeout(() => showPop(a), HOVER_MS);
  }
  function disarm() {
    clearTimeout(showTimer);
    clearTimeout(hideTimer);
    hideTimer = setTimeout(hidePop, LEAVE_MS);
  }
  document.addEventListener("mouseover", e => {
    const a = e.target.closest("a.eqref");
    if (a) arm(a); else if (e.target.closest(".eqpop")) clearTimeout(hideTimer);
  });
  document.addEventListener("mouseout", e => {
    const from = e.target.closest("a.eqref, .eqpop");
    if (from && !from.contains(e.relatedTarget)) disarm();
  });
  document.addEventListener("focusin", e => { const a = e.target.closest("a.eqref"); if (a) arm(a); });
  document.addEventListener("focusout", e => { if (e.target.closest("a.eqref")) disarm(); });
  document.addEventListener("keydown", e => { if (e.key === "Escape") hidePop(); });
  window.addEventListener("resize", hidePop);

  // Equation reference links: scroll and flash the target block.
  document.addEventListener("click", e => {
    const a = e.target.closest("a.eqref");
    if (!a) return;
    hidePop();
    const target = document.getElementById(decodeURIComponent(a.hash.slice(1)));
    if (!target) return;
    e.preventDefault();
    target.scrollIntoView({ behavior: "smooth", block: "center" });
    target.classList.remove("target-flash"); void target.offsetWidth; target.classList.add("target-flash");
    history.replaceState(null, "", a.hash);
  });
})();
