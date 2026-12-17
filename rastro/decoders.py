"""Classificação e decodificação das requisições de tracking.

A classificação é feita pelo *formato* da requisição (caminho + parâmetros), não só pelo
domínio — assim pegamos também GTM server-side rodando em domínio próprio.
"""
from __future__ import annotations

import json
import re
from urllib.parse import parse_qsl, urlsplit

GOOGLE_HOSTS = (
    "google-analytics.com", "analytics.google.com", "googletagmanager.com",
    "google.com", "googleadservices.com", "doubleclick.net", "googlesyndication.com",
    "google.com.br",
)
META_HOSTS = ("facebook.com", "facebook.net")

# Outras ferramentas que vale a pena listar (só identificação, sem decodificar)
OUTROS = {
    "analytics.tiktok.com": "tiktok",
    "bat.bing.com": "bing",
    "clarity.ms": "clarity",
    "hotjar.com": "hotjar",
    "pinterest.com/v3": "pinterest",
    "ct.pinterest.com": "pinterest",
    "snap.licdn.com": "linkedin",
    "px.ads.linkedin.com": "linkedin",
}

# tipos que são "coleta" (podem ser bloqueados com --block-*-hits)
TIPOS_COLETA = {"ga4", "meta", "tiktok", "ads_conversion", "ads_ccm", "ads_remarketing", "other_collect"}


def _host_match(host: str, dominios) -> bool:
    return any(host == d or host.endswith("." + d) for d in dominios)


def _qs(texto: str) -> list[tuple[str, str]]:
    return parse_qsl(texto or "", keep_blank_values=True)


def classify(url: str, method: str = "GET") -> str | None:
    """Retorna o tipo da requisição de tracking, ou None se não for tracking."""
    p = urlsplit(url)
    host, path = p.hostname or "", p.path
    q = dict(_qs(p.query))

    if path.endswith("/gtm.js") and "id" in q:
        return "gtm_js"
    if path.endswith("/gtag/js") and "id" in q:
        return "gtag_js"
    # GA4 (oficial ou sGTM): /g/collect ou qualquer /collect com v=2 + tid G-
    if re.search(r"/g/collect$", path) or (path.endswith("/collect") and q.get("v") == "2" and q.get("tid", "").startswith("G-")):
        return "ga4"
    if path.endswith("/ccm/collect"):
        return "ads_ccm"
    if re.search(r"/pagead/(1p-)?conversion/", path) or "/pagead/conversion_async" in path:
        return "ads_conversion"
    if re.search(r"/pagead/(1p-)?viewthroughconversion/", path) or "/rmkt/collect" in path:
        return "ads_remarketing"
    # Meta: /tr ou /tr/ com id + ev (oficial ou via sGTM)
    if re.search(r"/tr/?$", path) and ("ev" in q or _host_match(host, META_HOSTS)):
        return "meta"
    if _host_match(host, META_HOSTS) and "/signals/config/" in path:
        return "meta_config"
    if _host_match(host, META_HOSTS) and path.endswith("fbevents.js"):
        return "meta_js"
    # TikTok: /api/v2/pixel = evento; /monitor = telemetria interna do SDK (ignora)
    if host == "analytics.tiktok.com":
        if "/monitor" in path:
            return None
        if "/api/v2/pixel" in path:
            return "tiktok"
    for chave, nome in OUTROS.items():
        if chave in url:
            # carregamento de biblioteca (.js) não é coleta: não bloquear
            return "other_js" if path.endswith(".js") else "other_collect"
    return None


def is_server_side(tipo: str, url: str) -> bool:
    """True se é um endpoint Google/Meta servido fora dos domínios oficiais (sGTM)."""
    host = urlsplit(url).hostname or ""
    if tipo in ("gtm_js", "gtag_js", "ga4", "ads_ccm", "ads_conversion", "ads_remarketing"):
        return not _host_match(host, GOOGLE_HOSTS)
    if tipo == "meta":
        return not _host_match(host, META_HOSTS)
    return False


