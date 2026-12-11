/* Trilha de estudo — monta barra superior, menu, navegação entre capítulos e realce de Python.
 * Cada página só precisa de <body data-page="arquivo.html"> e do conteúdo em <main class="content">. */
(function () {
  "use strict";

  const CAPITULOS = [
    { parte: "Comece aqui", itens: [["index.html", "Como usar esta trilha"]] },
    { parte: "Parte 1 · Python pelo bot", itens: [
      ["01-projeto.html", "1. O projeto como pacote"],
      ["02-tipos.html", "2. Tipos e estruturas de dados"],
      ["03-funcoes.html", "3. Funções"],
      ["04-classes.html", "4. Classes e dataclasses"],
      ["05-fluxo.html", "5. Fluxo, laços e comprehensions"],
      ["06-erros.html", "6. Exceções"],
      ["07-texto-regex.html", "7. Texto, Unicode e regex"],
      ["08-biblioteca.html", "8. Biblioteca padrão e pacotes"],
    ] },
    { parte: "Parte 2 · Lendo o código", itens: [["codigo.html", "Leitor de código comentado"]] },
    { parte: "Parte 3 · Arquitetura e design", itens: [
      ["09-arquitetura.html", "9. Arquitetura"],
      ["10-padroes.html", "10. Padrões de projeto"],
      ["11-decisoes.html", "11. Decisões e trade-offs"],
    ] },
    { parte: "Parte 4 · Qualidade e prática", itens: [
      ["12-testes.html", "12. Testes"],
      ["13-exercicios.html", "13. Exercícios e desafios"],
    ] },
  ];

  const page = document.body.dataset.page || "index.html";
  const flat = CAPITULOS.flatMap((g) => g.itens);

  /* ---------- Barra superior ---------- */
  const top = document.createElement("header");
  top.className = "topbar";
  top.innerHTML = `
    <button class="icon-btn menu-btn" id="menuBtn" aria-label="Abrir menu">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 6h16M4 12h16M4 18h16"/></svg>
    </button>
    <a class="brand" href="../index.html" aria-label="Documentação do ThreadPulse">
      <img class="logo-dark" src="../assets/img/threadpulse-logo-white.svg" alt="ThreadPulse">
      <img class="logo-light" src="../assets/img/threadpulse-logo.svg" alt="ThreadPulse">
      <span class="tag">trilha de estudo</span>
    </a>
    <div class="spacer"></div>
    <a class="btn back" href="../index.html">← <span>Documentação</span></a>
    <button class="icon-btn" id="themeBtn" aria-label="Alternar tema claro/escuro">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>
    </button>`;
  document.body.prepend(top);

  /* ---------- Menu lateral ---------- */
  const sidebar = document.getElementById("sidebar");
  if (sidebar) {
    let html = "";
    for (const g of CAPITULOS) {
      html += `<div class="nav-group">${g.parte}</div>`;
      for (const [href, label] of g.itens) {
        html += `<a href="${href}"${href === page ? ' class="active" aria-current="page"' : ""}>${label}</a>`;
      }
    }
    sidebar.insertAdjacentHTML("afterbegin", html);
  }

  /* ---------- Anterior / próximo ---------- */
  const main = document.querySelector("main.content");
  const idx = flat.findIndex(([h]) => h === page);
  if (main && idx >= 0 && !document.body.classList.contains("reader")) {
    const prev = flat[idx - 1], next = flat[idx + 1];
    const pager = document.createElement("nav");
    pager.className = "pager";
    pager.setAttribute("aria-label", "Navegação entre capítulos");
    pager.innerHTML =
      (prev ? `<a href="${prev[0]}"><small>← Anterior</small>${prev[1]}</a>` : "<span></span>") +
      (next ? `<a class="next" href="${next[0]}"><small>Próximo →</small>${next[1]}</a>` : "<span></span>");
    main.appendChild(pager);
  }

  /* ---------- Tema e menu mobile ---------- */
  document.getElementById("themeBtn").addEventListener("click", () => {
    const root = document.documentElement;
    const nextTheme = root.dataset.theme === "light" ? "dark" : "light";
    root.dataset.theme = nextTheme;
    try { localStorage.setItem("tp-theme", nextTheme); } catch (e) { /* sem armazenamento */ }
  });
  document.getElementById("menuBtn").addEventListener("click", () => document.body.classList.toggle("nav-open"));
  if (sidebar) sidebar.addEventListener("click", (e) => { if (e.target.closest("a")) document.body.classList.remove("nav-open"); });

  /* ---------- Realce de Python ---------- */
  const KW = new Set("False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield match case".split(" "));
  const BI = new Set("print len range enumerate zip sorted min max sum any all isinstance int float str bool list dict set tuple frozenset type super object property classmethod staticmethod open next iter round abs getattr setattr hasattr Exception ValueError TypeError KeyError OSError AssertionError SystemExit KeyboardInterrupt".split(" "));
  const TOKEN = /("""[\s\S]*?"""|'''[\s\S]*?'''|[rRbBfFuU]{0,2}"(?:\\.|[^"\\\n])*"|[rRbBfFuU]{0,2}'(?:\\.|[^'\\\n])*'|#[^\n]*|@[A-Za-z_][\w.]*|\b\d[\d_]*(?:\.\d+)?(?:e[+-]?\d+)?\b|\b[A-Za-z_]\w*\b)/g;
  const esc = (s) => s.replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));

  /** Devolve o código realçado, já separado em linhas (cada linha é HTML fechado). */
  function highlightLines(src) {
    const spans = []; // [classe|null, texto]
    let last = 0, prevWord = "";
    src.replace(TOKEN, (m, _g, offset) => {
      if (offset > last) spans.push([null, src.slice(last, offset)]);
      let cls = null;
      const c0 = m[0];
      if (c0 === "#") cls = "tok-c";
      else if (c0 === "@") cls = "tok-d";
      else if (/^[rRbBfFuU]{0,2}["']/.test(m) && /["']$/.test(m)) cls = "tok-s";
      else if (/^\d/.test(m)) cls = "tok-n";
      else if (KW.has(m)) cls = "tok-k";
      else if (m === "self" || m === "cls") cls = "tok-self";
      else if (prevWord === "def" || prevWord === "class") cls = "tok-f";
      else if (BI.has(m)) cls = "tok-b";
      if (/^[A-Za-z_]/.test(m) && cls !== "tok-s") prevWord = m;
      spans.push([cls, m]);
      last = offset + m.length;
      return m;
    });
    if (last < src.length) spans.push([null, src.slice(last)]);
    const lines = [""];
    for (const [cls, text] of spans) {
      const parts = text.split("\n");
      parts.forEach((p, i) => {
        if (i > 0) lines.push("");
        if (p) lines[lines.length - 1] += cls ? `<span class="${cls}">${esc(p)}</span>` : esc(p);
      });
    }
    return lines;
  }
  window.TPHighlight = highlightLines;

  document.querySelectorAll("pre > code.py").forEach((code) => {
    code.innerHTML = highlightLines(code.textContent.replace(/^\n/, "").replace(/\s+$/, "")).join("\n");
  });

  /* ---------- Copiar ---------- */
  document.querySelectorAll("main pre").forEach((pre) => {
    if (pre.closest(".lit") || pre.classList.contains("tree")) return;
    const btn = document.createElement("button");
    btn.className = "copy"; btn.type = "button"; btn.textContent = "Copiar";
    btn.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(pre.querySelector("code").innerText); btn.textContent = "Copiado!"; btn.classList.add("done"); }
      catch (e) { btn.textContent = "Selecione e copie"; }
      setTimeout(() => { btn.textContent = "Copiar"; btn.classList.remove("done"); }, 1600);
    });
    pre.appendChild(btn);
  });
})();
