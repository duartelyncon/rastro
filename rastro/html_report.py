"""Painel visual local: report.html por execução + output/index.html com todas as execuções.

Tudo é HTML estático com os dados embutidos (sem servidor, sem CDN, sem requisição externa):
basta abrir o arquivo no navegador.
"""
from __future__ import annotations

import html
import json
from collections import Counter
from pathlib import Path

from . import checks, report

INTERNOS_HIT = {"timing_complete", "gtag.config", None}


def _json_embutido(obj) -> str:
    # "</" quebraria a tag <script>
    return json.dumps(obj, ensure_ascii=False, default=str).replace("</", "<\\/")


def _screens(pasta: Path) -> dict[str, list[str]]:
    """screenshots/NN_<etapa>.png -> {etapa: [caminhos relativos]}"""
    out: dict[str, list[str]] = {}
    for f in sorted((pasta / "screenshots").glob("*.png")):
        nome = f.stem.split("_", 1)[1] if "_" in f.stem else f.stem
        out.setdefault(nome, []).append(f"screenshots/{f.name}")
    return out


def dados(rec, cfg: dict, meta: dict, eventos: list[dict], probs: list[dict]) -> dict:
    t0 = eventos[0]["ts"] if eventos else 0
    _, hits = checks.analisar(rec)   # hits com origem, página real, ação e situação de envio
    rotulo = {"loja": "Da loja", "automatico": "Automático da plataforma", "nao_identificada": "Origem não identificada"}
    shots = _screens(rec.out_dir)

    # etapas (na ordem) com URL final e screenshots
    steps, vistos = [], set()
    for s in rec.steps:
        if s["step"] in vistos:
            continue
        vistos.add(s["step"])
        fotos = [f for k, v in shots.items() if k == s["step"] or k.startswith(s["step"] + "_") for f in v]
        steps.append({"name": s["step"], "url": s.get("url_after") or s.get("url"), "shots": fotos})
    # screenshots que não batem com nenhuma etapa (ex.: "final", "erro") vão para a última
    usados = {f for s in steps for f in s["shots"]}
    sobra = [f for v in shots.values() for f in v if f not in usados]
    if steps and sobra:
        steps[-1]["shots"] += sobra

    itens, k = [], 0
    for p in eventos:
        if p["kind"] != "push":
            continue
        ev = p.get("event")
        interno = not ev or str(ev).startswith(("gtm.", "gtag:"))
        fake = {"params": (p.get("data") or {}) if not p.get("gtag") else
                (p["data"]["__gtag__"][2] if len(p["data"].get("__gtag__", [])) > 2
                 and isinstance(p["data"]["__gtag__"][2], dict) else {})}
        flags = [] if p.get("is_top", True) else ["Iframe"]
        if p.get("origin") == "initial":
            flags.append("Estado inicial")
        resumo = report._resumo_push(fake)
        depois = []
        for h in p.get("hits_after") or []:
            tipo, nome = h.split(":", 1)
            plat = checks.COLETA.get(tipo)
            if plat and nome not in ("None", "timing_complete", "gtag.config"):
                depois.append(f"{plat} {nome}")
        if depois:
            resumo += ("  → " if resumo else "→ ") + ", ".join(dict.fromkeys(depois))
        k += 1
        itens.append({"k": k, "t": (p["ts"] - t0) / 1000, "step": p["step"], "plat": "DL", "name": ev or "(Sem event)",
                      "pagina": None, "acao": None, "origem": None,
                      "id": p.get("dl_name"), "gtag": bool(p.get("gtag")), "internal": interno, "flags": flags,
                      "summary": resumo,
                      "detail": {"dataLayer": p.get("dl_name"), "origem": p.get("origin"), "url": p.get("url"),
                                 "frame": p.get("frame_url"), "payload": p.get("data"),
                                 "hits_depois": p.get("hits_after")}})
    for h in hits:
        req = rec.requests[h["req"]]
        flags = [rotulo[h["origem"]]]
        if h["envio"] != "enviado":
            flags.append(h["envio"][0].upper() + h["envio"][1:])
        if h.get("server_side"):
            flags.append("sGTM")
        if h["plat"] == "GA4" and h.get("dl") and h.get("page_url") and \
                h["dl"].split("?")[0] != h["page_url"].split("?")[0]:
            flags.append("dl ≠ página")
        st = h.get("status")
        if h["plat"] == "Ads" and h.get("gclaw"):
            flags.append("gclaw")
        k += 1
        itens.append({"k": k, "t": (h["ts"] - t0) / 1000, "step": h["step"], "plat": h["plat"], "name": h["name"],
                      "pagina": h["pagina"], "acao": h["acao"], "origem": h["origem"], "envio": h["envio"],
                      "id": h["tag"], "internal": h["name"] in INTERNOS_HIT, "flags": flags,
                      "summary": report._resumo_hit(dict(h, blocked=False, server_side=False, resultado=None)),
                      "detail": {"origem": rotulo[h["origem"]], "evidencia_da_origem": h["origem_evid"],
                                 "pagina_real": h["pagina"], "acao_real": h["acao"],
                                 "fonte_da_acao": h["acao_fonte"], "envio": h["envio"],
                                 "parametros": h["params"], "items": h["items"], "value": h.get("value"),
                                 "currency": h.get("currency"), "transaction_id": h.get("transaction_id"),
                                 "eid": h.get("eid"), "dl": h.get("dl"), "consent": h.get("consent"),
                                 "cid": h.get("cid"), "sid": h.get("sid"), "gclaw": h.get("gclaw"),
                                 "resultado": h.get("resultado"), "metodo": req["method"], "url": req["url"],
                                 "corpo": (req.get("body") or "")[:4000] or None}})
    for r in rec.requests:
        if r["type"] in ("gtm_js", "gtag_js", "meta_js", "meta_config", "other_js"):
            d = r.get("decoded") or {}
            nome = {"gtm_js": "gtm.js", "gtag_js": "gtag/js", "meta_js": "fbevents.js",
                    "meta_config": "pixel config", "other_js": r["host"]}[r["type"]]
            resumo = ""
            if r["type"] == "gtag_js":
                resumo = f"dataLayer={d.get('dl_name')} · " + ("Carregado pelo GTM" if d.get("loaded_by_gtm") else "Direto na página")
            k += 1
            itens.append({"k": k, "t": (r["ts"] - t0) / 1000, "step": r["step"], "plat": "Script", "name": nome,
                          "pagina": None, "acao": None, "origem": None,
                          "id": d.get("tag_id") or d.get("pixel_id") or "", "internal": True,
                          "flags": ["sGTM"] if r.get("server_side") else [], "summary": resumo,
                          "detail": {"url": r["url"], "decodificado": d}})
    itens.sort(key=lambda i: (i["t"], i["plat"] != "DL"))
    for i in itens:
        i["search"] = json.dumps([i["name"], i["id"], i["summary"], i["detail"]], ensure_ascii=False, default=str).lower()

    return {
        "meta": meta,
        "tags": report.tags_linhas(rec, cfg, hits),
        "achados": probs,
        "resumo": report.resumo(hits, probs),
        "steps": steps,
        "items": itens,
    }


