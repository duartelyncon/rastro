"""Achados (diagnóstico) a partir dos pushes e dos hits classificados por origem.

Trabalha sobre:
  - pushes do dataLayer (todos os dataLayers detectados, inclusive gtag nativo)
  - hits "lógicos" (um por evento; espelhos do próprio Google ficam de fora)
Severidades: ERRO > ALERTA > INFO.
"""
from __future__ import annotations

import json

# eventos de e-commerce GA4 e o que cada um precisa
ECOM = {"view_item_list", "select_item", "view_item", "add_to_cart", "remove_from_cart", "view_cart",
        "begin_checkout", "add_shipping_info", "add_payment_info", "purchase", "refund",
        "add_to_wishlist", "view_promotion", "select_promotion"}
PEDE_VALOR = {"view_item", "add_to_cart", "remove_from_cart", "view_cart", "begin_checkout",
              "add_shipping_info", "add_payment_info", "purchase", "refund"}

# GA4 -> Meta (padrão)
META = {"view_item": "ViewContent", "add_to_cart": "AddToCart", "begin_checkout": "InitiateCheckout",
        "add_payment_info": "AddPaymentInfo", "purchase": "Purchase", "search": "Search",
        "add_to_wishlist": "AddToWishlist", "sign_up": "CompleteRegistration", "generate_lead": "Lead"}
META_PEDE_VALOR = {"Purchase", "AddToCart", "InitiateCheckout", "ViewContent", "AddPaymentInfo"}

# hits automáticos/de configuração que normalmente não têm push correspondente
AUTO_HITS = {"page_view", "user_engagement", "scroll", "session_start", "first_visit", "form_start",
             "form_submit", "click", "file_download", "video_start", "video_progress", "video_complete",
             "view_search_results", "gtag.config", "timing_complete", "PageView", "SubscribedButtonClick",
             "Microdata", "Pageview", "LandingPageView", "EngagedSession", "conversion", None}

COLETA = {"ga4": "GA4", "meta": "Meta", "ads_ccm": "Ads", "ads_remarketing": "Ads",
          "ads_conversion": "Ads", "tiktok": "TikTok"}
VOLATEIS = {"eventID", "event_id", "gtm.uniqueEventId", "gtm.start", "_et", "engagement_time_msec"}

JANELA_DUP_MS = 3000
JANELA_MATCH = (-2000, 6000)  # hit pode vir até 2s antes (disparo no clique) / 6s depois do push
TIKTOK = {"view_item": "ViewContent", "add_to_cart": "AddToCart", "begin_checkout": "InitiateCheckout",
          "add_payment_info": "AddPaymentInfo", "purchase": "CompletePayment", "search": "Search"}


# ----------------------------------------------------------------- normalização
def eventos_dl(pushes: list[dict]) -> list[dict]:
    """Pushes que representam eventos de negócio (sem gtm.*, sem comandos gtag config/js/set)."""
    out = []
    for p in pushes:
        ev = p.get("event")
        if not ev or str(ev).startswith(("gtm.", "gtag:")):
            continue
        data = p.get("data")
        if p.get("gtag"):
            args = data.get("__gtag__", [])
            params = args[2] if len(args) > 2 and isinstance(args[2], dict) else {}
        else:
            params = data if isinstance(data, dict) else {}
        out.append(dict(p, params=params))
    return out


def hits_logicos(requests: list[dict]) -> list[dict]:
    """Um registro por evento enviado (GA4 em lote vira vários)."""
    out = []
    for i, r in enumerate(requests):
        if r["type"] not in COLETA or "mirror_of" in r:
            continue
        d = r.get("decoded") or {}
        base = {"plat": COLETA[r["type"]], "type": r["type"], "ts": r["ts"], "step": r["step"],
                "req": i, "page_url": r.get("page_url"), "frame_url": r.get("frame_url"),
                "blocked": r.get("blocked"), "status": r.get("status"), "server_side": r.get("server_side"),
                "resultado": r.get("resultado"), "cid": r.get("ga4_cid"), "sid": r.get("ga4_sid"),
                "gclaw": r.get("gclaw")}
        if r["type"] == "ga4":
            for e in d:
                pr = e.get("params") or {}
                out.append(dict(base, name=e.get("en"), tag=e.get("tid"), params=pr, items=e.get("items") or [],
                                value=pr.get("value"), currency=pr.get("currency"),
                                transaction_id=pr.get("transaction_id"), dl=e.get("dl"),
                                consent=e.get("consent"), gcd=e.get("gcd"), raw=e.get("raw") or {}))
        elif r["type"] == "meta":
            cd = d.get("cd") or {}
            out.append(dict(base, name=d.get("ev"), tag=d.get("id"), params=cd, eid=d.get("eid"),
                            items=cd.get("content_ids") or cd.get("contents") or [],
                            value=cd.get("value"), currency=cd.get("currency"),
                            transaction_id=cd.get("order_id")))
        elif r["type"] == "tiktok":
            pr = d.get("properties") or {}
            out.append(dict(base, name=d.get("ev"), tag=d.get("id"), params=pr, eid=d.get("eid") or None,
                            items=pr.get("contents") or [], value=pr.get("value"), currency=pr.get("currency"),
                            transaction_id=pr.get("order_id")))
        else:
            # Ads: ID sempre no formato AW-123 (remarketing usa só o número)
            tag = d.get("conversion_id") or ""
            tag = (tag if str(tag).startswith("AW-") else f"AW-{tag}") if tag else "(sem ID)"
            out.append(dict(base, name=d.get("en") or d.get("label"), tag=tag,
                            params=d.get("raw") or {}, items=[], value=d.get("value"),
                            currency=d.get("currency"), transaction_id=d.get("transaction_id"),
                            consent=d.get("consent"), raw=d.get("raw") or {}))
    # ccm/collect é um canal paralelo do mesmo evento Ads: se já há remarketing/conversão
    # do mesmo ID+evento em até 2s, o ccm não conta como hit separado
    ads = [h for h in out if h["plat"] == "Ads" and h["type"] != "ads_ccm"]
    out = [h for h in out if not (h["type"] == "ads_ccm" and any(
        a["tag"] == h["tag"] and a["name"] == h["name"] and abs(a["ts"] - h["ts"]) < 2000 for a in ads))]
    return out


