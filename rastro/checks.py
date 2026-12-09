"""Marcações automáticas de problemas.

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
                                consent=e.get("consent"), gcd=e.get("gcd")))
        elif r["type"] == "meta":
            cd = d.get("cd") or {}
            out.append(dict(base, name=d.get("ev"), tag=d.get("id"), params=cd, eid=d.get("eid"),
                            items=cd.get("content_ids") or cd.get("contents") or [],
                            value=cd.get("value"), currency=cd.get("currency"),
                            transaction_id=cd.get("order_id")))
        elif r["type"] == "tiktok":
            out.append(dict(base, name=d.get("ev"), tag=d.get("id"), params=d.get("properties") or {},
                            eid=d.get("eid"), items=[], value=None, currency=None, transaction_id=None))
        else:
            # Ads: ID sempre no formato AW-123 (remarketing usa só o número)
            tag = d.get("conversion_id") or ""
            tag = (tag if str(tag).startswith("AW-") else f"AW-{tag}") if tag else "(sem ID)"
            out.append(dict(base, name=d.get("en") or d.get("label"), tag=tag,
                            params=d.get("raw") or {}, items=[], value=d.get("value"),
                            currency=d.get("currency"), transaction_id=d.get("transaction_id"),
                            consent=d.get("consent")))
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
            "hits": [f"{h['plat']} {h['name']} → {h['tag']}" for h in hits if h["step"] == st and h["name"] in alvos],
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


def run(rec, cfg: dict, consent: str, meta: dict | None = None) -> list[dict]:
    probs: list[dict] = []

    def add(sev, step, msg, codigo):
        if msg and msg[0].isalpha():
            msg = msg[0].upper() + msg[1:]   # "push `x`…" -> "Push `x`…" (português correto na interface)
        probs.append({"sev": sev, "step": step, "msg": msg, "code": codigo})

    evs = eventos_dl(rec.pushes)
    hits = hits_logicos(rec.requests)
    if getattr(rec, "consent_note", None):
        consent = "none"   # banner não encontrado: não dá para cobrar o comportamento pós-rejeição

    # --- 1. tags esperadas
    carregados = {(r.get("decoded") or {}).get("tag_id") for r in rec.requests if r["type"] == "gtm_js"}
    for gtm in cfg.get("expected", {}).get("gtm") or []:
        if gtm not in carregados:
            add("ERRO", "-", f"container esperado {gtm} não carregou (gtm.js não requisitado)", "gtm_ausente")
    for gtm in sorted(x for x in carregados if x and x not in (cfg.get("expected", {}).get("gtm") or [])):
        if cfg.get("expected", {}).get("gtm"):
            add("ALERTA", "-", f"container GTM não esperado carregado: {gtm}", "gtm_extra")

    # --- 2. push sem hit / hit sem push
    for p in evs:
        if not p.get("is_top", True) and p["event"] in ("page_view",):
            continue
        perto = [h for h in hits if h["step"] == p["step"]
                 and JANELA_MATCH[0] <= h["ts"] - p["ts"] <= JANELA_MATCH[1] and casa(h, p["event"])]
        plats = sorted({h["plat"] for h in perto})
        p["matched"] = plats
        if p["event"] in ECOM and "GA4" not in plats:
            add("ALERTA", p["step"], f"push `{p['event']}` ({p['dl_name']}) sem hit GA4 correspondente"
                + (f" (disparou: {', '.join(plats)})" if plats else ""), "push_sem_hit")
        elif not plats:
            add("INFO", p["step"], f"push `{p['event']}` ({p['dl_name']}) não gerou nenhum hit", "push_sem_hit")

    for h in hits:
        if h["name"] in AUTO_HITS:
            continue
        nomes = {h["name"]}
        if h["plat"] in ("Meta", "TikTok"):
            mapa = META if h["plat"] == "Meta" else TIKTOK
            nomes |= {k for k, v in mapa.items() if v == h["name"]}
        tem = any(p["step"] == h["step"] and JANELA_MATCH[0] <= h["ts"] - p["ts"] <= JANELA_MATCH[1]
                  and (p["event"] in nomes or casa(h, p["event"])) for p in evs)
        if str(h["name"]).startswith("gtm."):
            add("ALERTA", h["step"], f"{h['plat']} {h['tag']} recebeu evento `{h['name']}` — nome interno do GTM "
                "(tag usando {{Event}} com acionador amplo?)", "evento_gtm_interno")
        elif not tem:
            add("INFO", h["step"], f"hit {h['plat']} `{h['name']}` ({h['tag']}) sem push correspondente no dataLayer "
                "(evento automático/da tag ou disparado por outra lógica)", "hit_sem_push")

    # --- 3. duplicidades
    # 3a. mesmo push repetido no mesmo dataLayer
    for i, a in enumerate(evs):
        for b in evs[i + 1:]:
            if b["ts"] - a["ts"] > JANELA_DUP_MS:
                break
            if a["dl_name"] == b["dl_name"] and a["event"] == b["event"] and \
                    _limpo(a.get("data")) == _limpo(b.get("data")):
                add("ALERTA", b["step"], f"push `{b['event']}` duplicado no {b['dl_name']} "
                    f"({(b['ts'] - a['ts']) / 1000:.1f}s de intervalo)", "push_duplicado")

    # 3b. mesmo evento em dataLayers diferentes (GTM + integração nativa)
    vistos = set()
    for i, a in enumerate(evs):
        for b in evs[i + 1:]:
            if b["ts"] - a["ts"] > JANELA_DUP_MS:
                break
            if a["event"] == b["event"] and a["dl_name"] != b["dl_name"] and (a["step"], a["event"]) not in vistos:
                vistos.add((a["step"], a["event"]))
                add("INFO", a["step"], f"`{a['event']}` empurrado em 2 dataLayers ({a['dl_name']} + {b['dl_name']}) "
                    "— origens diferentes (ex.: GTM + integração nativa); conferir se ambas têm tags", "evento_2_origens")

    # 3c. hits duplicados (mesma plataforma, ID, evento e parâmetros, em curto intervalo)
    def chave_hit(h):
        return (h["plat"], h["tag"], h["name"],
                json.dumps(_limpo(h["params"]), sort_keys=True, default=str),
                json.dumps(h["items"], sort_keys=True, default=str))
    for i, a in enumerate(hits):
        if a["name"] in ("scroll", "user_engagement", None):
            continue
        for b in hits[i + 1:]:
            if b["ts"] - a["ts"] > JANELA_DUP_MS:
                break
            if chave_hit(a) == chave_hit(b):
                extra = ""
                if a["plat"] == "Meta":
                    extra = " (mesmo eid)" if a.get("eid") == b.get("eid") and a.get("eid") else " (eids diferentes)"
                if a.get("dl") and b.get("dl") and a["dl"] != b["dl"]:
                    extra += f" — dl diferentes: {a['dl'][:60]} | {b['dl'][:60]}"
                add("ERRO" if a["name"] in ECOM | {"Purchase", "AddToCart"} else "ALERTA", b["step"],
                    f"hit {b['plat']} `{b['name']}` duplicado para {b['tag']}{extra}", "hit_duplicado")
                break

    # --- 4. validação de e-commerce nos pushes
    for p in evs:
        ev = p["event"]
        if ev not in ECOM:
            continue
        ec, obs = _ecom(p["params"])
        quem = f"push `{ev}` ({p['dl_name']})"
        if obs == "legado":
            add("INFO", p["step"], f"{quem} usa formato Enhanced Ecommerce legado (UA)", "ecom_legado")
            continue
        if obs and obs.startswith("fora_de_ecommerce"):
            add("ALERTA", p["step"], f"{quem}: dados em `{obs.split(':')[1]}` e não em `ecommerce` "
                "(variáveis/GA4 tag lendo ecommerce.* não vão achar)", "ecom_fora")
        if obs == "sem_ecommerce":
            add("ALERTA", p["step"], f"{quem} sem objeto ecommerce/items", "ecom_ausente")
            continue
        if ev != "refund" and _vazio(ec.get("items")):
            add("ERRO" if ev == "purchase" else "ALERTA", p["step"], f"{quem} com items vazio/ausente", "items_vazio")
        if ev in PEDE_VALOR:
            falta = [k for k in ("value", "currency") if _vazio(ec.get(k))]
            if falta:
                add("ERRO" if ev == "purchase" else "ALERTA", p["step"], f"{quem} sem {' e '.join(falta)}", "valor_ausente")
        if ev == "purchase" and _vazio(ec.get("transaction_id")):
            add("ERRO", p["step"], f"{quem} sem transaction_id", "purchase_sem_tid")

    # --- 5. validação de e-commerce nos hits
    for h in hits:
        nome, quem = h["name"], f"hit {h['plat']} `{h['name']}` ({h['tag']})"
        if h["plat"] == "GA4" and nome in ECOM:
            if nome != "refund" and not h["items"]:
                add("ERRO" if nome == "purchase" else "ALERTA", h["step"], f"{quem} sem items (pr1...)", "hit_items_vazio")
            if nome in PEDE_VALOR:
                falta = [k for k in ("value", "currency") if _vazio(h.get(k))]
                if falta:
                    add("ERRO" if nome == "purchase" else "ALERTA", h["step"], f"{quem} sem {' e '.join(falta)}", "hit_valor_ausente")
            if nome == "purchase" and _vazio(h.get("transaction_id")):
                add("ERRO", h["step"], f"{quem} sem transaction_id", "hit_purchase_sem_tid")
        if h["plat"] == "Meta" and nome in META_PEDE_VALOR:
            falta = [k for k in ("value", "currency") if _vazio(h.get(k))]
            if falta:
                add("ERRO" if nome == "Purchase" else "ALERTA", h["step"], f"{quem} sem {' e '.join(falta)}", "hit_valor_ausente")
            if nome in ("Purchase", "AddToCart", "ViewContent") and _vazio(h["params"].get("content_ids")) \
                    and _vazio(h["params"].get("contents")):
                add("ALERTA", h["step"], f"{quem} sem content_ids/contents", "meta_sem_ids")
        if h["plat"] == "Ads" and h["type"] == "ads_conversion":
            if _vazio(h.get("value")):
                add("ALERTA", h["step"], f"conversão Ads {h['tag']} ({h['params'].get('label')}) sem value", "ads_sem_valor")
            if _vazio(h.get("transaction_id")):
                add("ALERTA", h["step"], f"conversão Ads {h['tag']} ({h['params'].get('label')}) sem transaction_id (oid)", "ads_sem_tid")

    # --- 5b. purchase com valores diferentes entre plataformas (ex.: com/sem desconto, frete)
    compras = [h for h in hits if h["name"] in ("purchase", "Purchase", "conversion", "CompletePayment")
               and h.get("value") not in (None, "")]
    valores: dict[str, set] = {}
    for h in compras:
        try:
            v = round(float(h["value"]), 2)
        except (TypeError, ValueError):
            continue
        valores.setdefault(str(h.get("transaction_id") or "-"), set()).add((h["plat"], v))
    for tid, pares in valores.items():
        if len({v for _, v in pares}) > 1:
            det = ", ".join(f"{p}={v:g}" for p, v in sorted(pares))
            add("ALERTA", "-", f"purchase {tid} com value diferente entre plataformas: {det} "
                "(conferir desconto/frete no valor de cada tag)", "purchase_valor_divergente")

    # --- 6. hits vindos de iframe / dl diferente da página
    for h in hits:
        if h["plat"] == "GA4" and h.get("dl") and h.get("page_url") and \
                h["dl"].split("?")[0].split("#")[0] != h["page_url"].split("?")[0].split("#")[0]:
            add("ALERTA", h["step"], f"hit GA4 `{h['name']}` com dl diferente da página: {h['dl'][:90]} "
                "(tag rodando em iframe/URL errada — infla page_view/sessões)", "dl_divergente")

    # --- 7. consentimento
    for h in hits:
        c = h.get("consent") or {}
        if consent == "reject" and (c.get("analytics_storage") == "granted" or c.get("ad_storage") == "granted"):
            add("ERRO", h["step"], f"hit {h['plat']} `{h['name']}` com consentimento GRANTED após rejeitar ({h.get('gcd') or ''})",
                "consent_ignorado")
        if consent == "reject" and h["plat"] in ("Meta", "TikTok"):
            add("ALERTA", h["step"], f"hit {h['plat']} `{h['name']}` disparou mesmo com consentimento rejeitado",
                "consent_ignorado")

    # --- 8. falhas de rede
    for h in hits:
        res = h.get("resultado") or ""
        if res.startswith("falhou"):
            add("ALERTA", h["step"], f"hit {h['plat']} `{h['name']}` {res}", "hit_falhou")
        elif res.startswith("HTTP ") and int(res[5:]) >= 400:
            add("ALERTA", h["step"], f"hit {h['plat']} `{h['name']}` retornou {res}", "hit_http_erro")
        elif res == "sem resposta":
            add("INFO", h["step"], f"hit {h['plat']} `{h['name']}` sem resposta registrada "
                "(página saiu antes de responder ou beacon sem retorno)", "hit_sem_resposta")

    # --- 10. --reload-test: add_to_cart / purchase disparando de novo ao recarregar
    for t in teste_reload(rec, evs, hits):
        disparou = t["pushes"] + t["hits"]
        if disparou:
            sev = "ERRO" if t["alvo"] == "purchase" else "ALERTA"
            efeito = "duplica receita/conversões" if t["alvo"] == "purchase" else "infla add_to_cart"
            add(sev, t["step"], f"`{t['alvo']}` disparou DE NOVO ao recarregar a página ({efeito}): "
                + ", ".join(disparou), "reload_redispara")

    # --- 11. --gclid: gclaw nos hits do Google Ads
    tg = teste_gclid(hits, (meta or {}).get("gclid"))
    if tg:
        if not tg["total"]:
            add("INFO", "-", "teste de gclid: nenhum hit do Google Ads na execução", "gclid_sem_ads")
        for h in tg["conversoes"]:
            if not h.get("gclaw"):
                add("ERRO", h["step"], f"conversão Ads `{h['name']}` ({h['tag']}) SEM gclaw — atribuição do clique "
                    "perdida (cookie _gcl_aw não gravado/lido: consentimento, Conversion Linker ou domínio)", "gclid_conversao")
        resto = [h for h in tg["sem_gclaw"] if not eh_conversao_ads(h)]
        if resto:
            add("ALERTA", ", ".join(dict.fromkeys(h["step"] for h in resto)),
                f"{len(resto)} de {tg['total']} hits do Google Ads sem gclaw após entrar com ?gclid="
                f"{tg['gclid']}: " + ", ".join(dict.fromkeys(f"{h['name']}" for h in resto)), "gclid_ausente")
        if tg["com_gclaw"] and tg["valor_ok"] < tg["com_gclaw"]:
            add("INFO", "-", f"{tg['com_gclaw'] - tg['valor_ok']} hits Ads com gclaw diferente do gclid de entrada "
                "(cookie _gcl_aw antigo ou de outro clique)", "gclid_valor")

    # --- 9. GA4: client_id (cid) / session_id (sid)
    cids: dict[str, dict] = {}
    for h in hits:
        if h["plat"] == "GA4" and h.get("cid"):
            c = cids.setdefault(h["cid"], {"steps": [], "tags": set(), "sids": set()})
            c["steps"].append(h["step"])
            c["tags"].add(h["tag"])
            if h.get("sid"):
                c["sids"].add(h["sid"])
    if len(cids) > 1:
        det = "; ".join(f"{cid} ({', '.join(sorted(c['tags']))}) em {', '.join(dict.fromkeys(c['steps']))}"
                        for cid, c in cids.items())
        add("ALERTA", "-", f"hits GA4 da mesma execução com {len(cids)} cids diferentes — usuário quebrado "
            f"(cookie _ga diferente: iframe/domínio, gtag duplicado ou cookie recriado): {det}", "cid_diferente")
    for cid, c in cids.items():
        if len(c["sids"]) > 1:
            add("INFO", "-", f"cid {cid} com {len(c['sids'])} sessões (sid) na mesma execução: "
                f"{', '.join(sorted(c['sids']))} — nova sessão no meio do fluxo?", "sid_diferente")

    return probs
