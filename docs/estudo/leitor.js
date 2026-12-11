/* Leitor de código comentado.
 *
 * Mostra um arquivo de fonte/threadpulse/ com as notas de notas.js lado a lado.
 * Cada nota começa na primeira linha (depois da nota anterior) que contém o texto
 * de "at" e vai até a linha antes da próxima nota. Assim, se o código mudar um
 * pouco, as notas continuam no lugar certo; se um "at" sumir, o leitor avisa.
 *
 * URL: codigo.html?f=matching.py&q=def evaluate   (q é opcional: destaca e rola até a linha)
 */
(function () {
  "use strict";

  const ORDEM = [
    ["__init__.py", "versão do pacote"],
    ["__main__.py", "python -m threadpulse"],
    ["models.py", "o Post"],
    ["textutils.py", "normalizar texto"],
    ["matching.py", "motor de regras"],
    ["i18n.py", "rótulos PT/EN"],
    ["http.py", "cliente HTTP"],
    ["collectors/base.py", "contrato das fontes"],
    ["collectors/replay.py", "fonte de arquivo"],
    ["collectors/bluesky.py", "fonte ao vivo"],
    ["collectors/reddit.py", "fonte legada"],
    ["collectors/__init__.py", "registro"],
    ["notifiers/base.py", "contrato dos avisos"],
    ["notifiers/console.py", "saída do dry-run"],
    ["notifiers/discord.py", "embeds no Discord"],
    ["storage.py", "SQLite"],
    ["config.py", "ler e validar a config"],
    ["pipeline.py", "o fluxo completo"],
    ["cli.py", "linha de comando"],
  ];

  const params = new URLSearchParams(location.search);
  const file = ORDEM.some(([f]) => f === params.get("f")) ? params.get("f") : "models.py";
  const query = params.get("q");

  const sidebar = document.getElementById("sidebar");
  sidebar.insertAdjacentHTML("beforeend",
    `<div class="nav-group">Arquivos · ordem de leitura</div>` +
    ORDEM.map(([f, d], i) => `<a class="file${f === file ? " active" : ""}" href="codigo.html?f=${encodeURIComponent(f)}">${String(i + 1).padStart(2, "0")} ${f}<br><small>${d}</small></a>`).join(""));
  // "Leitor de código comentado" fica ativo junto com o arquivo
  const activeFile = sidebar.querySelector("a.file.active");
  if (activeFile) setTimeout(() => activeFile.scrollIntoView({ block: "center" }), 50);

  const out = document.getElementById("reader");
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  function render(src) {
    const info = (window.NOTAS || {})[file] || { resumo: "<p>Ainda não há notas para este arquivo.</p>", blocos: [] };
    const raw = src.replace(/\r\n/g, "\n").replace(/\n$/, "").split("\n");
    const lines = window.TPHighlight(raw.join("\n"));

    // Resolve onde cada nota começa
    const missing = [];
    const blocks = [];
    let from = 0;
    for (const b of info.blocos) {
      const i = raw.findIndex((l, n) => n >= from && l.includes(b.at));
      if (i < 0) { missing.push(b.at); continue; }
      // Decoradores logo acima (@property, @dataclass…) pertencem ao mesmo bloco.
      let start = i;
      while (start > from && raw[start - 1].trim().startsWith("@")) start--;
      blocks.push({ ...b, start });
      from = i + 1;
    }

    let qLine = -1;
    if (query) {
      qLine = raw.findIndex((l) => /^\s*(def|class|async def)\s/.test(l) && l.includes(query));
      if (qLine < 0) qLine = raw.findIndex((l) => l.includes(query));
    }

    const rows = [];
    if (!blocks.length || blocks[0].start > 0) {
      rows.push({ start: 0, end: (blocks[0] ? blocks[0].start : raw.length) - 1, plain: true });
    }
    blocks.forEach((b, k) => rows.push({ ...b, end: (blocks[k + 1] ? blocks[k + 1].start : raw.length) - 1 }));

    const idx = ORDEM.findIndex(([f]) => f === file);
    const prev = ORDEM[idx - 1], next = ORDEM[idx + 1];

    let html = `
      <div class="file-head">
        <h1>${esc(file)}</h1>
        <span class="stats">${raw.length} linhas · ${blocks.length} notas</span>
        <span class="spacer" style="flex:1"></span>
        <span class="view-toggle" role="group" aria-label="Modo de leitura">
          <button type="button" data-view="lit" aria-pressed="true">Código + notas</button>
          <button type="button" data-view="code" aria-pressed="false">Só código</button>
        </span>
      </div>
      <div class="file-intro">${info.resumo || ""}</div>`;
    if (missing.length) {
      html += `<div class="callout warn anchor-warn"><span class="ico">⚠️</span><p>O código mudou desde que as notas foram escritas: não encontrei ${missing.map((m) => `<code>${esc(m)}</code>`).join(", ")}. As outras notas continuam valendo.</p></div>`;
    }
    html += `<div class="lit" id="lit">`;
    for (const r of rows) {
      const code = [];
      for (let n = r.start; n <= r.end; n++) {
        code.push(`<span class="line${n === qLine ? " hl" : ""}" id="L${n + 1}"><span class="ln">${n + 1}</span>${lines[n] || ""}</span>`);
      }
      const isTarget = qLine >= r.start && qLine <= r.end;
      const note = r.plain
        ? `<div class="lit-note"><span class="lines">linhas ${r.start + 1}–${r.end + 1}</span>Sem nota: leia o código e siga para o próximo bloco.</div>`
        : `<div class="lit-note"><span class="lines">linhas ${r.start + 1}–${r.end + 1}</span><h4>${r.titulo}</h4>${r.texto}${r.ver ? `<div class="tags">${r.ver.map(([h, l]) => `<a href="${h}">${l}</a>`).join("")}</div>` : ""}</div>`;
      html += `<div class="lit-row${r.plain ? " plain" : ""}${isTarget ? " target" : ""}"><div class="lit-code"><pre><code>${code.join("")}</code></pre></div>${note}</div>`;
    }
    html += `</div>`;
    html += `<nav class="pager">${prev ? `<a href="codigo.html?f=${encodeURIComponent(prev[0])}"><small>← Arquivo anterior</small>${prev[0]}</a>` : "<span></span>"}${next ? `<a class="next" href="codigo.html?f=${encodeURIComponent(next[0])}"><small>Próximo arquivo →</small>${next[0]}</a>` : `<a class="next" href="09-arquitetura.html"><small>Próximo →</small>9. Arquitetura</a>`}</nav>`;
    out.innerHTML = html;
    document.title = `${file} · Leitor de código · ThreadPulse`;

    // Alternar modo de leitura
    out.querySelectorAll(".view-toggle button").forEach((b) => b.addEventListener("click", () => {
      out.querySelectorAll(".view-toggle button").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
      out.querySelectorAll(".lit-note").forEach((n) => (n.style.display = b.dataset.view === "code" ? "none" : ""));
      out.querySelectorAll(".lit-row").forEach((r) => (r.style.gridTemplateColumns = b.dataset.view === "code" ? "1fr" : ""));
    }));

    const hashLine = /^#L(\d+)$/.exec(location.hash);
    const target = hashLine ? document.getElementById("L" + hashLine[1]) : qLine >= 0 ? document.getElementById("L" + (qLine + 1)) : null;
    if (target) setTimeout(() => target.scrollIntoView({ block: "center" }), 60);
  }

  fetch("fonte/threadpulse/" + file)
    .then((r) => { if (!r.ok) throw new Error("HTTP " + r.status); return r.text(); })
    .then(render)
    .catch((e) => {
      out.innerHTML = `<div class="callout danger"><span class="ico">⚠️</span><p>Não consegui abrir <code>fonte/threadpulse/${esc(file)}</code> (${esc(e.message)}). Abra a documentação por um servidor (GitHub Pages ou <code>python -m http.server</code>), não direto do arquivo.</p></div>`;
    });
})();
