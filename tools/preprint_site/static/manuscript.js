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

  // Reference popups: hovering a reference link for 1 s (or focusing it) shows
  // what it points to. Equation references show the equation; citations show
  // the bibliography entry, with its DOI opening in a new tab; section and
  // appendix references show the heading and the section's first paragraph.
  // The popup stays open while the pointer is over it, so its links can be used.
  const HOVER_MS = 1000, LEAVE_MS = 300;
  const pop = document.createElement("div");
  pop.className = "eqpop"; pop.id = "eqpop"; pop.setAttribute("role", "tooltip"); pop.hidden = true;
  document.body.append(pop);
  let showTimer = 0, hideTimer = 0, popFor = null;
  const REF = "a.eqref, .cite a[href^='#'], a[href^='#'][data-ref='sec']";
  const targetOf = a => a.hash && document.getElementById(decodeURIComponent(a.hash.slice(1)));
  // Mark section and appendix references: tex4ht links them to the anchor in the heading.
  for (const a of article.querySelectorAll("a[href^='#']:not(.eqref)")) {
    if (a.closest(".cite, .mnote")) continue;
    const t = targetOf(a);
    if (t && t.closest("h2, h3, h4, h5, h6") && !t.closest(".likesectionHead, .abstracttitle")) a.dataset.ref = "sec";
  }
  // A copy for the popup: no ids (they would duplicate), no margin notes, and
  // PDF-line spans flattened back into running text.
  function copyOf(el) {
    const c = el.cloneNode(true);
    c.removeAttribute("id");
    c.querySelectorAll("[id]").forEach(x => x.removeAttribute("id"));
    c.querySelectorAll("aside.mnote, .lbl").forEach(x => x.remove());
    c.classList.remove("tex-lines", "tl-measure", "mnote-host");
    c.removeAttribute("style");
    return c;
  }
  const headOf = text => { const h = document.createElement("div"); h.className = "eqpop-head"; h.textContent = text; return h; };
  function equationPop(a) {
    const el = targetOf(a);
    const math = el && (el.closest(".eqblock") || el).querySelector("mjx-container");
    return math && [headOf(`Equation ${a.textContent.trim()}`), copyOf(math)];
  }
  function citationPop(a) {
    const anchor = targetOf(a), entry = anchor && anchor.closest(".bibitem");
    if (!entry) return null;
    const body = copyOf(entry);
    body.className = "pop-bib";
    body.querySelector(".biblabel")?.remove();
    for (const link of body.querySelectorAll("a[href]")) {
      if (link.getAttribute("href").startsWith("#")) continue;
      link.target = "_blank"; link.rel = "noopener";
    }
    return [headOf(`Reference [${a.textContent.trim()}]`), body];
  }
  function sectionPop(a) {
    const heading = targetOf(a)?.closest("h2, h3, h4, h5, h6");
    if (!heading) return null;
    const level = +heading.tagName[1];
    const mark = heading.querySelector(".titlemark")?.textContent.trim() || a.textContent.trim();
    const title = [...heading.childNodes].filter(n => !(n.nodeType === 1 && n.matches(".titlemark")))
      .map(n => n.textContent).join("").replace(/\s+/g, " ").trim();
    const kind = /^[A-Z](\.|$)/.test(mark) ? "Appendix" : "Section";
    // The first paragraph with text, looking into subsections if the section opens with one.
    let para = null;
    for (let n = heading.nextElementSibling; n; n = n.nextElementSibling) {
      const h = n.matches("h1, h2, h3, h4, h5, h6") ? +n.tagName[1] : 0;
      if (h && h <= level) break;
      if (n.matches("p") && n.textContent.replace(/\s+/g, "").length) { para = n; break; }
    }
    const t = document.createElement("div");
    t.className = "pop-title"; t.textContent = title;
    const out = [headOf(`${kind} ${mark}`), t];
    if (para) { const p = copyOf(para); p.className = "pop-para"; out.push(p); }
    return out;
  }
  function showPop(a) {
    const parts = a.matches(".eqref") ? equationPop(a) : a.closest(".cite") ? citationPop(a) : sectionPop(a);
    if (!parts) return;
    pop.replaceChildren(...parts);
    pop.classList.toggle("textpop", !a.matches(".eqref"));
    pop.scrollTop = 0;
    pop.hidden = false; popFor = a;
    a.setAttribute("aria-describedby", "eqpop");
    // Place below the link, or above it when there is no room; keep inside the window.
    const r = a.getBoundingClientRect();
    const w = Math.min(pop.offsetWidth, window.innerWidth - 16);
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
  // Links inside the popup (a DOI, a reference in a section's paragraph) do not open popups of their own.
  const refAt = el => !el.closest(".eqpop") && el.closest(REF);
  document.addEventListener("mouseover", e => {
    const a = refAt(e.target);
    if (a) arm(a); else if (e.target.closest(".eqpop")) clearTimeout(hideTimer);
  });
  document.addEventListener("mouseout", e => {
    const from = e.target.closest(".eqpop") || refAt(e.target);
    if (from && !from.contains(e.relatedTarget)) disarm();
  });
  document.addEventListener("focusin", e => {
    const a = refAt(e.target);
    if (a) arm(a); else if (e.target.closest(".eqpop")) clearTimeout(hideTimer);
  });
  document.addEventListener("focusout", e => {
    if ((refAt(e.target) || e.target.closest(".eqpop")) && !pop.contains(e.relatedTarget)) disarm();
  });
  document.addEventListener("keydown", e => { if (e.key === "Escape") hidePop(); });
  window.addEventListener("resize", hidePop);
  // Following a link: close the popup (a DOI opens in a new tab; others navigate).
  document.addEventListener("click", e => {
    if (e.target.closest(REF) || (e.target.closest(".eqpop a[href^='#']"))) hidePop();
  });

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

// Figures: a click anywhere in a figure opens it enlarged in a lightbox, drawn
// from the vector copy (fig/<name>.svg) when there is one. Zoom with the
// buttons, + / - / 0, Ctrl or ⌘ + wheel (or a pinch) and double-click; drag to
// pan; Esc, × or a click on the backdrop closes it. The open figure is kept
// across the live preview's reloads, so a regenerated plot reappears in place.
(function () {
  const figures = () => [...document.querySelectorAll("article .figure")].filter(f => f.querySelector("img"));
  if (!figures().length) return;
  const KEY = "preprint-site.lightbox";
  const box = document.createElement("div");
  box.className = "lightbox"; box.hidden = true;
  box.setAttribute("role", "dialog"); box.setAttribute("aria-modal", "true");
  box.innerHTML = `
    <div class="lb-bar">
      <span class="lb-title"></span>
      <button type="button" data-z="out" title="Zoom out (−)">−</button>
      <span class="lb-zoom" aria-live="polite"></span>
      <button type="button" data-z="in" title="Zoom in (+)">+</button>
      <button type="button" data-z="fit" title="Fit to window (0)">Fit</button>
      <button type="button" data-z="one" title="Printed size (1)">1:1</button>
      <a class="lb-open" target="_blank" rel="noopener" title="Open the image in a new tab">Open</a>
      <button type="button" class="lb-close" title="Close (Esc)" aria-label="Close">×</button>
    </div>
    <div class="lb-stage"><div class="lb-canvas"></div></div>
    <div class="lb-caption"></div>`;
  document.body.append(box);
  const stage = box.querySelector(".lb-stage"), canvas = box.querySelector(".lb-canvas");
  const zoomLabel = box.querySelector(".lb-zoom");
  let imgs = [], base = [], scale = 1, fitScale = 1, lastFocus = null, current = null;

  const keyOf = fig => fig.querySelector(".lbl[id]")?.id || `#${figures().indexOf(fig)}`;
  const figOf = key => key.startsWith("#") ? figures()[+key.slice(1)]
    : document.getElementById(key)?.closest(".figure");

  function layout(anchor) {
    // Keep the point under `anchor` (client x, y) fixed while the scale changes.
    const r = stage.getBoundingClientRect();
    const ax = anchor ? anchor[0] - r.left : r.width / 2, ay = anchor ? anchor[1] - r.top : r.height / 2;
    const fx = (stage.scrollLeft + ax) / Math.max(canvas.offsetWidth, 1);
    const fy = (stage.scrollTop + ay) / Math.max(canvas.offsetHeight, 1);
    imgs.forEach((im, i) => { im.style.width = `${base[i][0] * scale}px`; im.style.height = `${base[i][1] * scale}px`; });
    stage.scrollLeft = fx * canvas.offsetWidth - ax;
    stage.scrollTop = fy * canvas.offsetHeight - ay;
    zoomLabel.textContent = `${Math.round(scale * 100)}%`;
    stage.classList.toggle("pannable", stage.scrollWidth > stage.clientWidth + 1 || stage.scrollHeight > stage.clientHeight + 1);
  }
  function fit() {
    const pad = 32, gap = 16;
    const w = Math.max(...base.map(b => b[0])), h = base.reduce((s, b) => s + b[1], 0) + gap * (base.length - 1);
    fitScale = Math.min((stage.clientWidth - pad) / w, (stage.clientHeight - pad) / h);
    scale = fitScale; layout();
  }
  function zoom(f, anchor) { scale = Math.min(12, Math.max(0.1, scale * f)); layout(anchor); }

  function open(fig) {
    current = fig; lastFocus = document.activeElement;
    const src = [...fig.querySelectorAll("img")];
    // Printed size: tex4ht sets width/height to the size in TeX points; 1 pt = 4/3 px.
    base = src.map(im => {
      const w = +im.getAttribute("width") || im.naturalWidth, h = +im.getAttribute("height") || im.naturalHeight;
      return [w * 4 / 3, h * 4 / 3];
    });
    imgs = src.map(im => {
      const big = new Image();
      big.alt = im.alt || "figure"; big.draggable = false;
      const png = im.getAttribute("src");
      const svg = /\.png$/i.test(png) ? png.replace(/\.png$/i, ".svg") : png;
      big.onerror = () => { big.onerror = null; big.src = png; };
      big.src = svg;
      return big;
    });
    canvas.replaceChildren(...imgs);
    box.querySelector(".lb-open").href = imgs[0].src;
    imgs[0].addEventListener("error", () => { box.querySelector(".lb-open").href = imgs[0].getAttribute("src"); });
    const cap = fig.querySelector(".caption");
    const capCopy = cap ? cap.cloneNode(true) : document.createElement("div");
    capCopy.querySelectorAll("[id]").forEach(el => el.removeAttribute("id"));
    box.querySelector(".lb-caption").replaceChildren(...capCopy.childNodes);
    box.querySelector(".lb-title").textContent = cap?.querySelector(".id")?.textContent.replace(/:\s*$/, "") || "Figure";
    box.hidden = false;
    document.documentElement.classList.add("lightbox-open");
    fit(); stage.scrollTo(0, 0);
    box.querySelector(".lb-close").focus({ preventScroll: true });
    try { sessionStorage.setItem(KEY, keyOf(fig)); } catch (_) { /* storage off */ }
  }
  function close() {
    if (box.hidden) return;
    box.hidden = true; current = null;
    document.documentElement.classList.remove("lightbox-open");
    canvas.replaceChildren();
    try { sessionStorage.removeItem(KEY); } catch (_) { /* storage off */ }
    if (lastFocus && lastFocus.focus) lastFocus.focus({ preventScroll: true });
  }

  // Open: any click in a figure, except on its links, buttons and margin notes,
  // and not when the click ends a text selection (the preview's Ask uses those).
  document.addEventListener("click", e => {
    if (e.button !== 0 || e.defaultPrevented) return;
    const fig = e.target.closest("article .figure");
    if (!fig || !fig.querySelector("img") || e.target.closest("a, button, input, textarea, .mnote")) return;
    const sel = getSelection();
    if (sel && !sel.isCollapsed && fig.contains(sel.anchorNode)) return;
    open(fig);
  });
  figures().forEach(fig => {
    fig.classList.add("zoomable");
    fig.querySelectorAll("img").forEach(im => {
      im.tabIndex = 0; im.setAttribute("role", "button");
      im.setAttribute("aria-label", "Enlarge figure"); im.title = "Click to enlarge";
    });
  });
  document.addEventListener("keydown", e => {
    if (box.hidden) {
      const fig = e.target.closest && e.target.closest("article .figure");
      if (fig && e.target.matches("img") && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); open(fig); }
      return;
    }
    if (e.key === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); close(); return; }
    if (e.target.closest && e.target.closest("input, textarea, [contenteditable]")) return;
    if (e.key === "+" || e.key === "=") zoom(1.25);
    else if (e.key === "-" || e.key === "_") zoom(0.8);
    else if (e.key === "0") fit();
    else if (e.key === "1") { scale = 1; layout(); }
    else if (e.key === "Tab") {   // keep focus inside the dialog
      const f = [...box.querySelectorAll("button, a[href]")];
      const i = f.indexOf(document.activeElement);
      e.preventDefault(); f[(i + (e.shiftKey ? f.length - 1 : 1)) % f.length].focus();
    }
  }, true);

  box.querySelector(".lb-bar").addEventListener("click", e => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.classList.contains("lb-close")) close();
    else if (b.dataset.z === "in") zoom(1.25);
    else if (b.dataset.z === "out") zoom(0.8);
    else if (b.dataset.z === "fit") fit();
    else if (b.dataset.z === "one") { scale = 1; layout(); }
  });
  // Backdrop: a click outside the figure itself closes (not after a drag).
  let drag = null, moved = false;
  stage.addEventListener("click", e => { if (!moved && !e.target.closest("img")) close(); });
  box.querySelector(".lb-caption").addEventListener("click", e => { if (e.target === e.currentTarget) close(); });
  stage.addEventListener("dblclick", e => {
    if (!e.target.closest("img")) return;
    if (scale > fitScale * 1.05) fit(); else zoom(2.5 / Math.max(scale / fitScale, 1), [e.clientX, e.clientY]);
  });
  stage.addEventListener("wheel", e => {
    if (!(e.ctrlKey || e.metaKey)) return;   // plain wheel scrolls; Ctrl/⌘ or a pinch zooms
    e.preventDefault();
    zoom(Math.exp(-e.deltaY * (e.deltaMode ? 0.05 : 0.002)), [e.clientX, e.clientY]);
  }, { passive: false });
  stage.addEventListener("pointerdown", e => {
    moved = false;
    if (e.button !== 0 || !stage.classList.contains("pannable")) return;
    drag = { x: e.clientX, y: e.clientY, l: stage.scrollLeft, t: stage.scrollTop, id: e.pointerId };
  });
  stage.addEventListener("pointermove", e => {
    if (!drag || e.pointerId !== drag.id) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (!moved && Math.hypot(dx, dy) > 4) { moved = true; stage.setPointerCapture(e.pointerId); stage.classList.add("dragging"); }
    if (moved) { stage.scrollLeft = drag.l - dx; stage.scrollTop = drag.t - dy; }
  });
  const endDrag = () => { drag = null; stage.classList.remove("dragging"); };
  stage.addEventListener("pointerup", endDrag);
  stage.addEventListener("pointercancel", endDrag);
  window.addEventListener("resize", () => { if (!box.hidden && Math.abs(scale - fitScale) < 1e-6) fit(); });

  // Reopen after a live-preview reload (same tab, same figure).
  try {
    const key = sessionStorage.getItem(KEY);
    const fig = key && figOf(key);
    if (fig) (window.MathJax?.startup?.promise || Promise.resolve()).then(() => open(fig));
    else if (key) sessionStorage.removeItem(KEY);
  } catch (_) { /* storage off */ }
  window.preprintLightbox = { open, close, get current() { return current; } };
})();