# ----------------------------------------------------------------- GA4
def _decode_item(valor: str) -> dict:
    """pr1=idSKU~nmNome~pr10.5~qt1~k0cor~v0azul -> dict."""
    item, ks, vs = {}, {}, {}
    for tok in valor.split("~"):
        if len(tok) < 2:
            continue
        k, v = tok[:2], tok[2:]
        if re.fullmatch(r"k\d", k):
            ks[k[1]] = v
        elif re.fullmatch(r"v\d", k):
            vs[k[1]] = v
        else:
            item[k] = v
    for i, nome in ks.items():
        item[nome] = vs.get(i, "")
    # nomes legíveis
    mapa = {"id": "item_id", "nm": "item_name", "br": "item_brand", "ca": "item_category",
            "va": "item_variant", "pr": "price", "qt": "quantity", "cp": "coupon",
            "ds": "discount", "af": "affiliation", "lp": "index", "ln": "item_list_name",
            "li": "item_list_id"}
    return {mapa.get(k, k): v for k, v in item.items()}


def _gcs(valor: str) -> dict | None:
    # G1ab -> a = ad_storage, b = analytics_storage (1 = granted, 0 = denied)
    m = re.fullmatch(r"G1([01-])([01-])", valor or "")
    if not m:
        return None
    st = {"1": "granted", "0": "denied", "-": "unset"}
    return {"ad_storage": st[m.group(1)], "analytics_storage": st[m.group(2)]}


def decode_ga4(url: str, body: str | None) -> list[dict]:
    """Um request GA4 pode conter vários eventos (batch no corpo, um por linha)."""
    comum = _qs(urlsplit(url).query)
    linhas = [l for l in (body or "").split("\r\n") if l.strip()] if body else []
    if body and len(linhas) <= 1:
        linhas = [l for l in body.split("\n") if l.strip()]
    lotes = [_qs(l) for l in linhas] or [[]]
    eventos = []
    for extra in lotes:
        params = comum + extra
        ev = {"en": None, "tid": None, "cid": None, "dl": None, "gcs": None, "gcd": None,
              "params": {}, "items": [], "user": {}, "raw": {}}
        for k, v in params:
            ev["raw"][k] = v
            if k in ("en", "tid", "cid", "dl", "dt", "dr", "gcs", "gcd", "sid", "cu", "gtm", "_et", "uid"):
                ev[k] = v
            elif k.startswith("ep."):
                ev["params"][k[3:]] = v
            elif k.startswith("epn."):
                try:
                    ev["params"][k[4:]] = float(v)
                except ValueError:
                    ev["params"][k[4:]] = v
            elif k.startswith("up.") or k.startswith("upn."):
                ev["user"][k.split(".", 1)[1]] = v
            elif re.fullmatch(r"pr\d+", k):
                ev["items"].append(_decode_item(v))
        if ev.get("cu"):
            ev["params"].setdefault("currency", ev["cu"])
        ev["consent"] = _gcs(ev.get("gcs"))
        eventos.append(ev)
    return eventos


# ----------------------------------------------------------------- Meta
def _multipart(body: str) -> list[tuple[str, str]]:
    """Corpo multipart/form-data (o fbevents.js envia assim no POST)."""
    return re.findall(r'name="([^"]+)"\r?\n\r?\n(.*?)\r?\n--', body, flags=re.S)


