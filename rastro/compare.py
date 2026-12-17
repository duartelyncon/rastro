"""Comparação entre duas execuções (ex.: antes e depois de publicar uma correção no GTM).

Lista o que apareceu, sumiu ou mudou em: tags carregadas, eventos do dataLayer, hits por plataforma
e problemas detectados. Lê só os JSONs de output (não abre navegador).
"""
from __future__ import annotations

import json
import re
from collections import OrderedDict
from pathlib import Path

from . import checks, decoders
from .capture import Recorder
from .ai_export import _caminhos, _payload

IGNORAR_CAMINHO = checks.VOLATEIS | {"transaction_id", "id", "time"}


# ----------------------------------------------------------------- carga
def carregar(pasta: Path):
    """Reconstrói o Recorder de uma execução a partir de events.json + requests.json."""
    pasta = Path(pasta)
    ev = json.loads((pasta / "events.json").read_text(encoding="utf-8"))
    rec = Recorder(pasta)
    rec.requests = json.loads((pasta / "requests.json").read_text(encoding="utf-8"))
    for x in ev["timeline"]:
        if x["kind"] == "push":
            rec.pushes.append(x)
        elif x["kind"] == "step":
            rec.steps.append(x)
        elif x["kind"] == "acao":
            rec.acoes.append(x)
        elif x["kind"] == "navigation":
            rec.navs.append(x)
    rec.consent_note = ev["meta"].get("consent_note")
    decoders.redecode(rec.requests)   # decodificadores atuais também nas execuções antigas
    decoders.mark_mirrors(rec.requests)
    decoders.enrich(rec.requests)   # execuções antigas não têm resultado/cid
    return rec, ev["meta"]


# ----------------------------------------------------------------- resumos comparáveis
def _num(v):
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return v


def resumo(rec, meta: dict, usar_etapa: bool) -> dict:
    evs = checks.eventos_dl(rec.pushes)
    hits = checks.hits_logicos(rec.requests)
    etapa = (lambda st: st) if usar_etapa else (lambda st: "*")

    dl: "OrderedDict[tuple, dict]" = OrderedDict()
    for p in evs:
        k = (etapa(p["step"]), p["dl_name"], p["event"])
        d = dl.setdefault(k, {"n": 0, "caminhos": set(), "value": set(), "items": set()})
        d["n"] += 1
        d["caminhos"] |= {c for c in _caminhos(_payload(p) or {})
                          if c.split(".")[-1].replace("[]", "") not in IGNORAR_CAMINHO}
        ec, _ = checks._ecom(p.get("params") or {})
        if ec:
            d["value"].add(_num(ec.get("value")))
            if isinstance(ec.get("items"), list):
                d["items"].add(len(ec["items"]))

    hs: "OrderedDict[tuple, dict]" = OrderedDict()
    for h in hits:
        if h["name"] in (None, "timing_complete", "gtag.config"):
            continue
        k = (etapa(h["step"]), h["plat"], h["tag"], h["name"])
        d = hs.setdefault(k, {"n": 0, "params": set(), "value": set(), "currency": set(), "items": set(),
                              "gclaw": set()})
        d["n"] += 1
        prm = h.get("params") or {}
        if h["plat"] == "Ads":   # Ads manda dezenas de parâmetros técnicos que variam sozinhos
            prm = {p: v for p, v in prm.items() if p in ("label", "value", "currency_code", "oid", "en")
                   or p.startswith("ep.") or p.startswith("epn.")}
        d["params"] |= {p for p in prm if p not in IGNORAR_CAMINHO}
        if h.get("value") not in (None, ""):
            d["value"].add(_num(h["value"]))
        if h.get("currency"):
            d["currency"].add(h["currency"])
        if h["plat"] == "GA4":
            d["items"].add(len(h["items"]))
        if h["plat"] == "Ads":
            d["gclaw"].add(bool(h.get("gclaw")))

    tags = set()
    for r in rec.requests:
        if r["type"] in ("gtm_js", "gtag_js"):
            d = r.get("decoded") or {}
            via = "GTM" if d.get("loaded_by_gtm") else "direto"
            tags.add(f"{'GTM' if r['type'] == 'gtm_js' else 'gtag'} {d.get('tag_id')} → {d.get('dl_name')}"
                     + ("" if r["type"] == "gtm_js" else f" ({via})"))

    probs = OrderedDict()
    for p in checks.run(rec, {"name": meta.get("client"), "expected": {}}, meta.get("consent", "none"), meta):
        # números longos (pedido, cid, tempo) mudam a cada execução: normaliza para comparar
        # a confiança entra na chave: provável → confirmado também é mudança de diagnóstico
        probs[(f'{p["sev"]} · {p["confianca"]}', re.sub(r"\d{4,}(\.\d+)?", "#", p["msg"]))] = p["step"]
    return {"dl": dl, "hits": hs, "tags": tags, "probs": probs,
            "steps": list(dict.fromkeys(s["step"] for s in rec.steps))}


