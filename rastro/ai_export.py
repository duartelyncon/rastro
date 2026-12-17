"""pacote_ia.md: exportação compacta para análise do container GTM por uma IA (enviada junto com o JSON do container).

Diferente do report.md (foco em problemas), este arquivo descreve COMO o dataLayer funciona:
  - dicionário de eventos: cada evento, em que página/frame dispara, caminhos das chaves com tipo e exemplo
    (o que a IA precisa para criar Variáveis da camada de dados e Acionadores no GTM);
  - o que cada plataforma recebeu (GA4/Meta/Ads/TikTok) com os parâmetros enviados;
  - problemas detectados e o fluxo resumido.
Fica de fora: URLs brutas, cookies/IDs de cliente, hits espelho, scripts, telemetria.
Dados pessoais (e-mail, telefone, CPF, nome) são redigidos.
"""
from __future__ import annotations

import json
import re
from collections import Counter, OrderedDict

from . import checks, report

LEGENDA = """## Como ler este arquivo
- **Push** = `dataLayer.push(...)` (ou `gtag(...)`) capturado no navegador. **Hit** = requisição enviada a uma plataforma.
- **dataLayer `dataLayer`** = o que o GTM lê. Outros nomes (ex.: `LIgtagDataLayer` na Loja Integrada) são de gtag
  instalado direto pela plataforma (integração nativa) — o container GTM NÃO lê esses arrays.
- **frame `iframe`** = o push aconteceu dentro de um iframe (ex.: GTM em sandbox no checkout da LI). O GTM desse iframe
  só enxerga os pushes do próprio iframe, e `Page URL` lá dentro é a URL do iframe.
- `gtag()` aparece como `["event", "<nome>", {params}]`; os params ficam na 3ª posição.
- Caminhos: `ecommerce.items[].item_id` = campo de cada item do array (no GTM: Variável da camada de dados `ecommerce.items`).
- Tipos: str, num, bool, obj, arr, null. Valores de exemplo são reais do teste (dados pessoais redigidos).
- Hits marcados `[bloqueado]` foram gravados mas não enviados (etapa final com --block-purchase-hits).
"""

INTERNOS = ("gtm.js", "gtm.dom", "gtm.load")


# ----------------------------------------------------------------- utilidades
def _redator(cfg: dict):
    td = cfg.get("test_data") or {}
    sensiveis = {str(v) for k, v in td.items() if k in ("email", "phone", "cpf", "password", "name") and v}
    sensiveis |= {re.sub(r"\D", "", str(td.get(k, ""))) for k in ("cpf", "phone") if td.get(k)}
    sensiveis = {s for s in sensiveis if len(s) >= 4}
    email_re = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")

    def redigir(v):
        if isinstance(v, dict):
            return {k: redigir(x) for k, x in v.items()}
        if isinstance(v, list):
            return [redigir(x) for x in v]
        if isinstance(v, str):
            if email_re.search(v):
                return email_re.sub("[e-mail]", v)
            for s in sensiveis:
                if s.lower() in v.lower():
                    return "[redigido]"
        return v
    return redigir


def _tipo(v) -> str:
    if v is None or v == "[undefined]":
        return "null"
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "num"
    if isinstance(v, list):
        return "arr"
    if isinstance(v, dict):
        return "obj"
    return "str"


def _caminhos(obj, prefixo="", out=None) -> "OrderedDict[str, tuple[str, object]]":
    """Achata o payload em caminho -> (tipo, exemplo). Arrays de objetos viram `campo[].sub`."""
    if out is None:
        out = OrderedDict()
    if isinstance(obj, dict):
        for k, v in obj.items():
            _caminhos(v, f"{prefixo}.{k}" if prefixo else k, out)
    elif isinstance(obj, list) and obj and all(isinstance(x, dict) for x in obj):
        out.setdefault(prefixo, ("arr", f"{len(obj)} item(s)"))
        for x in obj:
            _caminhos(x, prefixo + "[]", out)
    else:
        t = _tipo(obj)
        if prefixo not in out or out[prefixo][0] == "null":
            ex = obj
            if isinstance(ex, str) and len(ex) > 60:
                ex = ex[:57] + "..."
            if isinstance(ex, list):
                ex = ex[:5]
            out[prefixo] = (t, ex)
    return out


