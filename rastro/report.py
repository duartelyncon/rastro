"""report.md: resumo compacto, pensado para colar numa conversa de análise."""
from __future__ import annotations

from collections import Counter, OrderedDict
from urllib.parse import urlsplit

from . import checks

ORDEM_SEV = {"ERRO": 0, "ALERTA": 1, "INFO": 2}
RUIDO_PUSH = ("gtm.", "gtag:")


def _caminho(url: str | None) -> str:
    if not url:
        return ""
    p = urlsplit(url)
    return (p.path or "/") + (("?" + p.query[:40]) if p.query else "")


def _fmt_val(v) -> str:
    if v is None or v == "":
        return "–"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _resumo_push(p: dict) -> str:
    """Resumo de 1 linha dos parâmetros de um push."""
    ec, obs = checks._ecom(p.get("params") or {})
    partes = []
    if ec:
        for k in ("transaction_id", "value", "currency"):
            if k in ec:
                partes.append(f"{k}={_fmt_val(ec[k])}")
        if "items" in ec:
            partes.append(f"items={len(ec['items']) if isinstance(ec['items'], list) else '?'}")
        if obs == "legado":
            partes.append("EE-legado:" + ",".join(k for k in ec if k not in ("currencyCode",)))
        elif obs and obs.startswith("fora_de_ecommerce"):
            partes.append(f"(em `{obs.split(':')[1]}`)")
    else:
        chaves = [k for k in (p.get("params") or {}) if k not in ("event", "eventID", "gtm.uniqueEventId")]
        if chaves:
            partes.append("{" + ", ".join(chaves[:6]) + ("…" if len(chaves) > 6 else "") + "}")
    return " ".join(partes)


def apelidos(hits: list[dict]) -> dict:
    """cid/sid longos viram apelidos curtos (cid1, sid1...) na ordem em que aparecem."""
    ap: dict = {}
    for h in hits:
        for k in ("cid", "sid"):
            v = h.get(k)
            if v and (k, v) not in ap:
                ap[(k, v)] = f"{k}{sum(1 for x in ap if x[0] == k) + 1}"
    return ap


def _resumo_hit(h: dict, ap: dict | None = None) -> str:
    partes = []
    if h.get("transaction_id"):
        partes.append(f"tid={h['transaction_id']}")
    if h["plat"] in ("GA4", "Meta", "Ads") and (h.get("value") is not None or h["name"] in checks.PEDE_VALOR
                                                 or h["name"] in checks.META_PEDE_VALOR):
        partes.append(f"value={_fmt_val(h.get('value'))} {_fmt_val(h.get('currency'))}")
    if h["plat"] == "GA4" and (h["items"] or h["name"] in checks.ECOM):
        partes.append(f"items={len(h['items'])}")
    if h["plat"] == "Meta" and h.get("eid"):
        partes.append(f"eid={str(h['eid'])[:12]}")
    if ap and h["plat"] == "GA4" and h.get("cid"):
        partes.append(f"{ap.get(('cid', h['cid']), '?')}/{ap.get(('sid', h.get('sid')), '–')}")
    if h["plat"] == "Ads" and h.get("gclaw"):
        partes.append("gclaw✔")
    res = h.get("resultado") or ""
    if h.get("blocked"):
        partes.append("[bloqueado]")
    elif res and not (res.startswith("HTTP ") and int(res[5:]) < 400):
        partes.append(f"[{res}]")
    if h.get("server_side"):
        partes.append("[sGTM]")
    if h["plat"] == "GA4" and h.get("dl") and h.get("page_url") and \
            h["dl"].split("?")[0] != h["page_url"].split("?")[0]:
        partes.append(f"[dl={_caminho(h['dl'])[:40]}]")
    return " ".join(partes)