# ----------------------------------------------------------------- diff
def _diff_conj(nome: str, a: set, b: set) -> list[str]:
    out = []
    if a - b:
        out.append(f"−{nome}: " + ", ".join(sorted(map(str, a - b))))
    if b - a:
        out.append(f"+{nome}: " + ", ".join(sorted(map(str, b - a))))
    return out


def _item(k) -> dict:
    etapa, *resto = k
    return {"etapa": None if etapa == "*" else etapa, "partes": [str(x) for x in resto]}


def _diff_secao(A: dict, B: dict, campos: list[tuple[str, str]]) -> dict:
    out = {"novos": [], "sumiu": [], "mudou": []}
    for k in B:
        if k not in A:
            out["novos"].append(dict(_item(k), n=B[k]["n"]))
    for k in A:
        if k not in B:
            out["sumiu"].append(dict(_item(k), n=A[k]["n"]))
            continue
        det = []
        if A[k]["n"] != B[k]["n"]:
            det.append(f"{A[k]['n']}× → {B[k]['n']}×")
        for campo, rotulo in campos:
            if campo in ("caminhos", "params"):
                det += _diff_conj(rotulo, A[k][campo], B[k][campo])
            elif A[k][campo] != B[k][campo]:
                det.append(f"{rotulo} {', '.join(sorted(map(str, A[k][campo]))) or '–'} → "
                           f"{', '.join(sorted(map(str, B[k][campo]))) or '–'}")
        if det:
            out["mudou"].append(dict(_item(k), det=det))
    return out