def _limpo(obj):
    if isinstance(obj, dict):
        return {k: _limpo(v) for k, v in obj.items() if k not in VOLATEIS}
    if isinstance(obj, list):
        return [_limpo(x) for x in obj]
    return obj


def _ecom(params: dict) -> tuple[dict, str | None]:
    """Acha o objeto de e-commerce do push. Retorna (dados, observação de formato)."""
    if "ecommerce" in params and isinstance(params["ecommerce"], dict):
        ec = params["ecommerce"]
        legado = {"detail", "add", "remove", "checkout", "purchase", "impressions", "click"} & set(ec)
        if legado and "items" not in ec:
            return ec, "legado"
        return ec, None
    if "items" in params or "value" in params:        # gtag('event', ..., {...}) ou push "plano"
        return params, None
    for k, v in params.items():                       # ex.: LI usa "shipping"/"payment" em vez de "ecommerce"
        if isinstance(v, dict) and ("items" in v or "value" in v):
            return v, f"fora_de_ecommerce:{k}"
    return {}, "sem_ecommerce"


def _vazio(v) -> bool:
    return v is None or v == "" or v == [] or v == "[undefined]"


# ----------------------------------------------------------------- checagens
def casa(h: dict, nome_push: str) -> bool:
    """O hit `h` corresponde ao evento de dataLayer `nome_push`? (nome igual ou mapeado por plataforma)"""
    if h["plat"] in ("GA4", "Ads"):
        return h["name"] == nome_push
    if h["plat"] == "Meta":
        return h["name"] == META.get(nome_push) or str(h["name"]).lower() == nome_push.replace("_", "")
    if h["plat"] == "TikTok":
        return h["name"] == TIKTOK.get(nome_push) or str(h["name"]).lower() == nome_push.replace("_", "").lower()
    return False


def hits_do_evento(p: dict, hits: list[dict]) -> list[dict]:
    """Hits da mesma etapa, na janela do push, que correspondem ao evento dele."""
    return [h for h in hits if h["step"] == p["step"] and h.get("name")
            and JANELA_MATCH[0] <= h["ts"] - p["ts"] <= JANELA_MATCH[1] and casa(h, p["event"])]


# ----------------------------------------------------------------- testes especiais
ROTULO_ORIGEM_TXT = {"loja": "da loja", "automatico": "automático da plataforma",
                     "nao_identificada": "origem não identificada"}
RELOAD_ALVOS = {   # etapa de reload -> nomes (dataLayer e plataformas) que NÃO deveriam disparar de novo
    "reload_carrinho": {"add_to_cart", "AddToCart"},
    "reload_pedido": {"purchase", "Purchase", "conversion", "CompletePayment", "PlaceAnOrder"},
}


def teste_reload(rec, evs: list[dict], hits: list[dict]) -> list[dict]:
    """--reload-test: o que disparou de novo em cada etapa reload_*."""
    out = []
    for st in dict.fromkeys(s["step"] for s in rec.steps):
        if not st.startswith("reload_"):
            continue
        alvos = RELOAD_ALVOS.get(st, RELOAD_ALVOS["reload_carrinho"] | RELOAD_ALVOS["reload_pedido"])
        out.append({
            "step": st,
            "alvo": "purchase" if st == "reload_pedido" else "add_to_cart",
            "pushes": [f"{p['event']} ({p['dl_name']})" for p in evs if p["step"] == st and p["event"] in alvos],
            "hits": [f"{h['plat']} {h['name']} → {h['tag']}"
                     + (f" ({ROTULO_ORIGEM_TXT.get(h['origem'], '')}, {h.get('envio')})" if h.get("origem") else "")
                     for h in hits if h["step"] == st and h["name"] in alvos],
        })
    return out


def eh_conversao_ads(h: dict) -> bool:
    return h["plat"] == "Ads" and (h["type"] == "ads_conversion" or h["name"] in ("purchase", "conversion"))


def teste_gclid(hits: list[dict], gclid: str | None) -> dict | None:
    """--gclid: quais hits do Google Ads levaram o gclaw (e se é o gclid usado na entrada)."""
    if not gclid:
        return None
    ads = [h for h in hits if h["plat"] == "Ads"]
    com = [h for h in ads if h.get("gclaw")]
    return {
        "gclid": gclid,
        "total": len(ads),
        "com_gclaw": len(com),
        "valor_ok": sum(1 for h in com if str(gclid) in str(h["gclaw"])),
        "sem_gclaw": [h for h in ads if not h.get("gclaw")],
        "conversoes": [h for h in ads if eh_conversao_ads(h)],
    }