def decode_meta(url: str, body: str | None) -> dict:
    params = _qs(urlsplit(url).query)
    if body and body.lstrip().startswith("--"):
        params += _multipart(body)
    elif body and "ev=" in body:
        params += _qs(body)
    out = {"ev": None, "id": None, "eid": None, "dl": None, "cd": {}, "ud": {}, "raw": {},
           "es": None, "est_source": None, "est_fired": None, "ss_otp": None}
    for k, v in params:
        out["raw"][k] = v
        # es=automatic: evento gerado pelo próprio Pixel (eventos automáticos / configuração sem código);
        # est_source: identificador da regra que gerou o evento; est_fired: regra acionada pelo clique
        if k in ("ev", "id", "eid", "dl", "rl", "it", "v", "r", "es", "est_source", "est_fired"):
            out[k] = v
        elif k == "ss_otp":
            try:
                out["ss_otp"] = json.loads(v)
            except ValueError:
                out["ss_otp"] = v
        else:
            m = re.fullmatch(r"(cd|ud)\[(.+?)\]", k)
            if m:
                val: object = v
                if v.startswith("[") or v.startswith("{"):
                    try:
                        val = json.loads(v)
                    except ValueError:
                        pass
                out[m.group(1)][m.group(2)] = val
    return out


# ----------------------------------------------------------------- Google Ads
def decode_ads(tipo: str, url: str, body: str | None) -> dict:
    p = urlsplit(url)
    params = _qs(p.query)
    if body and "=" in body and "\n" not in body:
        params += _qs(body)
    q = {}
    for k, v in params:
        q[k] = v
    m = re.search(r"(?:conversion|rmkt/collect)/(\d+)", p.path)
    data = {}
    # parâmetro data=event=purchase;value=10 (remarketing)
    for par in (q.get("data") or "").split(";"):
        if "=" in par:
            a, b = par.split("=", 1)
            data[a] = b
    return {
        "conversion_id": m.group(1) if m else q.get("tid") or None,
        "label": q.get("label"),
        "value": q.get("value"),
        "currency": q.get("currency_code") or q.get("currency"),
        "transaction_id": q.get("oid") or q.get("transaction_id"),
        "en": q.get("en") or data.get("event"),
        "gcs": q.get("gcs"),
        "consent": _gcs(q.get("gcs")),
        "data": data,
        "raw": q,
    }


# ----------------------------------------------------------------- scripts
def decode_script(tipo: str, url: str) -> dict:
    q = dict(_qs(urlsplit(url).query))
    return {
        "tag_id": q.get("id"),
        "dl_name": q.get("l") or "dataLayer",
        # cx=c indica gtag carregado PELO GTM (tag Google dentro do container);
        # sem cx = gtag instalado direto na página (ex.: integração nativa da plataforma)
        "loaded_by_gtm": q.get("cx") == "c",
    }


def decode(tipo: str, url: str, body: str | None) -> dict | list:
    if tipo == "ga4":
        return decode_ga4(url, body)
    if tipo == "meta":
        return decode_meta(url, body)
    if tipo in ("ads_conversion", "ads_ccm", "ads_remarketing"):
        return decode_ads(tipo, url, body)
    if tipo in ("gtm_js", "gtag_js"):
        return decode_script(tipo, url)
    if tipo == "tiktok":
        try:
            j = json.loads(body or "{}")
        except ValueError:
            j = {}
        insp = j.get("_inspection") if isinstance(j.get("_inspection"), dict) else {}
        return {"ev": j.get("event"), "id": j.get("context", {}).get("pixel", {}).get("code") or j.get("pixel_code"),
                "eid": j.get("event_id"), "properties": j.get("properties") or {},
                # trigger_source=pixel_self: evento gerado pelo próprio pixel do TikTok (automático)
                "trigger_source": insp.get("trigger_source")}
    if tipo == "meta_config":
        m = re.search(r"/signals/config/(\d+)", url)
        return {"pixel_id": m.group(1) if m else None}
    return {"raw": dict(_qs(urlsplit(url).query))}


