"""Linha do tempo unificada: etapas + navegações + pushes + hits, ordenados por tempo.

Cada push recebe a lista de hits disparados logo depois dele (até o próximo push
na mesma página, limitado a JANELA_MS) — útil para ver "o que esse evento disparou".
"""
from __future__ import annotations

JANELA_MS = 3000
NAO_COLETA = ("gtm_js", "gtag_js", "meta_js", "meta_config", "other_js")


def resumo_hit(h: dict) -> list[dict]:
    """Versão curta de um hit para a linha do tempo (GA4 pode ter vários eventos por hit)."""
    d = h.get("decoded") or {}
    base = {"type": h["type"], "host": h["host"], "server_side": h["server_side"],
            "blocked": h.get("blocked", False), "ts": h["ts"]}
    if "mirror_of" in h:
        base["mirror_of"] = h["mirror_of"]
    if h["type"] == "ga4":
        return [dict(base, name=e.get("en"), tag_id=e.get("tid"),
                     n_items=len(e.get("items") or []),
                     value=(e.get("params") or {}).get("value"),
                     currency=(e.get("params") or {}).get("currency"),
                     transaction_id=(e.get("params") or {}).get("transaction_id")) for e in d]
    if h["type"] == "tiktok":
        return [dict(base, name=d.get("ev"), tag_id=d.get("id"), eid=d.get("eid"))]
    if h["type"] == "meta":
        cd = d.get("cd") or {}
        return [dict(base, name=d.get("ev"), tag_id=d.get("id"), eid=d.get("eid"),
                     value=cd.get("value"), currency=cd.get("currency"))]
    if h["type"].startswith("ads_"):
        return [dict(base, name=d.get("en") or d.get("label") or h["type"], tag_id=d.get("conversion_id"),
                     value=d.get("value"), currency=d.get("currency"), transaction_id=d.get("transaction_id"))]
    if h["type"] in ("gtm_js", "gtag_js"):
        return [dict(base, name="load", tag_id=d.get("tag_id"), loaded_by_gtm=d.get("loaded_by_gtm"))]
    return [dict(base, name=h["type"])]


def build(rec) -> list[dict]:
    itens: list[dict] = []
    for s in rec.steps:
        itens.append(dict(s))
    for n in rec.navs:
        itens.append(dict(n))
    for a in getattr(rec, "acoes", []):
        itens.append(dict(a))
    for p in rec.pushes:
        itens.append({k: p.get(k) for k in ("kind", "ts", "step", "dl_name", "origin", "event", "url",
                                            "frame_url", "is_top", "gtag", "data")})
    for s in itens:
        if s["kind"] == "step" and "url_after" not in s:
            s["url_after"] = None
    hits = []
    for i, h in enumerate(rec.requests):
        for r in resumo_hit(h):
            r.update(kind="hit", step=h["step"], req_index=i, page_url=h.get("page_url"))
            hits.append(r)
    itens.extend(hits)
    ordem = {"step": 0, "acao": 1, "navigation": 2, "push": 3, "hit": 4}
    itens.sort(key=lambda x: (x["ts"], ordem.get(x["kind"], 9)))

    # hits disparados depois de cada push (antes do próximo push)
    pushes = [x for x in itens if x["kind"] == "push" and x.get("origin") == "push"]
    for i, p in enumerate(pushes):
        fim = p["ts"] + JANELA_MS
        if i + 1 < len(pushes):
            fim = min(fim, max(pushes[i + 1]["ts"], p["ts"] + 300))
        p["hits_after"] = [f'{h["type"]}:{h.get("name")}' for h in hits
                           if p["ts"] <= h["ts"] <= fim and "mirror_of" not in h and h["type"] not in NAO_COLETA]

    t0 = itens[0]["ts"] if itens else 0
    for x in itens:
        x["t"] = round((x["ts"] - t0) / 1000, 3)
    return itens
