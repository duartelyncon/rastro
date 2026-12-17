/* Utilitários compartilhados do painel e do report.html (sem dependências externas). */

// ---------- tema (escuro padrão; respeita o sistema até o usuário escolher)
// alguns navegadores bloqueiam localStorage em arquivo local; aí o tema só não fica salvo
const temaSalvo = { ler() { try { return localStorage.getItem('rastro-tema'); } catch (e) { return null; } },
                    gravar(v) { try { localStorage.setItem('rastro-tema', v); } catch (e) { /* sem persistência */ } } };
(function () {
  const salvo = temaSalvo.ler();
  const sis = window.matchMedia && matchMedia('(prefers-color-scheme: light)').matches ? 'claro' : 'escuro';
  document.documentElement.dataset.tema = salvo || sis;
})();
function alternarTema() {
  const novo = document.documentElement.dataset.tema === 'escuro' ? 'claro' : 'escuro';
  document.documentElement.dataset.tema = novo;
  temaSalvo.gravar(novo);
  document.querySelectorAll('[data-rotulo-tema]').forEach(e => e.textContent = novo === 'escuro' ? 'Escuro' : 'Claro');
}

// ---------- ícones (traço 24x24, estilo Lucide, desenhados aqui)
const ICONES = {
  logo: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4"/><path d="M12 3v3M12 18v3M3 12h3M18 12h3"/>',
  grid: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  activity: '<polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/>',
  history: '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l3 2"/>',
  file: '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6"/><path d="M9 13h6M9 17h4"/>',
  compare: '<circle cx="18" cy="18" r="3"/><circle cx="6" cy="6" r="3"/><path d="M13 6h3a2 2 0 0 1 2 2v7"/><path d="M11 18H8a2 2 0 0 1-2-2V9"/>',
  store: '<path d="M3 9l1.5-5h15L21 9"/><path d="M3 9h18v2a3 3 0 0 1-6 0 3 3 0 0 1-6 0 3 3 0 0 1-6 0z"/><path d="M5 13v8h14v-8"/>',
  ok: '<circle cx="12" cy="12" r="9"/><polyline points="8.5 12.5 11 15 15.5 9.5"/>',
  erro: '<circle cx="12" cy="12" r="9"/><path d="M15 9l-6 6M9 9l6 6"/>',
  alerta: '<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 16v-4M12 8h.01"/>',
  circulo: '<circle cx="12" cy="12" r="9"/>',
  play: '<polygon points="7 4 20 12 7 20 7 4"/>',
  parar: '<rect x="6" y="6" width="12" height="12" rx="1"/>',
  copiar: '<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
  baixar: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><path d="M12 15V3"/>',
  mais: '<circle cx="12" cy="12" r="9"/><path d="M12 8v8M8 12h8"/>',
  busca: '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/>',
  recarregar: '<polyline points="23 4 23 10 17 10"/><path d="M20.5 15a9 9 0 1 1-2.1-9.4L23 10"/>',
  lua: '<path d="M21 12.8A9 9 0 1 1 11.2 3 7 7 0 0 0 21 12.8z"/>',
  sol: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
  relogio: '<circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15.5 14"/>',
  estrela: '<path d="M12 3l1.9 5.6L19.5 10l-5.6 1.9L12 17.5l-1.9-5.6L4.5 10l5.6-1.4z"/><path d="M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z"/>',
  escudo: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><polyline points="9 12 11 14 15 10"/>',
  seta: '<path d="M5 12h14M13 6l6 6-6 6"/>',
  voltar: '<path d="M19 12H5M11 18l-6-6 6-6"/>',
  externo: '<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><path d="M10 14L21 3"/>',
  inverter: '<path d="M7 4L3 8l4 4"/><path d="M3 8h13"/><path d="M17 20l4-4-4-4"/><path d="M21 16H8"/>',
  imagem: '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="M21 15l-5-5L5 21"/>',
  camadas: '<polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/>',
  x: '<path d="M18 6L6 18M6 6l12 12"/>',
};
function icone(nome, cls = '') {
  return `<svg class="i ${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICONES[nome] || ''}</svg>`;
}
function hidratarIcones(raiz = document) {
  raiz.querySelectorAll('[data-i]').forEach(e => { e.outerHTML = icone(e.dataset.i, e.className || ''); });
}