def escrever_execucao(rec, cfg: dict, meta: dict, eventos: list[dict]) -> Path:
    probs = checks.run(rec, cfg, meta.get("consent", "none"), meta)
    d = dados(rec, cfg, meta, eventos, probs)
    pac = rec.out_dir / "pacote_ia.md"
    d["pacote"] = pac.read_text(encoding="utf-8") if pac.exists() else ""
    d["pacote_nome"] = f"pacote_ia_{cfg['name']}_{rec.out_dir.name}.md"
    d["testes"] = report.testes_linhas(rec, meta, checks.analisar(rec)[1])[1:]
    d["pasta"] = rec.out_dir.name
    est = Path(__file__).parent / "web" / "static"
    template = (Path(__file__).parent / "web" / "report_template.html").read_text(encoding="utf-8")
    pagina = (template.replace("/*__CSS__*/", (est / "rastro.css").read_text(encoding="utf-8"))
              .replace("/*__JS__*/", (est / "rastro.js").read_text(encoding="utf-8"))
              .replace("/*__DATA__*/null", _json_embutido(d))
              .replace("__TITULO__", html.escape(f"Rastro · {cfg.get('display_name') or cfg['name']}"))
              .replace("__INDEX__", "../../index.html"))
    arq = rec.out_dir / "report.html"
    arq.write_text(pagina, encoding="utf-8")

    confirmados = [a for a in d["achados"] if a["confianca"] == "confirmado"]
    c = Counter(a["sev"] for a in confirmados)
    resumo = {k: meta.get(k) for k in ("client", "client_display", "platform", "started", "finished", "mode", "consent", "block",
                                       "outcome", "reload_test", "gclid")}
    try:
        from datetime import datetime
        f = "%Y-%m-%d %H:%M:%S"
        resumo["duracao"] = (datetime.strptime(meta["finished"], f) - datetime.strptime(meta["started"], f)).seconds
    except (KeyError, TypeError, ValueError):
        resumo["duracao"] = None
    resumo.update(erros=c.get("ERRO", 0), alertas=c.get("ALERTA", 0), infos=c.get("INFO", 0),
                  a_confirmar=sum(1 for a in d["achados"] if a["confianca"] != "confirmado"),
                  pushes=len(rec.pushes), hits=len(checks.hits_logicos(rec.requests)),
                  purchase=any(i["name"] in ("purchase", "Purchase") and i.get("origem") == "loja" for i in d["items"]),
                  etapas=len(d["steps"]))
    (rec.out_dir / "summary.json").write_text(json.dumps(resumo, ensure_ascii=False, indent=2), encoding="utf-8")
    escrever_indice(rec.out_dir.parent.parent)
    return arq


