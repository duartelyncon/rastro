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
            # só é falha da loja se o push voltou ou se um hit da loja saiu de novo; o resto fica para confirmar
            da_loja = t["pushes"] or any("(da loja" in x for x in t["hits"])
            if not disparou:
                situacao = "✔ não disparou de novo"
            elif da_loja:
                situacao = "✖ DISPAROU DE NOVO — " + ", ".join(disparou)
            else:
                situacao = "⚠ saiu de novo, sem origem da loja comprovada (ver achados) — " + ", ".join(disparou)
            L.append(f"  - {t['step']}: `{t['alvo']}` {situacao}")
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


ROTULO_ORIGEM = {"loja": "da loja", "automatico": "automático da plataforma", "nao_identificada": "origem não identificada"}
ORDEM_PLAT = ("GA4", "Meta", "Ads", "TikTok")


def _envios(itens: list[dict]) -> str:
    c = Counter(i["envio"] for i in itens)
    return ", ".join(f"{n} {e}" for e, n in c.items())


def resumo(hits: list[dict], achados: list[dict]) -> dict:
    """Dados do resumo de topo: compras por plataforma e origem (nunca somadas) e contagem de achados."""
    conv = checks.resumo_conversoes(hits)
    linhas = []
    for plat in ORDEM_PLAT:
        if plat not in conv:
            continue
        d = conv[plat]
        cel = {}
        for origem, itens in d.items():
            partes = []
            for nome in sorted({i["nome"] for i in itens}):   # eventos diferentes nunca na mesma contagem
                grupo = [i for i in itens if i["nome"] == nome]
                extras = []
                pedidos = sorted({str(i["pedido"]) for i in grupo if i.get("pedido")})
                if pedidos:
                    extras.append("pedido " + ", ".join(pedidos))
                regras = sorted({str(i["regra"]) for i in grupo if i.get("regra")})
                if regras:
                    extras.append("regra " + ", ".join(regras))
                if origem == "loja" and any(i.get("forca") != "forte" for i in grupo):
                    extras.append("ligação com a loja só por nome e horário")
                extras.append(_envios(grupo))
                partes.append(f"{len(grupo)} {nome} ({'; '.join(extras)})")
            cel[origem] = " · ".join(partes)
        linhas.append({"plat": plat, **cel})
    por_conf = Counter(a["confianca"] for a in achados)
    confirmados = [a for a in achados if a["confianca"] == "confirmado"]
    return {"compras": linhas,
            "confirmados": len(confirmados),
            "erros": sum(1 for a in confirmados if a["sev"] == "ERRO"),
            "alertas": sum(1 for a in confirmados if a["sev"] == "ALERTA"),
            "provaveis": por_conf.get("provável", 0), "inconclusivos": por_conf.get("inconclusivo", 0),
            "principais": [a["msg"] for a in confirmados if a["sev"] in ("ERRO", "ALERTA")][:3]}


def resumo_linhas(r: dict) -> list[str]:
    L = ["## Resumo", ""]
    if r["compras"]:
        L.append("Compras recebidas por plataforma — origens nunca somadas; “bloqueado pelo teste” não chegou à plataforma:")
        L.append("")
        L.append("| Plataforma | Da loja | Automático da plataforma | Origem não identificada |")
        L.append("|---|---|---|---|")
        for c in r["compras"]:
            L.append(f"| {c['plat']} | {c.get('loja') or '–'} | {c.get('automatico') or '–'} | {c.get('nao_identificada') or '–'} |")
    else:
        L.append("Nenhum evento de compra nesta execução.")
    L.append("")
    L.append(f"Achados: **{r['confirmados']} confirmado(s)** ({r['erros']} erro(s), {r['alertas']} alerta(s)) · "
             f"{r['provaveis']} provável(is) · {r['inconclusivos']} inconclusivo(s) — prováveis e inconclusivos só "
             "trazem o passo para confirmar, sem recomendação de correção.")
    if r["principais"]:
        L.append("")
        L.append("Principais confirmados:")
        L += [f"{n}. {m}" for n, m in enumerate(r["principais"], 1)]
    L.append("")
    return L


def achados_linhas(achados: list[dict]) -> list[str]:
    L = [f"## Achados ({len(achados)})", ""]
    if not achados:
        return L + ["Nenhum achado.", ""]
    for n, a in enumerate(achados, 1):
        L.append(f"### {n}. [{a['sev']} · {a['confianca']}] {a['msg']}")
        L.append("**Evidência:**")
        L += [f"- {e}" for e in a["evidencia"]]
        if a["fazer"]:
            L.append(f"**O que fazer:** {a['fazer']}")
        if a["confirmar"]:
            L.append(f"**Como confirmar (sem corrigir ainda):** {a['confirmar']}")
        L.append(f"**O que NÃO mexer:** {a['nao_mexer']}")
        L.append("")
    return L


