// Reproduction page: renders reproduce/<id>.md and lists every file the example needs.
(async function () {
  const params = new URLSearchParams(location.search);
  const base = document.body.dataset.base || "..";
  const id = document.body.dataset.example;
  const embed = params.get("embed");
  if (embed) document.body.classList.add("embedded");
  const examples = await fetch(`${base}/data/examples.json`).then(r => r.json());
  const ex = examples.find(e => e.id === id);
  const md = await fetch(`${base}/reproduce/${id}.md`).then(r => r.text());
  document.getElementById("readme").innerHTML = marked.parse(md);
  document.querySelectorAll("#readme pre code").forEach(el => hljs.highlightElement(el));

  const status = document.getElementById("status");
  status.textContent = ex.status;
  status.className = `badge ${ex.status}`;

  const list = document.getElementById("files");
  for (const f of ex.files) {
    const tr = document.createElement("tr");
    const q = new URLSearchParams({ file: f.path });
    if (embed) q.set("embed", "1");
    const url = `${base}/code/viewer.html?${q}`;
    tr.innerHTML = `<td class="filelist"><a></a></td><td></td>`;
    const a = tr.querySelector("a");
    a.textContent = f.path; a.href = url;
    tr.children[1].textContent = f.role || "";
    list.append(tr);
  }
})();