def tags_linhas(rec, cfg: dict, hits: list[dict]) -> list[str]:
    """Linhas "- ..." com containers, gtags, IDs que receberam hits, sGTM, dataLayers e consent."""
    L: list[str] = []
    scripts = [r for r in rec.requests if r["type"] in ("gtm_js", "gtag_js")]
    vistos = OrderedDict()
    for r in scripts:
        d = r["decoded"]
        chave = (r["type"], d["tag_id"], d["dl_name"], d["loaded_by_gtm"], r["host"])
        vistos[chave] = vistos.get(chave, 0) + 1
    for (tipo, tid, dl, by_gtm, host), n in vistos.items():
        if tipo == "gtm_js":
            ok = " ✔ esperado" if tid in (cfg.get("expected", {}).get("gtm") or []) else ""
            L.append(f"- GTM `{tid}` (dataLayer `{dl}`){ok}" + (f" — servido por {host} [sGTM]" if "googletagmanager" not in host else ""))
        else:
            origem = "carregado PELO GTM (cx=c)" if by_gtm else "instalado DIRETO na página (fora do GTM, ex.: integração nativa)"
            L.append(f"- Tag do Google (gtag) `{tid}` → dataLayer `{dl}` — {origem}")
    por_plat: dict[str, Counter] = {}
    for h in hits:
        por_plat.setdefault(h["plat"], Counter())[h["tag"]] += 1
    for plat, c in por_plat.items():
        L.append(f"- Hits {plat}: " + ", ".join(f"`{t}` ({n})" for t, n in c.items()))
    ss = sorted({r["host"] for r in rec.requests if r.get("server_side")})
    L.append(f"- Server-side (sGTM): {', '.join(ss) if ss else 'Nenhum endpoint detectado'}")
    dls = Counter(p["dl_name"] for p in rec.pushes)
    L.append("- Arrays de dataLayer: " + ", ".join(f"`{k}` ({v} pushes)" for k, v in dls.items()))
    gcs = Counter((e.get("gcd") or "-") for e in hits if e["plat"] == "GA4")
    if gcs:
        L.append("- Consent Mode (gcd nos hits GA4): " + ", ".join(f"{k} ({v})" for k, v in gcs.items()))
    # GA4 client_id / session_id (apelidos usados na linha do tempo)
    ap = apelidos(hits)
    for (k, v), nome in ap.items():
        if k == "cid":
            sids = sorted({h.get("sid") for h in hits if h.get("cid") == v and h.get("sid")})
            n = sum(1 for h in hits if h.get("cid") == v)
            L.append(f"- GA4 {nome} = `{v}` ({n} hits) · sessões: " +
                     ", ".join(f"{ap[('sid', s)]} = `{s}`" for s in sids))
    # resultado das requisições de coleta (todas, inclusive espelhos)
    from .decoders import TIPOS_COLETA
    res = Counter(r.get("resultado") for r in rec.requests if r.get("resultado") and r["type"] in TIPOS_COLETA)
    if res:
        L.append("- Resultado das requisições de coleta: " + ", ".join(f"{k} ({v})" for k, v in sorted(res.items())))
    return L


def testes_linhas(rec, meta: dict, hits: list[dict]) -> list[str]:
    """Seção "Testes especiais" (--reload-test, --gclid). Vazia se nenhum teste foi pedido."""
    L: list[str] = []
    evs = checks.eventos_dl(rec.pushes)
    if meta.get("reload_test"):
        res = checks.teste_reload(rec, evs, hits)
        L.append("- **Reload** (recarregar a página não deveria disparar de novo):")
        if not res:
            L.append("  - Não executado (o fluxo parou antes das etapas de reload)")
        for t in res:
            disparou = t["pushes"] + t["hits"]
            L.append(f"  - {t['step']}: `{t['alvo']}` " + ("✖ DISPAROU DE NOVO — " + ", ".join(disparou)
                                                           if disparou else "✔ não disparou de novo"))
        if res and not any(t["step"] == "reload_pedido" for t in res):
            L.append("  - reload_pedido: não executado (o fluxo não chegou à página do pedido)")
    tg = checks.teste_gclid(hits, meta.get("gclid"))
    if tg:
        conv = tg["conversoes"]
        conv_ok = sum(1 for h in conv if h.get("gclaw"))
        L.append(f"- **gclid** (entrada com `?gclid={tg['gclid']}`): {tg['com_gclaw']} de {tg['total']} hits do Google Ads "
                 f"com gclaw ({tg['valor_ok']} com o mesmo valor)")
        L.append(f"  - Conversões: " + (f"{conv_ok} de {len(conv)} com gclaw " + ("✔" if conv_ok == len(conv) else "✖")
                                         if conv else "Nenhuma conversão Ads na execução"))
        sem = list(dict.fromkeys(f"{h['name']} ({h['step']})" for h in tg["sem_gclaw"]))
        if sem:
            L.append("  - Sem gclaw: " + ", ".join(sem[:15]) + (" …" if len(sem) > 15 else ""))
    if L:
        L.insert(0, "## Testes especiais")
        L.append("")
    return L


def agrupar(probs: list[dict]) -> "OrderedDict":
    """Agrupa problemas iguais: (sev, msg) -> lista de etapas."""
    agrup: OrderedDict = OrderedDict()
    for p in sorted(probs, key=lambda x: ORDEM_SEV[x["sev"]]):
        agrup.setdefault((p["sev"], p["msg"]), []).append(p["step"])
    return agrup


