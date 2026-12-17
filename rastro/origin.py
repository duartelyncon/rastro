"""Origem, página, ação e situação de envio de cada hit.

Origem (regra: na dúvida, "não identificada" — nunca se assume que um hit é da loja):
  - "automatico": evento gerado pela própria plataforma, com marca explícita no payload
        Meta    es=automatic (eventos automáticos / configuração sem código; est_source = regra)
        TikTok  _inspection.trigger_source = pixel_self
        GA4/Ads parâmetro ae (medição aprimorada da tag Google: scroll, form_start, form_submit...)
  - "loja": ligado à implementação da loja por evidência:
        forte   eid igual ao eventID de um push · order_id/transaction_id igual ao de um push
        média   push do mesmo evento na mesma página, até 2 s depois / 6 s antes do hit ·
                page_view/config ligado a um gtag('config') ou à tag Google carregada naquela página
  - "nao_identificada": nenhuma das anteriores.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

AUTO, LOJA, NAO_ID = "automatico", "loja", "nao_identificada"
ROTULO_ORIGEM = {AUTO: "automático da plataforma", LOJA: "da loja", NAO_ID: "origem não identificada"}

JANELA = (-2000, 6000)        # hit até 2 s antes (disparo no clique) e 6 s depois do push
JANELA_GA4 = (-2000, 12000)   # o GA4 envia eventos em lote: o hit pode sair vários segundos depois
JANELA_CONFIG = (-1000, 15000)  # page_view enviado pela configuração da tag ao carregar a página

META = {"view_item": "ViewContent", "add_to_cart": "AddToCart", "begin_checkout": "InitiateCheckout",
        "add_payment_info": "AddPaymentInfo", "purchase": "Purchase", "search": "Search",
        "add_to_wishlist": "AddToWishlist", "sign_up": "CompleteRegistration", "generate_lead": "Lead"}
TIKTOK = {"view_item": "ViewContent", "add_to_cart": "AddToCart", "begin_checkout": "InitiateCheckout",
          "add_payment_info": "AddPaymentInfo", "purchase": "CompletePayment", "search": "Search"}


def caminho(url: str | None) -> str:
    if not url:
        return "?"
    p = urlsplit(url)
    return (p.path or "/") + ("#" + p.fragment if p.fragment.startswith("/") else "")


def _norm(s) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


# ----------------------------------------------------------------- pushes "achatados" para comparação
def pushes_comparaveis(rec) -> list[dict]:
    """Todos os pushes (inclusive gtag config/event e gtm.*) com nome, página de topo, eventID e pedido."""
    navs = sorted(rec.navs, key=lambda n: n["ts"])

    def topo(ts):
        url = None
        for n in navs:
            if n["ts"] <= ts:
                url = n["url"]
            else:
                break
        return url

    out = []
    for p in rec.pushes:
        data = p.get("data") if isinstance(p.get("data"), dict) else {}
        nome, params, config_id = p.get("event"), data, None
        if "__gtag__" in data:
            args = data.get("__gtag__") or []
            params = args[2] if len(args) > 2 and isinstance(args[2], dict) else {}
            if args and args[0] == "event" and len(args) > 1:
                nome = args[1]
            elif args and args[0] == "config" and len(args) > 1:
                nome, config_id = "gtag:config", args[1]
            else:
                continue
        if not nome:
            continue
        ec = params.get("ecommerce") if isinstance(params.get("ecommerce"), dict) else params
        tid = ec.get("transaction_id") if isinstance(ec, dict) else None
        if tid is None and isinstance(ec, dict):
            for v in ec.values():   # LI: dados de pedido às vezes fora de "ecommerce"
                if isinstance(v, dict) and v.get("transaction_id"):
                    tid = v["transaction_id"]
        out.append({"ts": p["ts"], "evento": nome, "dl": p.get("dl_name"), "gtag": bool(p.get("gtag")),
                    "event_id": data.get("eventID") or params.get("event_id"), "tid": str(tid) if tid else None,
                    "config_id": config_id, "pagina": caminho(topo(p["ts"]) or p.get("url")),
                    "step": p.get("step")})
    return out


def _via(p: dict) -> str:
    if p["gtag"]:
        return f"gtag() direto na página (array `{p['dl']}`)"
    return f"dataLayer `{p['dl']}`" + (" (lido pelo GTM)" if p["dl"] == "dataLayer" else "")


def _casa_nome(h: dict, evento: str) -> bool:
    nome = h.get("name")
    if h["plat"] in ("GA4", "Ads"):
        return nome == evento
    mapa = META if h["plat"] == "Meta" else TIKTOK
    return nome == mapa.get(evento) or _norm(nome) == _norm(evento)


# ----------------------------------------------------------------- marca de automático
def marca_automatico(h: dict, req: dict) -> str | None:
    d = req.get("decoded") or {}
    if h["plat"] == "Meta" and isinstance(d, dict) and d.get("es") == "automatic":
        partes = ["es=automatic"]
        if d.get("est_source"):
            partes.append(f"est_source={d['est_source']} (regra que gerou o evento)")
        if (d.get("cd") or {}).get("cs_est"):
            partes.append("cd[cs_est]=true")
        return " · ".join(partes)
    if h["plat"] == "TikTok" and isinstance(d, dict) and d.get("trigger_source") == "pixel_self":
        return "_inspection.trigger_source=pixel_self"
    if h["plat"] in ("GA4", "Ads"):
        raw = (h.get("raw") or {})
        if raw.get("ae"):
            return f"ae={raw['ae']} (evento automático da tag Google)"
    return None


# ----------------------------------------------------------------- origem
def classificar(h: dict, req: dict, pushes: list[dict], scripts: list[dict]) -> None:
    """Preenche h['origem'], h['origem_evid'] (texto da evidência) e h['origem_forca'] (forte|media|—)."""
    auto = marca_automatico(h, req)
    if auto:
        h.update(origem=AUTO, origem_evid=auto, origem_forca="forte", via=None)
        return
    pagina = caminho(h.get("page_url"))
    # forte: eid = eventID do push (o LI usa o mesmo id no Pixel e no dataLayer; às vezes com sufixo, ex.: "-PV")
    eid = h.get("eid")
    if eid:
        for p in pushes:
            if p["event_id"] and (eid == p["event_id"] or eid.startswith(str(p["event_id"]) + "-")):
                h.update(origem=LOJA, origem_forca="forte", via=_via(p),
                         origem_evid=f"eid {eid} = eventID do push `{p['evento']}` ({_via(p)})")
                return
    # forte: número do pedido igual ao de um push de compra
    tid = h.get("transaction_id")
    if tid:
        for p in pushes:
            if p["tid"] and str(tid) == p["tid"] and _casa_nome(h, p["evento"]):
                h.update(origem=LOJA, origem_forca="forte", via=_via(p),
                         origem_evid=f"pedido {tid} = transaction_id do push `{p['evento']}` ({_via(p)})")
                return
    # média: push do mesmo evento na mesma página e janela de tempo
    jan = JANELA_GA4 if h["plat"] == "GA4" else JANELA
    candidatos = [p for p in pushes if p["pagina"] == pagina and jan[0] <= h["ts"] - p["ts"] <= jan[1]
                  and _casa_nome(h, p["evento"])]
    if candidatos:
        p = min(candidatos, key=lambda x: abs(h["ts"] - x["ts"]))
        # gtag() alimenta só tags do Google; para Meta/TikTok o push é só coincidência de nome e horário
        alimenta = h["plat"] in ("GA4", "Ads") or not p["gtag"]
        h.update(origem=LOJA, origem_forca="media", via=_via(p) if alimenta else None,
                 origem_evid=f"push `{p['evento']}` ({_via(p)}) {(h['ts'] - p['ts']) / 1000:+.1f} s, na mesma página "
                             "(ligação por nome e horário, sem ID em comum)")
        return
    # média: page_view / gtag.config enviados pela configuração da tag Google nesta página
    if h["plat"] in ("GA4", "Ads") and h.get("name") in ("page_view", "gtag.config"):
        alvo = str(h.get("tag") or "")
        for p in pushes:
            if p["evento"] == "gtag:config" and p["config_id"] and p["config_id"] in (alvo, alvo.replace("AW-", "")) \
                    and p["pagina"] == pagina and JANELA_CONFIG[0] <= h["ts"] - p["ts"] <= JANELA_CONFIG[1]:
                h.update(origem=LOJA, origem_forca="media", via=_via(p),
                         origem_evid=f"gtag('config', '{p['config_id']}') nesta página ({_via(p)})")
                return
        for s in scripts:
            d = s.get("decoded") or {}
            if d.get("tag_id") in (alvo,) and d.get("loaded_by_gtm") and caminho(s.get("page_url")) == pagina \
                    and JANELA_CONFIG[0] <= h["ts"] - s["ts"] <= JANELA_CONFIG[1]:
                h.update(origem=LOJA, origem_forca="media", via="tag Google carregada pelo GTM",
                         origem_evid=f"tag Google {alvo} carregada pelo GTM nesta página (gtag/js?id={alvo}&cx=c)")
                return
    h.update(origem=NAO_ID, origem_forca=None, via=None,
             origem_evid="sem marca de evento automático e sem eventID, pedido ou push que ligue o hit à implementação da loja")


# ----------------------------------------------------------------- envio
def situacao_envio(h: dict) -> str:
    if h.get("blocked"):
        return "bloqueado pelo teste"
    res = h.get("resultado") or ""
    if res.startswith("HTTP "):
        return "enviado" if int(res[5:]) < 400 else f"enviado com erro ({res})"
    if res.startswith("falhou"):
        return res
    return "sem resposta registrada"


# ----------------------------------------------------------------- página e ação
def acao_do_hit(h: dict, rec, botoes: list[dict]) -> tuple[str, str]:
    """(descrição da ação, fonte) — fonte: 'registrada' (log do script) ou 'inferida'."""
    pagina = caminho(h.get("page_url"))
    navs = [n for n in rec.navs if n["ts"] <= h["ts"]]
    nav = max(navs, key=lambda n: n["ts"]) if navs else None
    acoes = [a for a in getattr(rec, "acoes", []) if a["ts"] <= h["ts"] + 50]
    if acoes:
        a = max(acoes, key=lambda x: x["ts"])
        if a["tipo"] in ("clique", "preenchimento") and (nav is None or a["ts"] >= nav["ts"]):
            return f"{a['descricao']}, em {pagina}", "registrada"
        if a["tipo"] in ("navegar", "recarregar") or (nav and a["ts"] < nav["ts"]):
            depois = "" if a["tipo"] in ("navegar", "recarregar") else f" (após {a['descricao']})"
            return f"carregamento de {pagina}{depois}", "registrada"
    # sem log de ações (execuções antigas): o próprio Pixel do Meta informa o texto do botão clicado
    for b in botoes:
        if b["pagina"] == pagina and -1500 <= h["ts"] - b["ts"] <= 1500:
            return f"clique em “{b['texto']}”, em {pagina} (texto do botão informado pelo Pixel do Meta)", "inferida"
    if nav and h["ts"] - nav["ts"] <= 10000:
        return f"carregamento de {pagina}", "inferida"
    return f"interação em {pagina} (ação não registrada nesta execução)", "inferida"


def botoes_clicados(rec, hits: list[dict]) -> list[dict]:
    """Cliques revelados pelos SubscribedButtonClick do Meta (texto do botão, página, momento)."""
    out = []
    for h in hits:
        if h["plat"] == "Meta" and h.get("name") == "SubscribedButtonClick":
            txt = (h.get("params") or {}).get("buttonText")
            if txt:
                out.append({"ts": h["ts"], "pagina": caminho(h.get("page_url")), "texto": " ".join(str(txt).split())[:60]})
    return out


def anotar(rec, hits: list[dict]) -> list[dict]:
    """Anota origem, página, ação e envio em cada hit lógico. Retorna os próprios hits."""
    pushes = pushes_comparaveis(rec)
    scripts = [r for r in rec.requests if r["type"] == "gtag_js"]
    botoes = botoes_clicados(rec, hits)
    for h in hits:
        req = rec.requests[h["req"]]
        classificar(h, req, pushes, scripts)
        h["pagina"] = caminho(h.get("page_url"))
        h["acao"], h["acao_fonte"] = acao_do_hit(h, rec, botoes)
        h["envio"] = situacao_envio(h)
        d = req.get("decoded") or {}
        if h["plat"] == "Meta" and isinstance(d, dict):
            h["regra"] = d.get("est_source")
            h["ss_otp"] = d.get("ss_otp")
    return hits