def hits_por_origem_linhas(hits: list[dict]) -> list[str]:
    L = ["## Hits por plataforma, evento e origem", "",
         "| Plataforma | Evento | Destino | Origem | Enviados | Bloqueados pelo teste | Outros |", "|---|---|---|---|---|---|---|"]
    grupos: "OrderedDict[tuple, list]" = OrderedDict()
    for h in sorted(hits, key=lambda x: (ORDEM_PLAT.index(x["plat"]) if x["plat"] in ORDEM_PLAT else 9, str(x["name"]))):
        if h["name"] in (None, "timing_complete", "gtag.config"):
            continue
        grupos.setdefault((h["plat"], h["name"], h["tag"], h["origem"]), []).append(h)
    for (plat, nome, tag, origem), hs in grupos.items():
        env = sum(1 for h in hs if h["envio"] == "enviado")
        blq = sum(1 for h in hs if h["envio"] == "bloqueado pelo teste")
        L.append(f"| {plat} | `{nome}` | `{tag}` | {ROTULO_ORIGEM[origem]} | {env} | {blq} | {len(hs) - env - blq} |")
    L.append("")
    return L


def build(rec, cfg: dict, meta: dict, eventos: list[dict]) -> str:
    achados = checks.run(rec, cfg, meta.get("consent", "none"), meta)
    evs, hits = checks.analisar(rec)
    ap = apelidos(hits)
    L: list[str] = []

    # ----------------------------------------------------------- cabeçalho + resumo (10 s)
    L.append(f"# Auditoria de tracking — {cfg.get('display_name') or cfg['name']}")
    L.append(f"{meta['started']} | plataforma {meta.get('platform')} | modo {meta['mode']} | "
             f"consent={meta['consent']} | bloqueio de hits={meta['block']} | resultado: {meta['outcome']}")
    if rec.consent_note:
        L.append(f"Obs.: {rec.consent_note}")
    L.append("")
    L += resumo_linhas(resumo(hits, achados))

    # ----------------------------------------------------------- achados
    L += achados_linhas(achados)

    # ----------------------------------------------------------- detalhes
    L.append("---")
    L.append("# Detalhes")
    L.append("")
    L.append("## Tags detectadas")
    L += tags_linhas(rec, cfg, hits)
    L.append("")
    L += hits_por_origem_linhas(hits)
    L += testes_linhas(rec, meta, hits)

    L.append("## Linha do tempo")
    L.append("Agrupada pela página real; cada hit traz origem e situação de envio. `DL` = push no dataLayer.")
    t0 = eventos[0]["ts"] if eventos else 0
    itens = [(p["ts"], 0, p) for p in evs]
    itens += [(h["ts"], 1, h) for h in hits if h["name"] not in ("timing_complete", "gtag.config", None)]
    itens.sort(key=lambda x: (x[0], x[1]))
    pagina = acao = None
    from .origin import caminho
    navs = sorted(rec.navs, key=lambda n: n["ts"])

    def topo(ts, padrao):   # página principal no momento do push (pushes de iframe usam a página de cima)
        url = None
        for n in navs:
            if n["ts"] > ts:
                break
            url = n["url"]
        return caminho(url) if url else caminho(padrao)

    for ts, tipo, x in itens:
        t = f"{(ts - t0) / 1000:7.2f}s"
        pg = x["pagina"] if tipo == 1 else topo(ts, x.get("url"))
        if pg != pagina:
            pagina = pg
            L.append(f"\n**Página {pagina}**")
        if tipo == 1 and x["acao"] != acao:
            acao = x["acao"]
            L.append(f"- ação: {acao}")
        if tipo == 0:
            iframe = " [iframe]" if not x.get("is_top", True) else ""
            L.append(f"  - {t} DL[{x['dl_name']}] **{x['event']}**{iframe} {_resumo_push(x)}".rstrip())
        else:
            origem = {"loja": "loja", "automatico": "AUTOMÁTICO", "nao_identificada": "origem ?"}[x["origem"]]
            L.append(f"  - {t} {x['plat']} {x['name']} `{x['tag']}` [{origem}] [{x['envio']}] "
                     f"{_resumo_hit(dict(x, blocked=False, resultado=None), ap)}".rstrip())
    L.append("")
    L.append("Arquivos: `events.json` (linha do tempo completa), `requests.json` (hits decodificados), `screenshots/`.")
    return "\n".join(L) + "\n"
