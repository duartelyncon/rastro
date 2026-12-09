// Hook do dataLayer — injetado via add_init_script ANTES de qualquer script da página,
// em todos os frames. Captura o estado inicial do array e todos os push() posteriores,
// mesmo quando o GTM substitui dataLayer.push pela função dele.
(() => {
  if (window.__dlAudit) return;
  const NOMES_EXTRAS = /*__DL_NAMES__*/[];
  const fila = [];
  const hooked = new Map();   // nome -> array já instrumentado
  const audit = (window.__dlAudit = { fila, hooked, seq: 0 });

  // ---------- serialização segura (Arguments, funções, DOM, ciclos) ----------
  function serial(v, depth, vistos) {
    if (v === null || v === undefined) return v === undefined ? '[undefined]' : null;
    const t = typeof v;
    if (t === 'string' || t === 'number' || t === 'boolean') return v;
    if (t === 'bigint') return String(v);
    if (t === 'function') return '[function]';
    if (t === 'symbol') return String(v);
    if (depth > 10) return '[profundo]';
    try {
      if (typeof Element !== 'undefined' && v instanceof Element) {
        let s = v.tagName.toLowerCase();
        if (v.id) s += '#' + v.id;
        if (typeof v.className === 'string' && v.className.trim())
          s += '.' + v.className.trim().split(/\s+/).slice(0, 3).join('.');
        return '[elemento ' + s + ']';
      }
      if (typeof Node !== 'undefined' && v instanceof Node) return '[node]';
      if (typeof Window !== 'undefined' && v instanceof Window) return '[window]';
    } catch (e) {}
    if (vistos.includes(v)) return '[circular]';
    vistos = vistos.concat([v]);
    // gtag('event', ...) empurra um objeto Arguments, não um array
    if (Object.prototype.toString.call(v) === '[object Arguments]') {
      return { __gtag__: Array.prototype.map.call(v, (x) => serial(x, depth + 1, vistos)) };
    }
    if (Array.isArray(v)) return v.map((x) => serial(x, depth + 1, vistos));
    if (v instanceof Date) return v.toISOString();
    const out = {};
    for (const k of Object.keys(v)) {
      try { out[k] = serial(v[k], depth + 1, vistos); } catch (e) { out[k] = '[erro]'; }
    }
    return out;
  }

  // ---------- envio para o Python (binding exposto pelo Playwright) ----------
  function flush() {
    if (typeof window.__dlAuditReport !== 'function') {
      setTimeout(flush, 50);
      return;
    }
    while (fila.length) {
      const item = fila.shift();
      try { window.__dlAuditReport(item); } catch (e) {}
    }
  }

  function registrar(nome, tipo, payload, indice) {
    let data;
    try { data = serial(payload, 0, []); } catch (e) { data = '[erro de serialização]'; }
    fila.push({
      kind: 'push',
      dl_name: nome,
      origin: tipo,             // 'initial' (já estava no array) | 'push'
      index: indice,
      seq: ++audit.seq,
      ts: Date.now(),
      url: location.href,
      is_top: window.top === window,
      data,
    });
    flush();
  }

  // ---------- instrumentação ----------
  // Não mexemos em dataLayer.push (o GTM substitui essa função e verifica a identidade
  // dela — sobrescrever causa loop). Em vez disso interceptamos Array.prototype.push:
  // tanto o push nativo quanto a função do GTM acabam chamando o push nativo do array.
  const nomePorArray = new WeakMap();   // array -> nome do dataLayer
  const pushNativo = Array.prototype.push;
  Array.prototype.push = function () {
    const nome = nomePorArray.get(this);
    if (nome !== undefined) {
      for (let i = 0; i < arguments.length; i++) registrar(nome, 'push', arguments[i], this.length + i);
    }
    return pushNativo.apply(this, arguments);
  };
  // toString "nativo" para não denunciar o hook a scripts que checam isso
  try { Array.prototype.push.toString = () => 'function push() { [native code] }'; } catch (e) {}

  function instrumentar(nome, arr) {
    if (!Array.isArray(arr) || nomePorArray.has(arr)) return arr;
    for (let i = 0; i < arr.length; i++) registrar(nome, 'initial', arr[i], i);  // estado inicial
    nomePorArray.set(arr, nome);
    hooked.set(nome, arr);
    return arr;
  }

  // ---------- intercepta window[nome] (criação/reatribuição) ----------
  function vigiar(nome) {
    if (hooked.has(nome) || audit['watch_' + nome]) return;
    audit['watch_' + nome] = true;
    const desc = Object.getOwnPropertyDescriptor(window, nome);
    if (desc && !desc.configurable) {
      instrumentar(nome, window[nome]);
      return;
    }
    let atual = window[nome];
    if (atual !== undefined) instrumentar(nome, atual);
    try {
      Object.defineProperty(window, nome, {
        configurable: true,
        enumerable: true,
        get() { return atual; },
        set(v) { atual = instrumentar(nome, v); },
      });
    } catch (e) {}
  }

  ['dataLayer'].concat(NOMES_EXTRAS).forEach(vigiar);

  // ---------- dataLayer com nome customizado ----------
  // 1) gtm.js?id=...&l=NOME  2) varredura de globals que parecem dataLayer
  function nomeDeScript(src) {
    try {
      const u = new URL(src, location.href);
      if (/\/(gtm\.js|gtag\/js)$/.test(u.pathname)) return u.searchParams.get('l');
    } catch (e) {}
    return null;
  }
  try {
    new MutationObserver((muts) => {
      for (const m of muts) for (const n of m.addedNodes) {
        if (n.tagName === 'SCRIPT' && n.src) {
          const l = nomeDeScript(n.src);
          if (l) vigiar(l);
        }
      }
    }).observe(document, { childList: true, subtree: true });
  } catch (e) {}

  function pareceDataLayer(arr) {
    return arr.some((x) => x && typeof x === 'object' &&
      ('gtm.start' in x || Object.prototype.toString.call(x) === '[object Arguments]'));
  }
  let varreduras = 0;
  function varrer() {
    try {
      for (const k of Object.keys(window)) {
        if (hooked.has(k) || k.startsWith('__')) continue;
        let v;
        try { v = window[k]; } catch (e) { continue; }
        if (Array.isArray(v) && v.length && pareceDataLayer(v)) vigiar(k);
      }
    } catch (e) {}
    varreduras++;
    setTimeout(varrer, varreduras < 40 ? 500 : 3000);
  }
  setTimeout(varrer, 300);
})();