# ======================================================================================================
# Achados
#
# Cada achado: o que aconteceu (msg), evidência (lista), confiança (confirmado | provável | inconclusivo),
# o que fazer (SÓ se confirmado) ou como confirmar (provável/inconclusivo) e o que NÃO mexer.
# Origens diferentes nunca são somadas; "duplicado" exige mesma origem + mesmo evento + mesmo pedido/eid.
# ======================================================================================================
CONFIRMADO, PROVAVEL, INCONCLUSIVO = "confirmado", "provável", "inconclusivo"
CONVERSAO = {"GA4": {"purchase"}, "Meta": {"Purchase"}, "Ads": {"purchase", "conversion"},
             "TikTok": {"CompletePayment", "PlaceAnOrder", "Purchase"}}
SEM_ACAO_DE_ORIGEM = {"Pageview", "PageView", "page_view", "gtag.config", "timing_complete", "scroll",
                      "user_engagement", "form_start", "form_submit", "SubscribedButtonClick", "Microdata",
                      "EngagedSession", "LandingPageView", "EnrichAM", None}


def analisar(rec) -> tuple[list[dict], list[dict]]:
    """(pushes de negócio, hits lógicos anotados com origem/página/ação/envio)."""
    from . import origin
    evs = eventos_dl(rec.pushes)
    hits = origin.anotar(rec, hits_logicos(rec.requests))
    return evs, hits


def conf_por_origem(hs: list[dict]) -> str:
    """Confirmado só se TODOS os hits têm origem com evidência forte (ID em comum); senão, provável."""
    return CONFIRMADO if all(h.get("origem_forca") == "forte" for h in hs) else PROVAVEL


CONFIRMAR_ORIGEM = ("Confirmar a origem com a extensão da plataforma (ou GTM Preview) aberta: a ligação deste hit com a "
                    "implementação da loja é por nome e horário, sem ID em comum.")
# campos que cada plataforma precisa num evento de compra
CAMPOS_COMPRA = {"GA4": ("transaction_id", "value", "currency", "items"), "Meta": ("value", "currency"),
                 "Ads": ("transaction_id", "value"), "TikTok": ("value", "currency")}


def linha_hit(h: dict) -> str:
    """Uma linha de evidência por hit: o que foi, onde, como saiu e por que tem essa origem."""
    from .origin import ROTULO_ORIGEM
    extra = []
    if h.get("transaction_id"):
        extra.append(f"pedido {h['transaction_id']}")
    if h.get("eid"):
        extra.append(f"eid {h['eid']}")
    if h.get("value") not in (None, ""):
        extra.append(f"value {h['value']} {h.get('currency') or ''}".strip())
    extra = (" · " + " · ".join(extra)) if extra else ""
    return (f"requisição #{h['req']} · {h['plat']} `{h['name']}` → {h['tag']}{extra} · {h['acao']} · {h['envio']} · "
            f"origem: {ROTULO_ORIGEM[h['origem']]} ({h['origem_evid']})")


