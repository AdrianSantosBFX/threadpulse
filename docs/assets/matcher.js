/* ThreadPulse — motor de triagem portado para o navegador.
 *
 * Espelha src/threadpulse/matching.py, textutils.normalize/guess_language e a
 * mesclagem de regras de config.py, para o playground da documentação mostrar
 * o mesmo resultado do comando `threadpulse explain`.
 * Se mudar a lógica no Python, atualize aqui também.
 */
(function (global) {
  "use strict";

  const W = "[\\p{L}\\p{N}_]";      // \w do Python (Unicode)
  const NW = "[^\\p{L}\\p{N}_]";    // \W do Python
  const SEP = "[\\s\\-_]+";
  const GAP = "...";

  const DEFAULT_RULES = {
    max_age_hours: 12, min_score: 5, title_weight: 1.5, min_intent_hits: 1,
    max_hits_per_group: 3, signal_cap: 3, max_gap_words: 3,
    skip_nsfw: true, skip_replies: true, language_guard: true,
    must_match: [], intent_keywords: {}, signal_keywords: {}, penalty_keywords: {},
    negative_keywords: [], blocked_authors: [], negative_flairs: [],
  };
  const ADDITIVE = ["negative_keywords", "blocked_authors", "negative_flairs"];

  const PUNCT = { "’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-" };

  function normalize(text) {
    if (!text) return "";
    let t = String(text).replace(/[’‘“”–—]/g, (c) => PUNCT[c]);
    t = t.normalize("NFKD").replace(/\p{M}/gu, "");
    t = t.toLowerCase().replace(/ß/g, "ss");
    return t.replace(/\s+/g, " ").trim();
  }

  const PT_STOP = new Set(`de que nao para com uma um os voce voces meu minha meus minhas como mais mas
    isso esse essa este esta tem sou estou alguem preciso quero porque pra pro ja
    muito tambem ate eu ele ela dos das na nas nos em por ou foi ser ter sao vou
    queria gostaria onde quando qual quais seu sua ao aos pelo pela entao aqui
    obrigado agora ainda sobre fazer tenho`.split(/\s+/));
  const EN_STOP = new Set(`the and is are you your my for with how what this that have has it to of in
    on does can anyone need want looking would should any about from just but not
    be was were will i'm i've don't im dont there their they them which who where
    when why we our been make know get any some really thanks`.split(/\s+/));

  function guessLanguage(norm) {
    const tokens = norm.match(/[a-z']+/g) || [];
    let pt = 0, en = 0;
    for (const t of tokens) { if (PT_STOP.has(t)) pt++; if (EN_STOP.has(t)) en++; }
    if (pt + en < 3) return null;
    if (pt > en * 1.5) return "pt";
    if (en > pt * 1.5) return "en";
    return null;
  }

  const escapeRe = (s) => s.replace(/[.*+?^${}()|[\]\\\/]/g, "\\$&");
  const tokenRe = (tok) => tok.split("*").map(escapeRe).join(W + "*");
  function phraseRe(phrase) {
    const toks = phrase.split(/[\s\-_]+/).filter(Boolean);
    if (!toks.length) throw new Error(`trecho vazio em '${phrase}'`);
    return toks.map(tokenRe).join(SEP);
  }
  const wordish = (ch) => /[\p{L}\p{N}]/u.test(ch) || ch === "*" || ch === "_";

  function compileTerm(raw, maxGap) {
    raw = String(raw).trim();
    if (!raw) throw new Error("termo vazio");
    if (raw.slice(0, 3).toLowerCase() === "re:") {
      return new RegExp(raw.slice(3).trim(), "u");
    }
    const norm = normalize(raw);
    const segs = norm.split(GAP).map((s) => s.trim());
    if (segs.some((s) => !s)) throw new Error(`uso inválido de '...' em '${raw}'`);
    const gap = `(?:${NW}+${W}+){0,${maxGap}}${NW}+`;
    const body = segs.map(phraseRe).join(gap);
    const left = wordish(norm[0]) ? `(?<!${W})` : "";
    const right = wordish(norm[norm.length - 1]) ? `(?!${W})` : "";
    return new RegExp(left + body + right, "u");
  }

  function parseTerms(value, maxGap) {
    if (!value) return [];
    let items = [];
    if (Array.isArray(value)) {
      for (const it of value) {
        if (typeof it === "string") items.push([it, 1]);
        else if (it && typeof it === "object" && "term" in it) items.push([String(it.term), it.weight ?? 1]);
      }
    } else if (typeof value === "object") {
      items = Object.entries(value).map(([k, w]) => [k, w]);
    }
    const seen = new Set();
    const out = [];
    for (const [raw, weight] of items) {
      const key = normalize(raw);
      if (seen.has(key)) continue;
      seen.add(key);
      out.push({ raw: String(raw).trim(), pattern: compileTerm(raw, maxGap), weight: Number(weight ?? 1) });
    }
    return out;
  }

  const asList = (v) => (v == null ? [] : Array.isArray(v) ? v : [v]);

  /** Mescla defaults.rules + instances[].rules como o config.py faz. */
  function buildRules(defaults, own) {
    defaults = defaults || {}; own = own || {};
    const m = { ...DEFAULT_RULES };
    for (const [k, v] of Object.entries(defaults)) if (!ADDITIVE.includes(k)) m[k] = v;
    for (const [k, v] of Object.entries(own)) if (!ADDITIVE.includes(k)) m[k] = v;
    for (const k of ADDITIVE) m[k] = asList(defaults[k]).concat(asList(own[k]));
    const gap = m.max_gap_words;
    return {
      max_age_hours: m.max_age_hours, min_score: m.min_score, title_weight: m.title_weight,
      min_intent_hits: m.min_intent_hits, max_hits_per_group: m.max_hits_per_group,
      signal_cap: m.signal_cap, max_gap_words: gap, skip_nsfw: m.skip_nsfw,
      skip_replies: m.skip_replies, language_guard: m.language_guard,
      must_match: asList(m.must_match).map((g, i) => ({
        name: g.name || `grupo${i + 1}`, weight: Number(g.weight ?? 1), terms: parseTerms(g.terms, gap),
      })),
      intent: parseTerms(m.intent_keywords, gap),
      signals: parseTerms(m.signal_keywords, gap),
      penalties: parseTerms(m.penalty_keywords, gap),
      negatives: parseTerms(m.negative_keywords, gap),
      blocked_authors: new Set(asList(m.blocked_authors).map((a) => String(a).toLowerCase())),
      negative_flairs: new Set(asList(m.negative_flairs).map(normalize)),
    };
  }

  function hits(rules, terms, title, full, groupWeight) {
    const found = [];
    for (const t of terms) {
      const mt = t.pattern.exec(full);
      if (!mt) continue;
      const w = groupWeight == null ? t.weight : groupWeight;
      const inTitle = !!title && t.pattern.test(title);
      found.push({ w, start: mt.index, end: mt.index + mt[0].length, term: t, inTitle });
    }
    found.sort((a, b) => b.w - a.w || (b.end - b.start) - (a.end - a.start));
    const taken = [];
    const out = [];
    for (const f of found) {
      if (taken.some(([s, e]) => f.start >= s && f.end <= e)) continue;
      taken.push([f.start, f.end]);
      const pts = f.w * (f.inTitle ? rules.title_weight : 1);
      out.push({ term: f.term.raw, weight: f.w, inTitle: f.inTitle, points: Math.round(pts * 100) / 100 });
    }
    return out;
  }

  const fmt = (n) => String(Math.round(n * 100) / 100).replace(".", ",");

  /** Avalia um post. post = {title, body, ageMinutes, author, nsfw, isReply, flair}. */
  function evaluate(rules, language, post) {
    const r = rules;
    const lang = r.language_guard ? language : null;
    const title = normalize(post.title);
    const body = normalize(post.body);
    const full = title ? `${title} \n ${body}` : body;
    const rej = [];

    const ageH = (post.ageMinutes ?? 10) / 60;
    if (ageH > r.max_age_hours) rej.push(`antigo (${ageH.toFixed(1)} h > ${r.max_age_hours} h)`);
    if (post.author && r.blocked_authors.has(post.author.toLowerCase())) rej.push(`autor bloqueado (${post.author})`);
    if (r.skip_nsfw && post.nsfw) rej.push("conteúdo NSFW");
    if (r.skip_replies && post.isReply) rej.push("é uma resposta (reply), não um post novo");
    if (post.flair && r.negative_flairs.has(normalize(post.flair))) rej.push(`flair negativa (${post.flair})`);

    const negatives = r.negatives.filter((t) => t.pattern.test(full)).map((t) => t.raw);
    if (negatives.length) rej.push(`lista negativa: ${negatives.slice(0, 3).join(", ")}`);

    let detected = null;
    if (lang) {
      detected = guessLanguage(full);
      if (detected && detected !== lang) rej.push(`idioma parece '${detected}', instância é '${lang}'`);
    }

    let score = 0;
    const groups = [];
    for (const g of r.must_match) {
      const h = hits(r, g.terms, title, full, g.weight).slice(0, r.max_hits_per_group);
      groups.push({ name: g.name, weight: g.weight, hits: h });
      if (!h.length) rej.push(`nenhum termo do grupo '${g.name}'`);
      score += h.reduce((s, x) => s + x.points, 0);
    }
    const intent = hits(r, r.intent, title, full);
    if (intent.length < r.min_intent_hits) rej.push(`intenção insuficiente (${intent.length}/${r.min_intent_hits})`);
    score += intent.reduce((s, x) => s + x.points, 0);
    const signals = hits(r, r.signals, title, full);
    const signalSum = signals.reduce((s, x) => s + x.points, 0);
    score += Math.min(signalSum, r.signal_cap);
    const penalties = hits(r, r.penalties, title, full);
    score -= penalties.reduce((s, x) => s + x.points, 0);
    score = Math.round(score * 100) / 100;
    if (score < r.min_score) rej.push(`pontuação ${fmt(score)} < mínimo ${fmt(r.min_score)}`);

    const tier = score >= r.min_score * 2 ? "high" : score >= r.min_score * 1.4 ? "medium" : "base";
    return {
      accepted: rej.length === 0, score, minScore: r.min_score, tier, rejections: rej,
      groups, intent, signals, signalSum, signalCap: r.signal_cap, penalties, negatives,
      language: detected, normalized: full,
    };
  }

  global.ThreadPulseMatcher = { normalize, guessLanguage, compileTerm, buildRules, evaluate, fmt };
  if (typeof module !== "undefined") module.exports = global.ThreadPulseMatcher;
})(typeof window !== "undefined" ? window : globalThis);