def comparar_dados(pasta_a: Path, pasta_b: Path) -> dict:
    """Diferenças entre A (antes) e B (depois) em formato estruturado (usado pelo painel e pelo .md)."""
    rec_a, meta_a = carregar(pasta_a)
    rec_b, meta_b = carregar(pasta_b)
    st_a = list(dict.fromkeys(s["step"] for s in rec_a.steps))
    st_b = list(dict.fromkeys(s["step"] for s in rec_b.steps))
    comuns = set(st_a) & set(st_b)
    # mesmo fluxo (etapas em comum) -> compara por etapa; senão (ex.: manual) compara a execução inteira
    usar_etapa = len(comuns) >= max(1, min(len(st_a), len(st_b)) // 2)
    A, B = resumo(rec_a, meta_a, usar_etapa), resumo(rec_b, meta_b, usar_etapa)

    def info(m, p):
        p = Path(p)
        return {"pasta": f"{p.parent.name}/{p.name}", "client": m.get("client"), "client_display": m.get("client_display") or m.get("client"), "started": m.get("started"),
                "mode": m.get("mode"), "consent": m.get("consent"), "block": m.get("block"), "outcome": m.get("outcome")}

    return {
        "a": info(meta_a, pasta_a), "b": info(meta_b, pasta_b), "por_etapa": usar_etapa,
        "etapas_so_a": [s for s in st_a if s not in comuns], "etapas_so_b": [s for s in st_b if s not in comuns],
        "tags": {"novas": sorted(B["tags"] - A["tags"]), "sumiram": sorted(A["tags"] - B["tags"])},
        "dl": _diff_secao(A["dl"], B["dl"], [("caminhos", "chaves"), ("value", "value"), ("items", "nº items")]),
        "hits": _diff_secao(A["hits"], B["hits"], [("params", "params"), ("value", "value"), ("currency", "currency"),
                                                     ("items", "nº items"), ("gclaw", "com gclaw")]),
        "problemas": {
            "resolvidos": [{"sev": s, "msg": m} for s, m in A["probs"] if (s, m) not in B["probs"]],
            "novos": [{"sev": s, "msg": m} for s, m in B["probs"] if (s, m) not in A["probs"]],
            "continuam": [{"sev": s, "msg": m} for s, m in B["probs"] if (s, m) in A["probs"]],
        },
    }


def _fmt_item(i: dict) -> str:
    nome = " · ".join(i["partes"])
    return f"[{i['etapa']}] {nome}" if i["etapa"] else nome


def para_markdown(d: dict) -> str:
    def desc(x):
        return (f"`{x['pasta']}` · {x['started']} · modo {x['mode']} · consent={x['consent']} · "
                f"bloqueio={x['block']} · resultado: {x['outcome']}")

    L = ["# Comparação de execuções", f"- **A (antes):** {desc(d['a'])}", f"- **B (depois):** {desc(d['b'])}",
         f"- Comparação {'por etapa' if d['por_etapa'] else 'da execução inteira (etapas diferentes entre A e B)'}. "
         "🟢 = só em B · 🔴 = só em A · 🟡 = existe nos dois mas mudou. "
         "transaction_id, eventID, cid e horários são ignorados (mudam sempre).", ""]
    if d["por_etapa"] and (d["etapas_so_a"] or d["etapas_so_b"]):
        L += ["Etapas só em A: " + (", ".join(d["etapas_so_a"]) or "–") + " · só em B: " + (", ".join(d["etapas_so_b"]) or "–"), ""]
    t = d["tags"]
    L.append(f"## Tags carregadas — {len(t['novas'])} nova(s), {len(t['sumiram'])} sumiu/sumiram")
    L += [f"- 🟢 {x}" for x in t["novas"]] + [f"- 🔴 {x}" for x in t["sumiram"]]
    if not (t["novas"] or t["sumiram"]):
        L.append("- sem diferenças")
    L.append("")
    for titulo, chave in (("Eventos do dataLayer", "dl"), ("Hits por plataforma", "hits")):
        x = d[chave]
        L.append(f"## {titulo} — {len(x['novos'])} novo(s), {len(x['sumiu'])} sumiu/sumiram, {len(x['mudou'])} mudou/mudaram")
        L += [f"- 🟢 NOVO {_fmt_item(i)} ({i['n']}×)" for i in x["novos"]]
        L += [f"- 🔴 SUMIU {_fmt_item(i)} (era {i['n']}×)" for i in x["sumiu"]]
        L += [f"- 🟡 MUDOU {_fmt_item(i)}: " + "; ".join(i["det"]) for i in x["mudou"]]
        if not (x["novos"] or x["sumiu"] or x["mudou"]):
            L.append("- sem diferenças")
        L.append("")
    pr = d["problemas"]
    L.append(f"## Problemas — {len(pr['resolvidos'])} resolvido(s), {len(pr['novos'])} novo(s), {len(pr['continuam'])} continua(m)")
    L += [f"- ✅ RESOLVIDO {x['sev']}: {x['msg']}" for x in pr["resolvidos"]]
    L += [f"- 🆕 NOVO {x['sev']}: {x['msg']}" for x in pr["novos"]]
    if not (pr["resolvidos"] or pr["novos"]):
        L.append("- mesmos problemas nas duas execuções")
    L.append("")
    return "\n".join(L) + "\n"


def comparar(pasta_a: Path, pasta_b: Path) -> str:
    return para_markdown(comparar_dados(pasta_a, pasta_b))


# ----------------------------------------------------------------- comando `compare`
RAIZ = Path(__file__).resolve().parent.parent
OUTPUT = RAIZ / "output"


def _achar(p: str) -> Path:
    for cand in (Path(p), RAIZ / p, OUTPUT / p):
        if (cand / "events.json").exists():
            return cand.resolve()
    raise SystemExit(f"Pasta de execução não encontrada (precisa ter events.json): {p}")


def main(argv=None):
    """python -m rastro compare <pasta_A> <pasta_B>  (A = antes, B = depois; caminho relativo a output/ vale)."""
    import sys
    argv = list(sys.argv[1:] if argv is None else argv)
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    if len(argv) != 2:
        raise SystemExit("Uso: python -m rastro compare <pasta_A> <pasta_B>\n"
                         "Ex.: python -m rastro compare minhaloja/20261201-101500 minhaloja/20261203-163000")
    a, b = _achar(argv[0]), _achar(argv[1])
    md = comparar(a, b)
    destino = OUTPUT / "comparacoes" / f"{a.parent.name}_{a.name}__vs__{b.parent.name}_{b.name}.md"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(md, encoding="utf-8")
    print(md)
    print(f"Salvo em {destino}")