def run(rec, cfg: dict, consent: str, meta: dict | None = None) -> list[dict]:
    from .origin import AUTO, LOJA, NAO_ID, ROTULO_ORIGEM
    meta = meta or {}
    achados: list[dict] = []

    def add(sev, msg, evidencia, confianca, *, fazer=None, confirmar=None, nao_mexer=None, plat=None,
            steps=None, code=""):
        # regra: achado provável/inconclusivo não recebe correção, só o passo para confirmar
        if confianca != CONFIRMADO:
            fazer = None
            confirmar = confirmar or "Repetir o teste com o GTM Preview e a extensão da plataforma abertos."
        else:
            confirmar = None
        if msg and msg[0].isalpha():
            msg = msg[0].upper() + msg[1:]
        steps = list(dict.fromkeys(steps or ["-"]))
        achados.append({"sev": sev, "msg": msg, "step": steps[0], "steps": steps, "code": code,
                        "evidencia": evidencia, "confianca": confianca, "fazer": fazer, "confirmar": confirmar,
                        "nao_mexer": nao_mexer, "plataforma": plat})

    evs, hits = analisar(rec)
    if getattr(rec, "consent_note", None):
        consent = "none"   # banner não encontrado: não dá para cobrar o comportamento pós-rejeição
    data_teste = (meta.get("started") or "")[:10]

    # --- 1. containers esperados -------------------------------------------------------------------
    carregados = {(r.get("decoded") or {}).get("tag_id") for r in rec.requests if r["type"] == "gtm_js"}
    esperados = cfg.get("expected", {}).get("gtm") or []
    for gtm in esperados:
        if gtm not in carregados:
            add("ERRO", f"O container {gtm} não carregou",
                [f"Nenhuma requisição gtm.js?id={gtm} durante o teste"], CONFIRMADO,
                fazer=f"Conferir se o snippet do GTM {gtm} está instalado no tema/plataforma da loja.",
                nao_mexer="As tags dentro do container: o problema é o carregamento do container.", code="gtm_ausente")
    for gtm in sorted(x for x in carregados if x and esperados and x not in esperados):
        add("ALERTA", f"Container GTM não esperado carregado: {gtm}", [f"Requisição gtm.js?id={gtm}"], CONFIRMADO,
            fazer="Confirmar com o cliente se esse container é conhecido; se não for, remover o snippet dele.",
            nao_mexer=f"O(s) container(s) esperado(s): {', '.join(esperados)}.", code="gtm_extra")

    # --- 2. conversões (Purchase e equivalentes), sempre separadas por origem ------------------------
    conv = [h for h in hits if h["name"] in CONVERSAO.get(h["plat"], ())]
    loja_conv = [h for h in conv if h["origem"] == LOJA]
    pedidos_loja = sorted({str(h["transaction_id"]) for h in loja_conv if h.get("transaction_id")})
    nao_mexer_loja = (f"A compra da loja (pedido {', '.join(pedidos_loja)}) em "
                      f"{', '.join(sorted({h['plat'] for h in loja_conv if h.get('transaction_id')}))}: são outros hits, "
                      "ligados ao pedido, e não devem ser removidos por causa deste achado. Também não mexer nas tags "
                      "e na integração da loja: este evento não vem delas."
                      if pedidos_loja else "As tags e a integração da loja: este evento não vem delas.")

    # 2a. conversões automáticas da plataforma (agrupadas por plataforma + regra)
    grupos: dict[tuple, list[dict]] = {}
    for h in conv:
        if h["origem"] == AUTO:
            grupos.setdefault((h["plat"], h["tag"], h["name"], h.get("regra")), []).append(h)
    for (plat, tag, nome, regra), hs in grupos.items():
        botoes = sorted({b for b in (_botao_do_clique(h, hits) for h in hs) if b})
        ev = [linha_hit(h) for h in hs]
        for h in hs:   # par com o clique que acionou a regra (Meta: est_fired do SubscribedButtonClick)
            par = [x for x in hits if x["plat"] == "Meta" and x["name"] == "SubscribedButtonClick"
                   and x["page_url"] == h["page_url"] and abs(x["ts"] - h["ts"]) <= 1500]
            for x in par:
                rx = (rec.requests[x["req"]].get("decoded") or {})
                ev.append(f"  ↳ requisição #{x['req']} SubscribedButtonClick do botão "
                          f"“{(x.get('params') or {}).get('buttonText')}” · est_fired={rx.get('est_fired')}")
        enviados = sum(1 for h in hs if h["envio"] == "enviado")
        regra_txt = f" (regra {regra})" if regra else ""
        onde = f" no clique em {', '.join(f'“{b}”' for b in botoes)}" if botoes else ""
        if plat == "Meta":
            fazer = (f"No Gerenciador de Eventos do Meta, abrir o pixel {tag} → Configurações e revisar os eventos "
                     f"automáticos / configuração de eventos sem código: desativar o {nome} gerado{onde}"
                     f"{' (identificador ' + regra + ')' if regra else ''}. O teste é de {data_teste}: antes de mexer, "
                     "confirme que essa configuração ainda existe.")
        elif plat == "TikTok":
            fazer = (f"No TikTok Events Manager, abrir o pixel {tag} e revisar os eventos automáticos / configuração "
                     f"sem código: desativar o {nome} gerado automaticamente{onde}. O teste é de {data_teste}.")
        else:
            fazer = f"Revisar a medição automática da tag Google {tag} que gera {nome}. O teste é de {data_teste}."
        add("ALERTA", f"{plat} recebeu {len(hs)} {nome} automático(s) da plataforma{regra_txt}{onde}, "
            f"sem relação com o pedido ({enviados} enviado(s), {len(hs) - enviados} bloqueado(s) pelo teste)",
            ev, CONFIRMADO, fazer=fazer, nao_mexer=nao_mexer_loja, plat=plat,
            steps=[h["step"] for h in hs], code="conversao_automatica")

    # 2b. duplicidade: mesma origem (loja) + mesmo evento + mesmo pedido ou eid
    dup: dict[tuple, list[dict]] = {}
    for h in loja_conv:
        for chave in (("pedido", h.get("transaction_id")), ("eid", h.get("eid"))):
            if chave[1]:
                dup.setdefault((h["plat"], h["tag"], h["name"]) + chave, []).append(h)
    vistos_dup = set()
    for (plat, tag, nome, tipo_chave, valor), hs in dup.items():
        ids = tuple(sorted(h["req"] for h in hs))
        if len(hs) < 2 or ids in vistos_dup:
            continue
        vistos_dup.add(ids)
        vias = sorted({h.get("via") or "?" for h in hs})
        fazer = (f"Manter uma única implementação do {nome} no {plat}: hoje ele sai por {' e por '.join(vias)}."
                 if len(vias) > 1 else
                 f"Achar por que a mesma implementação ({vias[0]}) dispara duas vezes (acionador da tag/código) e corrigir.")
        add("ERRO", f"{plat} {nome} da loja duplicado: {len(hs)}× com o mesmo {tipo_chave} {valor}",
            [linha_hit(h) for h in hs], conf_por_origem(hs), fazer=fazer, confirmar=CONFIRMAR_ORIGEM,
            nao_mexer="O evento nas outras plataformas e o push do dataLayer: a duplicidade é só deste destino.",
            plat=plat, steps=[h["step"] for h in hs], code="conversao_duplicada")

    # 2c. qualidade dos dados das conversões da loja
    for h in loja_conv:
        falta = []
        for campo in CAMPOS_COMPRA.get(h["plat"], ()):
            vazio = not h.get("items") if campo == "items" else _vazio(h.get(campo))
            if vazio:
                falta.append(campo)
        if h["plat"] == "Meta" and _vazio(h["params"].get("content_ids")) and _vazio(h["params"].get("contents")):
            falta.append("content_ids/contents")
        if falta:
            add("ERRO" if "value" in falta or "transaction_id" in falta else "ALERTA",
                f"{h['plat']} {h['name']} da loja sem {', '.join(falta)}", [linha_hit(h)], conf_por_origem([h]),
                confirmar=CONFIRMAR_ORIGEM,
                fazer=f"Na tag que envia este {h['name']} ({h.get('via') or 'implementação da loja'}), "
                      f"mapear {', '.join(falta)} a partir do push do pedido.",
                nao_mexer="Os outros parâmetros deste evento e as outras plataformas que estão completas.",
                plat=h["plat"], steps=[h["step"]], code="conversao_incompleta")

    # 2d. conversões de origem não identificada
    for h in conv:
        if h["origem"] == NAO_ID and not h["step"].startswith("reload_"):
            add("ALERTA", f"{h['plat']} recebeu {h['name']} de origem não identificada ({h['acao']})",
                [linha_hit(h)], INCONCLUSIVO, plat=h["plat"], steps=[h["step"]], code="conversao_origem_desconhecida",
                confirmar="Repetir a compra com o GTM Preview e a extensão da plataforma abertos e identificar qual "
                          "tag, código ou app envia este evento.",
                nao_mexer="Nenhuma tag ou evento: não remover nada antes de saber a origem.")

    # 2e. valor divergente entre plataformas, só entre conversões DA LOJA do mesmo pedido
    por_pedido: dict[str, list[dict]] = {}
    for h in loja_conv:
        if h.get("transaction_id") and h.get("value") not in (None, ""):
            por_pedido.setdefault(str(h["transaction_id"]), []).append(h)
    for pedido, hs in por_pedido.items():
        vals = {}
        for h in hs:
            try:
                vals.setdefault(round(float(h["value"]), 2), []).append(h)
            except (TypeError, ValueError):
                pass
        if len(vals) > 1:
            det = " · ".join(f"{v:g} em {', '.join(sorted({x['plat'] + ' ' + x['name'] for x in xs}))}"
                             for v, xs in sorted(vals.items()))
            add("ALERTA", f"Pedido {pedido}: value diferente entre plataformas ({det})", [linha_hit(h) for h in hs],
                conf_por_origem(hs), confirmar=CONFIRMAR_ORIGEM, fazer="Definir qual valor é o certo para o negócio (com ou sem frete e desconto) e alinhar o "
                                  "value das tags que divergem.",
                nao_mexer="O valor do pedido na plataforma da loja: o ajuste é só no que cada tag envia.",
                steps=[h["step"] for h in hs], code="valor_divergente")

    # 2f. pedido gerado sem conversão da loja numa plataforma presente
    pedidos_push = [p for p in evs if p["event"] == "purchase"]
    if pedidos_push:
        for plat in ("GA4", "Meta", "Ads", "TikTok"):
            tem_plat = any(h["plat"] == plat and h["origem"] == LOJA for h in hits)
            if tem_plat and not any(h["plat"] == plat for h in loja_conv):
                add("ALERTA", f"{plat}: nenhum evento de compra da loja ligado ao pedido",
                    [f"Push purchase em {', '.join(sorted({p['dl_name'] for p in pedidos_push}))}; nenhum hit "
                     f"{'/'.join(sorted(CONVERSAO[plat]))} do {plat} com evidência de origem na loja"],
                    PROVAVEL, plat=plat, steps=[p["step"] for p in pedidos_push], code="conversao_ausente",
                    confirmar=f"Abrir a página do pedido com a extensão do {plat} (ou GTM Preview) e ver se o evento de "
                              "compra sai; o hit pode ter saído depois da janela de observação do teste.",
                    nao_mexer="Não criar tag nova antes de confirmar: pode gerar duplicidade.")

    # 2g. eventos de e-commerce (fora a compra) sem value/currency, agrupados por plataforma, evento e origem
    sem_valor: dict[tuple, list[dict]] = {}
    for h in hits:
        pede = ((h["plat"] == "GA4" and h["name"] in PEDE_VALOR - {"purchase", "refund"})
                or (h["plat"] == "Meta" and h["name"] in META_PEDE_VALOR - {"Purchase"}))
        if not pede or h["origem"] == AUTO:
            continue
        falta = tuple(k for k in ("value", "currency") if _vazio(h.get(k)))
        if falta:
            sem_valor.setdefault((h["plat"], h["tag"], h["name"], h["origem"], falta), []).append(h)
    for (plat, tag, nome, origem, falta), hs in sem_valor.items():
        da_loja = origem == LOJA
        add("ALERTA", f"{plat} `{nome}` ({ROTULO_ORIGEM_TXT[origem]}) sai sem {', '.join(falta)}",
            [linha_hit(h) for h in hs], conf_por_origem(hs) if da_loja else INCONCLUSIVO,
            fazer=(f"Na tag que envia o {nome} ao {plat} ({hs[0].get('via') or 'implementação da loja'}), mapear "
                   f"{', '.join(falta)}. Se o push do dataLayer também não tem esses campos, corrigir o push primeiro."
                   if da_loja else None),
            confirmar=(CONFIRMAR_ORIGEM if da_loja else
                       "Identificar qual tag, código ou app envia este evento (GTM Preview e extensão da plataforma) "
                       "antes de decidir onde mapear o valor."),
            nao_mexer="A compra e os eventos que já saem com value; não criar outra tag para este evento.",
            plat=plat, steps=[h["step"] for h in hs], code="evento_sem_valor")

    # --- 3. recarregar a página (--reload-test) -----------------------------------------------------
    for st in [s for s in dict.fromkeys(x["step"] for x in rec.steps) if s.startswith("reload_")]:
        alvos = RELOAD_ALVOS.get(st, set())
        for h in [h for h in hits if h["step"] == st and h["name"] in alvos]:
            antes = [x for x in hits if x["ts"] < h["ts"] and x["plat"] == h["plat"] and x["name"] == h["name"]
                     and x["origem"] == h["origem"]]
            mesmo_pedido = [x for x in antes if h.get("transaction_id") and x.get("transaction_id") == h["transaction_id"]]
            if h["origem"] == LOJA and mesmo_pedido:
                add("ERRO", f"{h['plat']} {h['name']} da loja disparou de novo ao recarregar a página (pedido "
                    f"{h['transaction_id']})", [linha_hit(x) for x in mesmo_pedido + [h]],
                    conf_por_origem(mesmo_pedido + [h]), confirmar=CONFIRMAR_ORIGEM,
                    fazer="Impedir o reenvio no recarregamento (ex.: disparar só uma vez por pedido, com cookie ou "
                          "verificação do transaction_id) na implementação indicada na origem.",
                    nao_mexer="O primeiro envio do pedido, que é o legítimo.", plat=h["plat"], steps=[st],
                    code="reload_redispara")
            else:
                add("ALERTA", f"{h['plat']} {h['name']} ({ROTULO_ORIGEM[h['origem']]}) saiu de novo ao recarregar a "
                    "página do pedido", [linha_hit(x) for x in antes] + [linha_hit(h)], INCONCLUSIVO,
                    plat=h["plat"], steps=[st], code="reload_redispara",
                    confirmar="Repetir o recarregamento com a extensão da plataforma aberta e identificar a origem do "
                              "evento; verificar no painel da plataforma se ele é contado como nova conversão.",
                    nao_mexer="Nenhuma tag: a origem deste hit não foi identificada.")
        repush = [p for p in evs if p["step"] == st and p["event"] in alvos]
        for p in repush:
            add("ALERTA", f"O site empurrou `{p['event']}` de novo no dataLayer `{p['dl_name']}` ao recarregar a página",
                [f"push `{p['event']}` em {p.get('url')} após o recarregamento"], CONFIRMADO,
                fazer="Nas tags que usam este evento, garantir um único disparo por pedido (o push repetido vem do site/plataforma).",
                nao_mexer="O push em si, se for gerado pela plataforma (não editável).", steps=[st], code="reload_repush")

    # --- 4. dados de e-commerce nos pushes ----------------------------------------------------------
    problemas_push: dict[tuple, list[dict]] = {}
    for p in evs:
        ev = p["event"]
        if ev not in ECOM:
            continue
        ec, obs = _ecom(p["params"])
        if obs == "legado":
            problemas_push.setdefault(("INFO", ev, p["dl_name"], "usa o formato Enhanced Ecommerce legado (UA)"), []).append(p)
            continue
        if obs and obs.startswith("fora_de_ecommerce"):
            problemas_push.setdefault(("ALERTA", ev, p["dl_name"], f"traz os dados em `{obs.split(':')[1]}`, não em "
                                       "`ecommerce`"), []).append(p)
        if obs == "sem_ecommerce":
            problemas_push.setdefault(("ALERTA", ev, p["dl_name"], "não tem objeto ecommerce nem items"), []).append(p)
            continue
        falta = []
        if ev != "refund" and _vazio(ec.get("items")):
            falta.append("items")
        if ev in PEDE_VALOR:
            falta += [k for k in ("value", "currency") if _vazio(ec.get(k))]
        if ev == "purchase" and _vazio(ec.get("transaction_id")):
            falta.append("transaction_id")
        if falta:
            sev = "ERRO" if ev == "purchase" else "ALERTA"
            problemas_push.setdefault((sev, ev, p["dl_name"], f"sem {', '.join(falta)}"), []).append(p)
    for (sev, ev, dl, problema), ps in problemas_push.items():
        gtm = dl == "dataLayer"
        add(sev, f"Push `{ev}` no `{dl}` {problema}",
            [f"push `{ev}` em {p.get('url')}: {json.dumps(_limpo(p.get('params')), ensure_ascii=False)[:240]}" for p in ps[:3]],
            CONFIRMADO,
            fazer=("Nas variáveis do GTM que leem este evento, usar o caminho onde o dado realmente está (ou calculá-lo) — "
                   "o push vem da plataforma e normalmente não é editável." if gtm else
                   "Este array é do gtag direto na página (integração nativa): ajustar na configuração da integração, "
                   "se ela permitir; senão, documentar a limitação."),
            nao_mexer="Os eventos de outras etapas, que estão no formato correto.",
            steps=[p["step"] for p in ps], code="push_ecommerce")

    # --- 5. pushes de e-commerce do GTM sem hit GA4 -------------------------------------------------
    sem_hit = []
    for p in evs:
        if p["dl_name"] == "dataLayer" and p["event"] in ECOM and not any(
                h["plat"] == "GA4" and h["name"] == p["event"] and JANELA_MATCH[0] <= h["ts"] - p["ts"] <= JANELA_MATCH[1]
                for h in hits):
            sem_hit.append(p)
    if sem_hit:
        add("ALERTA", "Pushes de e-commerce do dataLayer (GTM) sem hit GA4 do mesmo evento: "
            + ", ".join(dict.fromkeys(f"`{p['event']}`" for p in sem_hit)),
            [f"push `{p['event']}` em {p.get('url')} · nenhum hit GA4 `{p['event']}` até 6 s depois" for p in sem_hit],
            INCONCLUSIVO, steps=[p["step"] for p in sem_hit], code="push_sem_hit",
            confirmar="No GTM Preview, verificar se existe tag GA4 para esses eventos. Se o GA4 já recebe esses eventos "
                      "pela integração nativa, a ausência no GTM pode ser intencional.",
            nao_mexer="Não criar tags GA4 novas antes de confirmar: pode duplicar com a integração nativa.")

    # --- 6. eventos de funil com origem não identificada (fora compras) ------------------------------
    por_plat: dict[str, list[dict]] = {}
    for h in hits:
        if h["origem"] == NAO_ID and h["name"] not in SEM_ACAO_DE_ORIGEM and h["name"] not in CONVERSAO.get(h["plat"], ()):
            por_plat.setdefault(h["plat"], []).append(h)
    for plat, hs in por_plat.items():
        add("INFO", f"{plat}: {len(hs)} evento(s) de origem não identificada ("
            + ", ".join(dict.fromkeys(f"{h['name']} em {h['pagina']}" for h in hs)) + ")",
            [linha_hit(h) for h in hs], INCONCLUSIVO, plat=plat, steps=[h["step"] for h in hs], code="origem_desconhecida",
            confirmar=f"Com a extensão do {plat} aberta, refazer o fluxo e ver qual código dispara esses eventos "
                      "(GTM, integração nativa, app instalado ou configuração automática da plataforma).",
            nao_mexer="Nenhuma tag antes de identificar a origem.")

    # --- 7. GA4 recebendo hits de dentro de um iframe (dl diferente da página) -----------------------
    divergentes: dict[tuple, list[dict]] = {}
    for h in hits:
        if h["plat"] == "GA4" and h.get("dl") and h.get("page_url") and \
                h["dl"].split("?")[0].split("#")[0] != h["page_url"].split("?")[0].split("#")[0]:
            divergentes.setdefault((h["tag"], h["dl"].split("?")[0]), []).append(h)
    for (tag, dl), hs in divergentes.items():
        mesmos = [x for x in hits if x["plat"] == "GA4" and x["tag"] == tag and x not in hs
                  and any(x["name"] == h["name"] and x["pagina"] == h["pagina"] for h in hs)]
        ev = [linha_hit(h) + f" · dl={h['dl'][:90]}" for h in hs]
        ev += ["  ↳ na mesma página também saiu " + linha_hit(x) for x in mesmos[:4]]
        add("ALERTA", f"GA4 {tag} recebe {', '.join(dict.fromkeys(h['name'] for h in hs))} enviados de dentro de um "
            f"iframe ({dl[:60]}), com a URL do iframe como página", ev, CONFIRMADO, plat="GA4",
            fazer="Na tag Google/GA4 que roda dentro do iframe (GTM em sandbox no checkout), definir page_location com "
                  "a URL da página principal ou impedir o envio de page_view a partir do iframe.",
            nao_mexer="O GA4 da integração nativa, que envia a página correta, e as tags fora do checkout.",
            steps=[h["step"] for h in hs], code="dl_divergente")

    # --- 8. GA4 com nome de evento interno do GTM ---------------------------------------------------
    internos = [h for h in hits if h["plat"] == "GA4" and str(h["name"]).startswith("gtm.")]
    if internos:
        add("ALERTA", f"GA4 recebeu evento com nome interno do GTM: {', '.join(dict.fromkeys(h['name'] for h in internos))}",
            [linha_hit(h) for h in internos], CONFIRMADO, plat="GA4",
            fazer="No GTM, achar a tag de evento GA4 que usa {{Event}} como nome e dispara em Container Loaded/gtm.js; "
                  "trocar o nome por um fixo ou mudar o acionador.",
            nao_mexer="A tag de configuração do GA4 (Google tag).", steps=[h["step"] for h in internos],
            code="evento_gtm_interno")

    # --- 9. GA4: client_id / session_id -------------------------------------------------------------
    cids: dict[str, list[dict]] = {}
    for h in hits:
        if h["plat"] == "GA4" and h.get("cid"):
            cids.setdefault(h["cid"], []).append(h)
    if len(cids) > 1:
        add("ALERTA", f"Hits GA4 da mesma execução com {len(cids)} client_id diferentes",
            [f"cid {c}: {len(hs)} hits, primeiro em {hs[0]['acao']}" for c, hs in cids.items()], INCONCLUSIVO, plat="GA4",
            steps=[hs[0]["step"] for hs in cids.values()], code="cid_diferente",
            confirmar="Verificar se o cookie _ga é recriado (domínio diferente, iframe, consentimento) abrindo o "
                      "DevTools → Application → Cookies em cada etapa.",
            nao_mexer="As tags GA4 até saber a causa.")

    # --- 10. consentimento --------------------------------------------------------------------------
    if consent == "reject":
        concedido = [h for h in hits if (h.get("consent") or {}).get("analytics_storage") == "granted"
                     or (h.get("consent") or {}).get("ad_storage") == "granted"]
        if concedido:
            add("ERRO", "Hits com consentimento concedido (granted) depois de rejeitar o banner",
                [linha_hit(h) + f" · gcd={h.get('gcd')}" for h in concedido[:8]], CONFIRMADO,
                fazer="Revisar a integração do banner com o Consent Mode (o estado 'denied' não está sendo aplicado).",
                nao_mexer="As tags em si: o problema é o sinal de consentimento.", steps=[h["step"] for h in concedido],
                code="consent_ignorado")
        sem_cm = [h for h in hits if h["plat"] in ("Meta", "TikTok")]
        if sem_cm:
            add("ALERTA", "Meta/TikTok disparam mesmo com o consentimento rejeitado",
                [linha_hit(h) for h in sem_cm[:8]], CONFIRMADO,
                fazer="Condicionar o disparo dessas tags ao consentimento (no GTM ou na integração).",
                nao_mexer="As tags do Google, que respeitam o Consent Mode.", steps=[h["step"] for h in sem_cm],
                code="consent_ignorado")

    # --- 11. falhas de rede (só o que não foi bloqueado pelo teste) ----------------------------------
    falhas = [h for h in hits if h["envio"].startswith("falhou") or h["envio"].startswith("enviado com erro")]
    if falhas:
        add("ALERTA", f"{len(falhas)} hit(s) com falha de envio", [linha_hit(h) for h in falhas], CONFIRMADO,
            fazer="Verificar se o endpoint está bloqueado (adblock, CSP do site, domínio do sGTM fora do ar).",
            nao_mexer="As tags que enviaram normalmente.", steps=[h["step"] for h in falhas], code="hit_falhou")

    # --- 12. --gclid ---------------------------------------------------------------------------------
    tg = teste_gclid(hits, meta.get("gclid"))
    if tg:
        sem = [h for h in tg["conversoes"] if not h.get("gclaw")]
        if sem:
            add("ERRO", "Conversão do Google Ads sem gclaw depois de entrar com ?gclid", [linha_hit(h) for h in sem],
                CONFIRMADO, plat="Ads",
                fazer="Verificar o Conversion Linker no GTM e o consentimento de ad_storage (o cookie _gcl_aw não foi lido).",
                nao_mexer="A tag de conversão em si.", steps=[h["step"] for h in sem], code="gclid_conversao")
        resto = [h for h in tg["sem_gclaw"] if not eh_conversao_ads(h)]
        if resto:
            add("ALERTA", f"{len(resto)} de {tg['total']} hits do Google Ads sem gclaw após entrar com ?gclid",
                [linha_hit(h) for h in resto[:8]], INCONCLUSIVO, plat="Ads", steps=[h["step"] for h in resto],
                code="gclid_ausente",
                confirmar="Conferir se esses hits são de remarketing (que nem sempre levam gclaw) ou de conversão.",
                nao_mexer="As tags de conversão que levaram o gclaw.")

    # --- 13. contexto: o mesmo evento em dois arrays (GTM + integração nativa) -----------------------
    dois = {}
    for i, a in enumerate(evs):
        for b in evs[i + 1:]:
            if b["ts"] - a["ts"] > JANELA_DUP_MS:
                break
            if a["event"] == b["event"] and a["dl_name"] != b["dl_name"]:
                dois.setdefault(a["event"], (a["dl_name"], b["dl_name"], a["step"]))
    if dois:
        add("INFO", "Eventos empurrados em dois arrays ao mesmo tempo (GTM + gtag direto na página): "
            + ", ".join(f"`{e}`" for e in dois),
            [f"`{e}`: {x} e {y}" for e, (x, y, _) in dois.items()], CONFIRMADO,
            fazer="Nenhuma ação: é contexto para saber de onde cada hit vem (a origem de cada hit está na linha do tempo).",
            nao_mexer="A integração nativa: outras tags podem depender dela.",
            steps=[s for _, _, s in dois.values()], code="evento_2_origens")

    ordem = {"ERRO": 0, "ALERTA": 1, "INFO": 2}
    conf = {CONFIRMADO: 0, PROVAVEL: 1, INCONCLUSIVO: 2}
    achados.sort(key=lambda a: (conf[a["confianca"]], ordem[a["sev"]]))
    return achados