# ----------------------------------------------------------------- espelhos
def mark_mirrors(requests: list[dict]) -> None:
    """Marca hits "espelho": a mesma ocorrência enviada para mais de um host pelo próprio
    Google (ex.: GA4 em analytics.google.com + www.google.com/g/collect + stats.g.doubleclick,
    Ads em viewthroughconversion + rmkt/collect). Não são duplicidades de implementação,
    então ficam fora da contagem/checagem de duplicados.
    """
    vistos: dict[tuple, int] = {}
    for i, r in enumerate(requests):
        r.pop("mirror_of", None)
        chave = None
        q = dict(_qs(urlsplit(r["url"]).query))
        if r["type"] == "ga4":
            evs = r.get("decoded") or []
            if all(not e.get("en") for e in evs):
                r["mirror_of"] = "signals"   # stats.g.doubleclick.net (Google Signals), sem evento
                continue
            chave = ("ga4", q.get("tid"), q.get("cid"), q.get("_p"), q.get("_s"),
                     tuple(e.get("en") for e in evs))
        elif r["type"] == "ads_ccm":
            d = r.get("decoded") or {}
            chave = ("ccm", q.get("tid"), q.get("rnd"), d.get("en"))
        elif r["type"] in ("ads_remarketing", "ads_conversion"):
            d = r.get("decoded") or {}
            chave = (r["type"], d.get("conversion_id"), q.get("random"), d.get("en"), d.get("label"))
        if chave is None:
            continue
        if chave in vistos:
            r["mirror_of"] = vistos[chave]
        else:
            vistos[chave] = i


# ----------------------------------------------------------------- campos de resumo por hit
def enrich(requests: list[dict]) -> None:
    """Acrescenta a cada requisição campos fáceis de ler:
    - resultado: "HTTP 204" | "bloqueado" | "falhou: <motivo>" | "sem resposta" (coleta) — None p/ scripts
    - ga4_cid / ga4_sid (hits GA4): client_id e session_id enviados
    - gclaw (hits Google Ads): valor do parâmetro gclaw (gclid gravado pelo gtag), se houver
    """
    for r in requests:
        st = r.get("status")
        if r.get("blocked"):
            r["resultado"] = "bloqueado"
        elif isinstance(st, int):
            r["resultado"] = f"HTTP {st}"
        elif isinstance(st, str) and st:
            r["resultado"] = st if st.startswith("falhou") else st.replace("failed:", "falhou:", 1)
        elif r["type"] in TIPOS_COLETA:
            r["resultado"] = "sem resposta"
        else:
            r["resultado"] = None
        if r["type"] == "ga4":
            evs = r.get("decoded") or []
            r["ga4_cid"] = next((e.get("cid") for e in evs if e.get("cid")), None)
            r["ga4_sid"] = next((e.get("sid") for e in evs if e.get("sid")), None)
        if r["type"] in ("ads_conversion", "ads_ccm", "ads_remarketing"):
            q = dict(_qs(urlsplit(r["url"]).query))
            if r.get("body") and "=" in (r.get("body") or "") and "\n" not in r["body"]:
                q.update(dict(_qs(r["body"])))
            r["gclaw"] = q.get("gclaw") or None
    # o Google manda o gclaw só na cópia google.com (rmkt/collect); o viewthroughconversion não leva.
    # Para o evento lógico contar como "com gclaw", basta uma das cópias ter.
    for r in requests:
        m = r.get("mirror_of")
        if isinstance(m, int) and r.get("gclaw") and not requests[m].get("gclaw"):
            requests[m]["gclaw"] = r["gclaw"]
            requests[m]["gclaw_via_copia"] = r["host"]


def redecode(requests: list[dict]) -> None:
    """Decodifica de novo a partir da URL e do corpo gravados.

    Execuções antigas foram salvas com decodificadores anteriores; refazer a decodificação faz
    os campos novos (ex.: marcadores de evento automático) valerem também para elas.
    """
    for r in requests:
        if r.get("type") in TIPOS_COLETA or r.get("type") in ("gtm_js", "gtag_js", "meta_config"):
            body = r.get("body")
            if body and body.endswith("...[truncado]"):
                continue   # corpo cortado na gravação: mantém a decodificação original
            try:
                r["decoded"] = decode(r["type"], r["url"], body)
            except Exception:   # noqa: BLE001 — nunca derrubar o relatório por um hit malformado
                pass