// ---------- texto
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const md = s => esc(s).replace(/`([^`]+)`/g, '<code class="mono">$1</code>').replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>');
function jsonColorido(obj) {
  const txt = esc(JSON.stringify(obj, null, 2) ?? 'null');
  return txt.replace(/(&quot;(?:[^&]|&(?!quot;))*?&quot;)(\s*:)?|\b(true|false|null)\b|(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)/g,
    (m, str, dois, lit, num) => str ? (dois ? `<span class="k">${str}</span>${dois}` : `<span class="s">${str}</span>`)
      : lit ? `<span class="l">${lit}</span>` : `<span class="n">${num}</span>`);
}

// ---------- área de transferência + toast
async function copiarTexto(t) {
  try { await navigator.clipboard.writeText(t); }
  catch (e) { const ta = document.createElement('textarea'); ta.value = t; document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove(); }
}
function toast(msg) {
  document.querySelectorAll('.toast').forEach(t => t.remove());
  const t = document.createElement('div');
  t.className = 'toast'; t.innerHTML = icone('ok') + esc(msg);
  document.body.appendChild(t); setTimeout(() => t.remove(), 2600);
}
function baixar(nome, texto, tipo = 'text/markdown') {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([texto], { type: tipo }));
  a.download = nome; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

// ---------- formatos
function quando(iso) {   // "2026-11-27 17:15:51" -> "27/11 17:15"
  const m = String(iso || '').match(/(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/);
  return m ? `${m[3]}/${m[2]} ${m[4]}:${m[5]}` : (iso || '–');
}
function haQuanto(iso) {
  const d = new Date(String(iso).replace(' ', 'T'));
  if (isNaN(d)) return '';
  const s = (Date.now() - d) / 1000;
  if (s < 90) return 'agora';
  if (s < 3600) return `há ${Math.round(s / 60)} min`;
  if (s < 86400) return `há ${Math.round(s / 3600)} h`;
  return `há ${Math.round(s / 86400)} d`;
}
function duracao(seg) {
  if (seg == null || isNaN(seg)) return '–';
  seg = Math.round(seg);
  return seg >= 60 ? `${Math.floor(seg / 60)}m ${String(seg % 60).padStart(2, '0')}s` : `${seg}s`;
}
// e/a/i = achados confirmados; c = prováveis + inconclusivos (ainda a confirmar)
function sevBadges(e, a, i, c) {
  const b = [];
  if (e) b.push(`<span class="badge erro">${e} ${e === 1 ? 'erro' : 'erros'}</span>`);
  if (a) b.push(`<span class="badge alerta">${a} ${a === 1 ? 'alerta' : 'alertas'}</span>`);
  if (i) b.push(`<span class="badge info">${i} info</span>`);
  if (c) b.push(`<span class="badge contorno" title="Achados prováveis ou inconclusivos: só trazem o passo para confirmar">${c} a confirmar</span>`);
  return b.join(' ') || '<span class="badge ok">Íntegro</span>';
}
const SEV_ICONE = { ERRO: 'erro', ALERTA: 'alerta', INFO: 'info' };
const SEV_CLASSE = { ERRO: 'erro', ALERTA: 'alerta', INFO: 'info' };
const SEV_ROTULO = { ERRO: 'Erro', ALERTA: 'Alerta', INFO: 'Info' };
function badgeSev(sev) {
  return `<span class="badge ${SEV_CLASSE[sev]}">${icone(SEV_ICONE[sev], 'sm')}${SEV_ROTULO[sev]}</span>`;
}
function plat(p) { return `<span class="plat" data-p="${esc(p)}">${esc(p === 'DL' ? 'dataLayer' : p)}</span>`; }
const MODO_ROTULO = { flow: 'Fluxo completo', manual: 'Manual', url: 'Uma página' };
const CONSENT_ROTULO = { none: 'não mexer', accept: 'aceito', reject: 'rejeitado', both: 'aceito e rejeitado' };
const PLATAFORMA_ROTULO = { loja_integrada: 'Loja Integrada', tray: 'Tray', nuvemshop: 'Nuvemshop', vtex: 'VTEX' };
const nomePlataforma = p => PLATAFORMA_ROTULO[p] || (p ? p.charAt(0).toUpperCase() + p.slice(1).replace(/_/g, ' ') : '');
const BLOQUEIO_ROTULO = { none: 'nenhum', all: 'todos os hits', purchase: 'só a compra' };
// primeira letra maiúscula (mensagens que vêm do Python em minúsculo, ex.: "interrompido: …")
const cap = s => { s = String(s ?? ''); return s ? s.charAt(0).toUpperCase() + s.slice(1) : s; };
const resultadoTexto = o => (!o || o === 'ok') ? 'OK' : cap(String(o).split(String.fromCharCode(10))[0]);