def build(rec, cfg: dict, meta: dict, eventos: list[dict]) -> str:
    probs = checks.run(rec, cfg, meta.get("consent", "none"), meta)
    evs = checks.eventos_dl(rec.pushes)
    hits = checks.hits_logicos(rec.requests)
    ap = apelidos(hits)
    L: list[str] = []

    # ----------------------------------------------------------- cabeçalho
    L.append(f"# Auditoria de tracking — {cfg.get('display_name') or cfg['name']}")
    L.append(f"{meta['started']} | plataforma {meta.get('platform')} | modo {meta['mode']} | "
             f"consent={meta['consent']} | bloqueio de hits={meta['block']} | resultado: {meta['outcome']}")
    if rec.consent_note:
        L.append(f"Obs.: {rec.consent_note}")
    L.append("")

    # ----------------------------------------------------------- tags
    L.append("## Tags detectadas")
    L += tags_linhas(rec, cfg, hits)
    L.append("")

    # ----------------------------------------------------------- problemas (agrupados)
    agrup = agrupar(probs)
    cont = Counter(s for s, _ in agrup)
    L.append(f"## Problemas — {cont.get('ERRO', 0)} erro(s), {cont.get('ALERTA', 0)} alerta(s), {cont.get('INFO', 0)} info")
    if not agrup:
        L.append("Nenhum problema detectado.")
    for (sev, msg), steps in agrup.items():
        etapas = ", ".join(OrderedDict.fromkeys(steps))
        vezes = f" (×{len(steps)})" if len(steps) > 1 else ""
        L.append(f"- **{sev}** [{etapas}] {msg}{vezes}")
    L.append("")

    # ----------------------------------------------------------- tabela de etapas
    L += testes_linhas(rec, meta, hits)
    L.append("## Etapas")
    L.append("| # | etapa | URL | pushes (dataLayer) | GA4 | Meta | Ads | TikTok |")
    L.append("|---|---|---|---|---|---|---|---|")
    nomes_etapas = list(OrderedDict.fromkeys(s["step"] for s in rec.steps))
    url_etapa = {}
    for s in rec.steps:
        url_etapa[s["step"]] = s.get("url_after") or s.get("url")

    def junta(nomes):
        c = Counter(nomes)
        return ", ".join(f"{n}×{k}" if k > 1 else str(n) for n, k in c.items()) or "–"

    for i, st in enumerate(nomes_etapas, 1):
        ps = [f"{p['event']}" + ("ⁿ" if p.get("gtag") else "") for p in evs if p["step"] == st]
        cols = []
        for plat in ("GA4", "Meta", "Ads", "TikTok"):
            cols.append(junta([h["name"] for h in hits if h["step"] == st and h["plat"] == plat and h["name"]
                               and h["name"] not in ("timing_complete", "gtag.config")]))
        L.append(f"| {i} | {st} | {_caminho(url_etapa.get(st))[:45]} | {junta(ps)} | " + " | ".join(cols) + " |")
    L.append("")
    L.append("ⁿ = push via gtag() (ex.: `LIgtagDataLayer` = gtag nativo da plataforma). "
             "Ads = remarketing/ccm/conversão; `timing_complete`/`gtag.config` omitidos.")
    L.append("")

    # ----------------------------------------------------------- linha do tempo compacta
    L.append("## Linha do tempo (resumida)")
    L.append("`DL` = push no dataLayer · hits espelho do Google, gtm.*, gtag config e eventos sem nome omitidos")
    t0 = eventos[0]["ts"] if eventos else 0
    itens = []
    for p in evs:
        itens.append((p["ts"], 0, p))
    for h in hits:
        if h["name"] in ("timing_complete", "gtag.config", None):
            continue
        itens.append((h["ts"], 1, h))
    for s in rec.steps:
        itens.append((s["ts"], -1, s))
    itens.sort(key=lambda x: (x[0], x[1]))
    for ts, tipo, x in itens:
        t = f"{(ts - t0) / 1000:7.2f}s"
        if tipo == -1:
            L.append(f"\n**▶ {x['step']}** `{_caminho(x.get('url_after') or x.get('url'))}`")
        elif tipo == 0:
            iframe = " [iframe]" if not x.get("is_top", True) else ""
            L.append(f"- {t} DL[{x['dl_name']}] **{x['event']}**{iframe} {_resumo_push(x)}".rstrip())
        else:
            L.append(f"- {t} {x['plat']} {x['name']} `{x['tag']}` {_resumo_hit(x, ap)}".rstrip())
    L.append("")
    L.append("Arquivos: `events.json` (linha do tempo completa), `requests.json` (hits decodificados), `screenshots/`.")
    return "\n".join(L) + "\n"