INDICE = """<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Execuções — Rastro</title>
<style>
 :root{--bg:#f6f7f9;--card:#fff;--txt:#1d2330;--sub:#5d6676;--line:#e3e6ec;--hover:#f0f3f8;
  --erro:#c62828;--erro-bg:#fdecea;--alerta:#a15c00;--alerta-bg:#fff4e0;--info:#3f5f8a;--info-bg:#eaf1fb;--ok:#2e7d32}
 @media (prefers-color-scheme:dark){:root{--bg:#14171c;--card:#1c2027;--txt:#e6e9ef;--sub:#9aa3b2;--line:#2d333d;--hover:#252a33;
  --erro-bg:#3a1d1d;--alerta-bg:#3a2c14;--info-bg:#1d2a3d;--erro:#ff8a80;--alerta:#ffb74d;--info:#90b4e8;--ok:#81c784}}
 body{margin:0;font:14px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:var(--bg);color:var(--txt)}
 .w{max-width:1200px;margin:0 auto;padding:20px 24px} h1{font-size:20px;margin:0 0 4px} p.sub{color:var(--sub);margin:0 0 16px}
 input{padding:6px 10px;border:1px solid var(--line);border-radius:6px;background:var(--card);color:var(--txt);font:inherit;width:280px;margin-bottom:12px}
 table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:8px;overflow:hidden}
 th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line)} th{font-size:12px;color:var(--sub);text-transform:uppercase;letter-spacing:.04em}
 tbody tr:hover{background:var(--hover)} a{color:inherit;font-weight:600}
 .pill{display:inline-block;font-size:11px;font-weight:600;padding:1px 7px;border-radius:10px;margin-right:4px}
 .ERRO{color:var(--erro);background:var(--erro-bg)}.ALERTA{color:var(--alerta);background:var(--alerta-bg)}.INFO{color:var(--info);background:var(--info-bg)}
 .ok{color:var(--ok)} .falha{color:var(--erro)} .s{color:var(--sub);font-size:12px} .num{text-align:right;font-variant-numeric:tabular-nums}
</style></head><body><div class="w">
<h1>Rastro — execuções</h1>
<p class="sub">Arquivos locais em output/. Clique numa execução para abrir o painel.</p>
<input type="search" id="q" placeholder="Filtrar por cliente, modo, resultado…">
<table><thead><tr><th>Quando</th><th>Cliente</th><th>Modo</th><th>Resultado</th><th>Problemas</th>
<th class="num">Etapas</th><th class="num">Pushes</th><th class="num">Hits</th><th>Purchase</th><th></th></tr></thead>
<tbody id="b"></tbody></table></div>
<script>
const R = /*__RUNS__*/[];
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function draw(q) {
  document.getElementById('b').innerHTML = R.filter(r => !q || JSON.stringify(r).toLowerCase().includes(q)).map(r => {
    const ok = (r.outcome || '').startsWith('ok');
    return `<tr><td><a href="${esc(r.href)}">${esc(r.started)}</a></td><td>${esc(r.client)}</td>
    <td>${esc(r.mode)}<div class="s">consent=${esc(r.consent)} · bloqueio=${esc(r.block)}</div></td>
    <td class="${ok ? 'ok' : 'falha'}">${esc(r.outcome)}</td>
    <td><span class="pill ERRO">${r.erros}</span><span class="pill ALERTA">${r.alertas}</span><span class="pill INFO">${r.infos}</span></td>
    <td class="num">${r.etapas}</td><td class="num">${r.pushes}</td><td class="num">${r.hits}</td>
    <td>${r.purchase ? '✔' : '–'}</td><td><a href="${esc(r.md)}" class="s">report.md</a></td></tr>`; }).join('')
    || '<tr><td colspan="10" class="s">Nenhuma execução.</td></tr>';
}
document.getElementById('q').oninput = e => draw(e.target.value.toLowerCase());
draw('');
</script></body></html>"""


def escrever_indice(output: Path) -> Path:
    runs = []
    for s in output.glob("*/*/summary.json"):
        try:
            r = json.loads(s.read_text(encoding="utf-8"))
        except ValueError:
            continue
        rel = s.parent.relative_to(output).as_posix()
        r.update(href=f"{rel}/report.html", md=f"{rel}/report.md", pasta=rel)
        runs.append(r)
    runs.sort(key=lambda r: r["pasta"].split("/")[-1], reverse=True)
    arq = output / "index.html"
    arq.write_text(INDICE.replace("/*__RUNS__*/[]", _json_embutido(runs)), encoding="utf-8")
    return arq
