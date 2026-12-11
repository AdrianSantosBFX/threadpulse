/* ThreadPulse docs — navegação, tema, abas, botões de copiar e playground. */
(function () {
  "use strict";

  const $ = (sel, el = document) => el.querySelector(sel);
  const $$ = (sel, el = document) => Array.from(el.querySelectorAll(sel));
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  /* ---------- Tema ---------- */
  $("#themeBtn").addEventListener("click", () => {
    const root = document.documentElement;
    const next = root.dataset.theme === "light" ? "dark" : "light";
    root.dataset.theme = next;
    try { localStorage.setItem("tp-theme", next); } catch (e) { /* armazenamento indisponível */ }
  });

  /* ---------- Menu mobile ---------- */
  $("#menuBtn").addEventListener("click", () => document.body.classList.toggle("nav-open"));
  $$("#sidebar a").forEach((a) => a.addEventListener("click", () => document.body.classList.remove("nav-open")));

  /* ---------- Filtro de seções ---------- */
  const search = $("#navSearch");
  search.addEventListener("input", () => {
    const q = window.ThreadPulseMatcher ? ThreadPulseMatcher.normalize(search.value) : search.value.toLowerCase();
    $$("#sidebar a").forEach((a) => {
      const id = a.getAttribute("href").slice(1);
      const sec = document.getElementById(id);
      const hay = ThreadPulseMatcher.normalize(a.textContent + " " + (sec ? sec.textContent : ""));
      a.style.display = !q || hay.includes(q) ? "" : "none";
    });
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "/" && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) {
      e.preventDefault(); search.focus();
    }
  });

  /* ---------- Seção ativa no menu ---------- */
  const links = new Map($$("#sidebar a").map((a) => [a.getAttribute("href").slice(1), a]));
  const observer = new IntersectionObserver((entries) => {
    entries.forEach((en) => {
      if (!en.isIntersecting) return;
      links.forEach((a) => a.classList.remove("active"));
      const a = links.get(en.target.id);
      if (a) a.classList.add("active");
    });
  }, { rootMargin: "-30% 0px -65% 0px" });
  $$("main section[id]").forEach((s) => observer.observe(s));

  /* ---------- Abas ---------- */
  $$("[data-tabs]").forEach((box) => {
    const tabs = $$(".tab-list button", box);
    const panels = $$(":scope > .tab-panel", box);
    tabs.forEach((tab, i) => tab.addEventListener("click", () => {
      tabs.forEach((t, j) => t.setAttribute("aria-selected", String(i === j)));
      panels.forEach((p, j) => (p.hidden = i !== j));
    }));
  });

  /* ---------- Copiar código ---------- */
  $$("pre").forEach((pre) => {
    if (pre.classList.contains("tree")) return;
    const btn = document.createElement("button");
    btn.className = "copy"; btn.type = "button"; btn.textContent = "Copiar";
    btn.addEventListener("click", async () => {
      const text = pre.querySelector("code").innerText;
      try {
        await navigator.clipboard.writeText(text);
        btn.textContent = "Copiado!"; btn.classList.add("done");
      } catch (e) { btn.textContent = "Selecione e copie"; }
      setTimeout(() => { btn.textContent = "Copiar"; btn.classList.remove("done"); }, 1600);
    });
    pre.appendChild(btn);
  });

  /* ---------- Playground ---------- */
  const M = window.ThreadPulseMatcher;
  const LIVE_CONFIG = "https://raw.githubusercontent.com/AdrianSantosBFX/threadpulse/main/config.yaml";
  const state = { config: null, engines: {}, examples: [] };
  const el = {
    inst: $("#pgInstance"), age: $("#pgAge"), title: $("#pgTitle"), text: $("#pgText"),
    out: $("#pgResult"), src: $("#rulesSrc"), ex: $("#pgExamples"),
  };

  async function loadConfig() {
    // 1) ../config.yaml quando servido localmente da raiz do repo; 2) main no GitHub; 3) cópia local.
    const tries = [
      { url: "../config.yaml", label: "config.yaml local" },
      { url: LIVE_CONFIG, label: "config.yaml do branch main", live: true },
    ];
    for (const t of tries) {
      try {
        if (!window.jsyaml) break;
        const res = await fetch(t.url, { cache: "no-store" });
        if (!res.ok) continue;
        const cfg = jsyaml.load(await res.text());
        if (cfg && Array.isArray(cfg.instances)) return { cfg, label: t.label, live: true };
      } catch (e) { /* tenta a próxima */ }
    }
    const res = await fetch("assets/config.snapshot.json");
    return { cfg: await res.json(), label: "cópia em docs/assets/config.snapshot.json", live: false };
  }

  function pills(hits, cls, sign) {
    if (!hits.length) return '<span style="color:var(--muted)">—</span>';
    return hits.map((h) => `<span class="pill ${cls}">${esc(h.term)} (${sign}${M.fmt(h.points)})${h.inTitle ? " ·título" : ""}</span>`).join("");
  }

  const TIER = { high: "🔥 alta", medium: "⚡ média", base: "• base" };

  function render() {
    const inst = state.config.instances.find((i) => i.id === el.inst.value);
    if (!inst) return;
    const rules = state.engines[inst.id];
    const r = M.evaluate(rules, inst.language, {
      title: el.title.value, body: el.text.value, ageMinutes: Number(el.age.value) || 0,
    });
    const max = Math.max(r.minScore * 2.2, r.score, 1);
    const pct = Math.max(0, Math.min(100, (r.score / max) * 100));
    const minPct = (r.minScore / max) * 100;

    const groups = r.groups.map((g) =>
      `<li><span class="k">${g.hits.length ? "✓" : "✗"} ${esc(g.name)} <small>(peso ${M.fmt(g.weight)})</small></span><span>${pills(g.hits, "plus", "+")}</span></li>`).join("");

    el.out.innerHTML = `
      <div class="verdict ${r.accepted ? "ok" : "no"}">
        <span>${r.accepted ? "✅ VIRARIA ALERTA" : "❌ DESCARTADO"}</span>
        <span class="score-big">${M.fmt(r.score)}</span>
      </div>
      <div class="meter" title="mínimo ${M.fmt(r.minScore)}"><i style="width:${pct}%"></i><b style="left:${minPct}%"></b></div>
      <ul class="breakdown">
        ${groups}
        <li><span class="k">intenção</span><span>${pills(r.intent, "plus", "+")}</span></li>
        <li><span class="k">sinais</span><span>${pills(r.signals, "plus", "+")}${r.signalSum > r.signalCap ? ` <small>(teto ${M.fmt(r.signalCap)})</small>` : ""}</span></li>
        <li><span class="k">penalidades</span><span>${pills(r.penalties, "minus", "−")}</span></li>
        <li><span class="k">negativos</span><span>${r.negatives.length ? r.negatives.map((n) => `<span class="pill neg">${esc(n)}</span>`).join("") : '<span style="color:var(--muted)">—</span>'}</span></li>
        <li><span class="k">idioma</span><span>${r.language ? esc(r.language) : "sem evidência"} <small style="color:var(--muted)">(instância: ${esc(inst.language)})</small></span></li>
        <li><span class="k">faixa</span><span>${r.accepted ? TIER[r.tier] : "—"} <small style="color:var(--muted)">· mínimo ${M.fmt(r.minScore)}</small></span></li>
      </ul>
      ${r.rejections.length ? `<div class="reasons"><b>Motivos do descarte</b><ul>${r.rejections.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>` : ""}
      <div class="norm">texto normalizado: ${esc(r.normalized.slice(0, 400))}${r.normalized.length > 400 ? "…" : ""}</div>`;
  }

  function fillEmbedExample() {
    // O exemplo do Discord usa o post pt-1 e o motor de verdade, para nunca ficar desatualizado.
    const ex = state.examples.find((e) => e.id === "pt-1");
    const inst = state.config.instances.find((i) => i.id === "pt-br");
    if (!ex || !inst) return;
    const r = M.evaluate(state.engines["pt-br"], inst.language, { title: "", body: ex.body, ageMinutes: ex.age_minutes });
    if (!r.accepted) return;
    const line = (label, hits, sign) => hits.length ? `• ${label}: ${hits.map((h) => `${esc(h.term)} (${sign}${M.fmt(h.points)})`).join(", ")}` : "";
    const lines = r.groups.filter((g) => g.hits.length).map((g) => `• ${esc(g.name)}: ${g.hits.map((h) => esc(h.term)).join(", ")}`);
    lines.push(line("intenção", r.intent, "+"), line("sinais", r.signals, "+"), line("penalidades", r.penalties, "−"));
    $("#embedWhy").innerHTML = lines.filter(Boolean).join("<br>");
    $("#embedScore").textContent = `${TIER[r.tier].split(" ")[0]} ${M.fmt(r.score)} (${TIER[r.tier].split(" ")[1]})`;
  }

  async function initPlayground() {
    try {
      const [{ cfg, label, live }, examples] = await Promise.all([
        loadConfig(),
        fetch("assets/examples.json").then((r) => r.json()).catch(() => []),
      ]);
      state.config = cfg;
      state.examples = examples;
      const defaults = (cfg.defaults && cfg.defaults.rules) || {};
      cfg.instances.forEach((inst) => {
        state.engines[inst.id] = M.buildRules(defaults, inst.rules || {});
        el.inst.insertAdjacentHTML("beforeend", `<option value="${esc(inst.id)}">${esc(inst.label || inst.id)} (${esc(inst.language)})</option>`);
      });
      el.src.innerHTML = `<span class="dot"></span>Regras: ${esc(label)}`;
      el.src.classList.toggle("live", live);

      examples.forEach((ex) => {
        const b = document.createElement("button");
        b.type = "button"; b.className = "chip";
        b.textContent = ex.id;
        b.title = ex.body;
        b.addEventListener("click", () => {
          el.text.value = ex.body; el.title.value = ex.title || "";
          el.age.value = ex.age_minutes ?? 10;
          if (ex.instances && ex.instances[0]) el.inst.value = ex.instances[0];
          render();
        });
        el.ex.appendChild(b);
      });

      [el.inst, el.age, el.title, el.text].forEach((x) => x.addEventListener("input", render));
      render();
      fillEmbedExample();
    } catch (e) {
      el.src.textContent = "Não foi possível carregar as regras: " + e.message;
      el.out.innerHTML = '<p>O playground precisa ser aberto por um servidor (GitHub Pages ou <code>python -m http.server</code>), não direto do arquivo.</p>';
    }
  }

  initPlayground();
})();
