// Source viewer: ?file=<repo path>&line=N&end=M[&embed=1]
(async function () {
  const params = new URLSearchParams(location.search);
  const base = document.body.dataset.base || "..";
  if (params.get("embed")) document.body.classList.add("embedded");
  const files = await fetch(`${base}/data/files.json`).then(r => r.json());
  const meta = await fetch(`${base}/data/site.json`).then(r => r.json());

  const picker = document.getElementById("picker");
  const groups = {};
  for (const f of files) (groups[f.group] ||= []).push(f);
  for (const [g, list] of Object.entries(groups)) {
    const og = document.createElement("optgroup");
    og.label = g;
    for (const f of list) {
      const o = document.createElement("option");
      o.value = f.path; o.textContent = f.path;
      og.append(o);
    }
    picker.append(og);
  }

  const file = params.get("file") || files[0].path;
  const line = parseInt(params.get("line") || "0", 10);
  const end = parseInt(params.get("end") || params.get("line") || "0", 10);
  picker.value = file;
  picker.onchange = () => {
    const q = new URLSearchParams({ file: picker.value });
    if (params.get("embed")) q.set("embed", "1");
    location.search = q.toString();
  };

  const entry = files.find(f => f.path === file);
  document.getElementById("path").textContent = file;
  const gh = document.getElementById("github");
  gh.href = `${meta.repository}/blob/${meta.revision}/${file}${line ? `#L${line}-L${end}` : ""}`;

  const resp = await fetch(`${base}/code/files/${file}`);
  const text = resp.ok ? await resp.text() : `// ${file} is not published on this site.`;
  const lang = entry ? entry.language : "plaintext";
  const highlighted = hljs.highlight(text, { language: lang, ignoreIllegals: true }).value;

  // Split highlighted HTML into lines while keeping spans balanced.
  const lines = [];
  let open = [];
  for (const raw of highlighted.split("\n")) {
    let html = open.join("") + raw;
    for (const m of raw.matchAll(/<span[^>]*>|<\/span>/g)) {
      if (m[0] === "</span>") open.pop(); else open.push(m[0]);
    }
    html += "</span>".repeat(open.length);
    lines.push(html);
  }

  const body = document.getElementById("code");
  const frag = document.createDocumentFragment();
  lines.forEach((html, i) => {
    const n = i + 1;
    const row = document.createElement("div");
    row.className = "ln" + (line && n >= line && n <= end ? " hl" : "") + (n === line ? " principal" : "");
    row.id = `L${n}`;
    row.innerHTML = `<a class="no" href="#L${n}">${n}</a><code>${html || " "}</code>`;
    frag.append(row);
  });
  body.append(frag);
  document.getElementById("count").textContent = `${lines.length} lines`;

  const target = location.hash ? document.querySelector(location.hash) : document.getElementById(`L${line}`);
  if (target) {
    const top = target.offsetTop - Math.min(window.innerHeight * 0.28, 160);
    window.scrollTo({ top, behavior: "instant" });
  }
})();