def _botao_do_clique(h: dict, hits: list[dict]) -> str | None:
    """Texto do botão cujo clique gerou o hit (pelo SubscribedButtonClick do Meta na mesma página)."""
    for x in hits:
        if x["plat"] == "Meta" and x["name"] == "SubscribedButtonClick" and x["page_url"] == h["page_url"] \
                and abs(x["ts"] - h["ts"]) <= 1500:
            txt = (x.get("params") or {}).get("buttonText")
            if txt:
                return " ".join(str(txt).split())[:60]
    acao = h.get("acao") or ""
    if acao.startswith("clique em “"):
        return acao.split("“", 1)[1].split("”", 1)[0]
    return None


def resumo_conversoes(hits: list[dict]) -> dict:
    """Por plataforma: conversões separadas por origem (nunca somadas), com pedido, ação e envio."""
    from .origin import LOJA, AUTO, NAO_ID
    out: dict[str, dict] = {}
    for h in hits:
        if h["name"] not in CONVERSAO.get(h["plat"], ()):
            continue
        d = out.setdefault(h["plat"], {LOJA: [], AUTO: [], NAO_ID: []})
        d[h["origem"]].append({"nome": h["name"], "tag": h["tag"], "pedido": h.get("transaction_id"),
                               "value": h.get("value"), "envio": h["envio"], "acao": h["acao"],
                               "regra": h.get("regra"), "req": h["req"], "forca": h.get("origem_forca")})
    return out