def _payload(p: dict):
    """Payload útil do push: objeto do push, ou os params do gtag."""
    d = p.get("data")
    if p.get("gtag") and isinstance(d, dict):
        args = d.get("__gtag__", [])
        return {"gtag": args[:2], "params": args[2] if len(args) > 2 else None}
    return d


def _amostra(v, prof=0):
    """Encurta o exemplo: arrays de items ficam só com o 1º elemento."""
    if isinstance(v, dict):
        return {k: _amostra(x, prof + 1) for k, x in v.items()}
    if isinstance(v, list):
        if len(v) > 1 and all(isinstance(x, dict) for x in v):
            return [_amostra(v[0], prof + 1), f"... +{len(v) - 1} item(s)"]
        return [_amostra(x, prof + 1) for x in v[:5]]
    if isinstance(v, str):
        if re.fullmatch(r"[0-9a-f]{64}", v):
            return v[:8] + "…(sha256)"
        if re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", v):
            return "<uuid>"
        if len(v) > 80:
            return v[:77] + "..."
    return v


def _frame(p: dict) -> str:
    if p.get("is_top", True):
        return "página"
    url = (p.get("frame_url") or p.get("url") or "").split("?")[0]
    return "iframe " + url.split("/")[-1]


# ----------------------------------------------------------------- montagem
def build(rec, cfg: dict, meta: dict, eventos: list[dict]) -> str:
    redigir = _redator(cfg)
    probs = checks.run(rec, cfg, meta.get("consent", "none"), meta)
    hits = checks.analisar(rec)[1]   # com origem, página real, ação e situação de envio
    url_etapa = OrderedDict()
    for s in rec.steps:
        url_etapa.setdefault(s["step"], report._caminho(s.get("url_after") or s.get("url")))

    pushes = [e for e in eventos if e["kind"] == "push"]
    L: list[str] = []
    L.append(f"# Pacote de análise de tracking — {cfg.get('display_name') or cfg['name']}")
    L.append(f"Gerado pelo Rastro em {meta['started']} · plataforma {meta.get('platform')} · "
             f"modo {meta['mode']} · consent={meta['consent']} · resultado: {meta['outcome']}")
    L.append("Objetivo: entender como o dataLayer e as tags disparam hoje na loja, para corrigir o container GTM "
             "(o JSON exportado do container deve vir anexado junto).")
    L.append("")
    L += report.resumo_linhas(report.resumo(hits, probs))
    L.append(LEGENDA)

    # ----- ambiente
    L.append("## Ambiente")
    L.append("Etapas do fluxo testado: " + " → ".join(f"{k} (`{v}`)" for k, v in url_etapa.items()))
    L += report.tags_linhas(rec, cfg, hits)
    onde = OrderedDict()
    for p in pushes:
        onde.setdefault((p["dl_name"], _frame(p)), set()).add(p["step"])
    L.append("- Onde cada dataLayer vive:")
    for (dl, fr), steps in onde.items():
        L.append(f"  - `{dl}` em {fr}: {', '.join(s for s in url_etapa if s in steps)}")
    auto = sorted({p["event"] for p in pushes if str(p.get("event")).startswith("gtm.") and p["event"] not in INTERNOS})
    if auto:
        L.append(f"- Eventos automáticos de acionadores do GTM observados: {', '.join(f'`{a}`' for a in auto)}")
    L.append("")

    # ----- dicionário do dataLayer
    def hits_depois(ps):
        """Hits do mesmo evento (GA4/Ads pelo nome; Meta/TikTok pelo nome padrão), com o ID de destino."""
        out = []
        for p in ps:
            if not p.get("event"):
                continue
            for h in checks.hits_do_evento(p, hits):
                out.append(f"{h['plat']} {h['name']} → {h['tag']}")
        return ", ".join(dict.fromkeys(out))

    def compacto(v):
        return json.dumps(_amostra(redigir(v)), ensure_ascii=False)

    grupos: "OrderedDict[tuple, list]" = OrderedDict()
    iniciais, gtag_cmd = [], OrderedDict()
    for p in pushes:
        ev = p.get("event")
        if p.get("origin") == "initial" and not ev:
            iniciais.append(p)
            continue
        if not ev or str(ev).startswith("gtm."):
            continue
        if str(ev).startswith("gtag:"):
            args = (p.get("data") or {}).get("__gtag__", [])
            gtag_cmd.setdefault((p["dl_name"], ev), OrderedDict())[compacto(args[1:] if len(args) > 1 else [])] = 1
            continue
        grupos.setdefault((p["dl_name"], bool(p.get("gtag")), ev), []).append(p)

    L.append("## Dicionário de eventos do dataLayer (o que o GTM lê)")
    L.append("Um bloco por evento: onde dispara, quais hits do mesmo evento saíram (mesma etapa, até 6s) e um payload real de exemplo "
             "(arrays de items mostram só o 1º item).")
    for (dl, via_gtag, ev), ps in grupos.items():
        if via_gtag:
            continue
        steps = list(dict.fromkeys(p["step"] for p in ps))
        frames = ", ".join(sorted({_frame(p) for p in ps}))
        L.append("")
        L.append(f"### `{ev}` — `{dl}` · {', '.join(steps)} · {len(ps)}× · {frames}")
        hd = hits_depois(ps)
        if hd:
            L.append(f"hits do mesmo evento: {hd}")
        ex = redigir(_payload(ps[-1]))
        L += ["```json", json.dumps(_amostra(ex), ensure_ascii=False), "```"]
        # caminhos que aparecem em outras ocorrências mas não no exemplo
        base = set(_caminhos(ex))
        extra = [k for p in ps for k in _caminhos(redigir(_payload(p))) if k not in base]
        if extra:
            L.append("outras ocorrências também têm: " + ", ".join(f"`{k}`" for k in dict.fromkeys(extra)))

    if iniciais:
        L.append("")
        L.append("### Estado inicial do array (objetos sem `event` já presentes ao carregar a página)")
        for p in iniciais:
            L.append(f"- {p['step']} ({p['dl_name']}): `{compacto(p.get('data'))}`")

    nativos = [(k, ps) for k, ps in grupos.items() if k[1]]
    if nativos or gtag_cmd:
        L.append("")
        L.append("## gtag direto na página (integração nativa — o container GTM não lê)")
        L.append("Serve para comparar com o GTM e achar duplicidades: estes eventos já geram hits sozinhos.")
        for (dl, ev), variantes in gtag_cmd.items():
            if ev == "gtag:js":
                continue
            L.append(f"- `{ev}` ({dl}): " + " | ".join(list(variantes)[:4]))
        for (dl, _, ev), ps in nativos:
            steps = ", ".join(dict.fromkeys(p["step"] for p in ps))
            params = _payload(ps[-1]).get("params")
            hd = hits_depois(ps)
            L.append(f"- `{ev}` ({dl}) · {steps} · {len(ps)}×" + (f" · params `{compacto(params)}`" if params else "")
                     + (f" · hits do mesmo evento: {hd}" if hd else ""))
    L.append("")

    # ----- hits por plataforma
    L.append("## O que cada plataforma recebeu")
    L.append("Uma linha por (plataforma, ID, evento, origem): etapas, quantidade, situação de envio e parâmetros "
             "(exemplo da última ocorrência). Origens diferentes ficam em linhas separadas e não devem ser somadas.")
    hg: "OrderedDict[tuple, list]" = OrderedDict()
    for h in hits:
        if h["name"] in (None, "timing_complete", "gtag.config"):
            continue
        hg.setdefault((h["plat"], h["tag"], h["name"], h["origem"]), []).append(h)
    plat_atual = None
    for (plat, tag, nome, origem), hs in hg.items():
        if plat != plat_atual:
            L.append(f"\n### {plat}")
            plat_atual = plat
        u = hs[-1]
        steps = list(dict.fromkeys(h["step"] for h in hs))
        partes = []
        if plat == "Ads":
            prm = {k: v for k, v in (u.get("params") or {}).items()
                   if k in ("label", "value", "currency_code", "oid", "en") or k.startswith("ep.")}
        else:
            prm = {k: v for k, v in (u.get("params") or {}).items() if k not in checks.VOLATEIS}
        if nome in ("page_view", "scroll", "form_start", "form_submit", "user_engagement", "PageView",
                    "SubscribedButtonClick", "Pageview", "EngagedSession", "LandingPageView"):
            prm = {}
        if prm:
            partes.append("params " + json.dumps(redigir(_amostra(prm)), ensure_ascii=False))
        if u.get("items"):
            it = u["items"] if isinstance(u["items"], list) else [u["items"]]
            partes.append(f"items({len(it)}) " + json.dumps(redigir(_amostra(it[:1])), ensure_ascii=False))
        flags = [report.ROTULO_ORIGEM[origem]]
        envios = Counter(h["envio"] for h in hs)
        flags.append(", ".join(f"{n} {e}" for e, n in envios.items()))
        regras = sorted({str(h["regra"]) for h in hs if h.get("regra")})
        if regras:
            flags.append("regra " + ", ".join(regras))
        paginas = list(dict.fromkeys(h["pagina"] for h in hs))
        flags.append("página " + ", ".join(paginas[:4]))
        if any(h.get("dl") and h.get("page_url") and h["dl"].split("?")[0] != h["page_url"].split("?")[0] for h in hs):
            flags.append("dl=iframe/URL diferente da página")
        if plat == "Meta" and u.get("eid"):
            flags.append("com eventID")
        L.append(f"- `{nome}` → `{tag}` · {', '.join(steps)} · {len(hs)}×" + (f" · [{'; '.join(flags)}]" if flags else "")
                 + (" · " + " · ".join(partes) if partes else ""))
    L.append("")

    # ----- problemas
    L.append("Regra de leitura: só achados “confirmado” trazem correção. “provável” e “inconclusivo” trazem apenas o "
             "passo para confirmar; não proponha correção para eles. Hits automáticos da plataforma ou de origem não "
             "identificada não são duplicidade da loja.")
    L.append("")
    L += report.achados_linhas(probs)

    # ----- fluxo resumido
    L += report.testes_linhas(rec, meta, hits)
    L.append("## Fluxo resumido (ordem real por etapa)")
    evs = checks.eventos_dl(rec.pushes)
    for st in url_etapa:
        ps = [f"{p['event']}({p['dl_name'][:3]}{'/iframe' if not p.get('is_top', True) else ''})"
              for p in evs if p["step"] == st]
        hs = [f"{h['plat']}:{h['name']}" for h in hits if h["step"] == st
              and h["name"] not in (None, "timing_complete", "gtag.config")]
        L.append(f"- **{st}** — DL: {', '.join(ps) or '–'} | hits: {', '.join(dict.fromkeys(hs)) or '–'}")
    L.append("")
    L.append("## Pedido para a IA (sugestão)")
    L.append("Com base neste pacote e no JSON do container anexado: (1) para cada achado confirmado, proponha a "
             "correção (tags, acionadores, variáveis) com nomes e caminhos exatos, respeitando o “O que NÃO mexer”; "
             "(2) para achados prováveis ou inconclusivos, diga só como confirmar, sem propor correção; (3) só chame "
             "de duplicado o que tiver mesma origem, mesmo evento e mesmo pedido ou eid; (4) aponte o que depende da "
             "plataforma/integração nativa e não se resolve no GTM.")
    return "\n".join(L) + "\n"
