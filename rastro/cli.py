"""Comando `run`: executa uma auditoria (fluxo automático, manual ou uma página).

  python -m rastro run minhaloja --block-purchase-hits   # fluxo completo até o pedido Pix
  python -m rastro run minhaloja --manual                # você navega, a ferramenta grava
  python -m rastro run minhaloja --url https://...       # só uma página
Veja o README para todas as opções.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

from playwright.async_api import async_playwright

from . import ai_export, config, decoders, html_report, report, timeline
from . import browser as browser_mod
from .adapters import get_adapter
from .adapters.base import Interrupcao
from .capture import Recorder

RAIZ = Path(__file__).resolve().parent.parent   # raiz do projeto (onde ficam clients/ e output/)


def args_cli(argv=None):
    ap = argparse.ArgumentParser(prog="python -m rastro run", description="Auditoria de dataLayer + hits de tracking")
    ap.add_argument("cliente", help="nome do arquivo em clients/<cliente>.yaml")
    ap.add_argument("--rebuild", metavar="PASTA",
                    help="só regera report.md/events.json a partir dos JSONs de uma execução anterior")
    vis = ap.add_mutually_exclusive_group()
    vis.add_argument("--headed", dest="headed", action="store_true", help="navegador visível")
    vis.add_argument("--headless", dest="headed", action="store_false", help="navegador oculto (padrão)")
    ap.set_defaults(headed=None)
    ap.add_argument("--manual", action="store_true", help="modo semi-automático: você navega, a ferramenta grava")
    ap.add_argument("--url", help="smoke test: abre só esta URL, espera e exporta")
    ap.add_argument("--block-purchase-hits", action="store_true",
                    help="na etapa final, aborta os hits de coleta (mas grava o payload)")
    ap.add_argument("--block-all-hits", action="store_true",
                    help="aborta TODOS os hits de coleta desde o início (grava o payload). Bom para testes.")
    ap.add_argument("--consent", choices=["accept", "reject", "none", "both"], default="none",
                    help="banner de consentimento: aceitar, rejeitar, não mexer, ou rodar os dois cenários")
    ap.add_argument("--pause-on-captcha", action="store_true",
                    help="se aparecer captcha/antifraude, pausa até você resolver")
    ap.add_argument("--stop-before-order", action="store_true",
                    help="depuração: para antes de gerar o pedido (o padrão é sempre ir até o fim)")
    ap.add_argument("--reload-test", action="store_true",
                    help="recarrega o carrinho e a página do pedido e verifica se add_to_cart/purchase disparam de novo")
    ap.add_argument("--gclid", nargs="?", const="teste", default=None, metavar="VALOR",
                    help="entra na home com ?gclid=VALOR (padrão: teste) e verifica o gclaw nos hits do Google Ads")
    ap.add_argument("--wait", type=float, default=6, help="segundos de espera em cada página (padrão 6)")
    return ap.parse_args(argv)


async def esperar_enter(msg: str):
    """input() numa thread, para o Playwright continuar recebendo eventos enquanto espera."""
    return await asyncio.to_thread(input, msg)


async def executar(cfg: dict, a, consent: str) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    sufixo = f"_{consent}" if a.consent == "both" else ""
    out = RAIZ / "output" / cfg["name"] / f"{stamp}{sufixo}"
    rec = Recorder(out, cfg.get("datalayer_names"))
    rec.block_mode = "all" if a.block_all_hits else ("purchase" if a.block_purchase_hits else "none")

    headed = a.headed if a.headed is not None else a.manual
    if a.manual:
        headed = True
    meta = {"client": cfg["name"], "client_display": cfg["display_name"], "platform": cfg.get("platform"), "started": time.strftime("%Y-%m-%d %H:%M:%S"),
            "mode": "manual" if a.manual else ("url" if a.url else "flow"), "consent": consent,
            "block": rec.block_mode, "headed": headed, "outcome": "ok",
            "reload_test": bool(a.reload_test), "gclid": a.gclid}
    print(f"\n=== {cfg['display_name']} | modo {meta['mode']} | consent={consent} | bloqueio={rec.block_mode}")
    print(f"    saída: {out}")

    async with async_playwright() as pw:
        browser, context = await browser_mod.abrir(pw, headed)
        await rec.attach(context)
        page = await context.new_page()
        adapter = get_adapter(cfg, rec, a, consent)
        try:
            if a.manual:
                await modo_manual(page, context, rec, cfg, a, adapter)
            elif a.url:
                rec.set_step("pagina", a.url)
                await page.goto(adapter.url_entrada(a.url), wait_until="domcontentloaded", timeout=60000)
                await adapter.tratar_consent(page)
                await adapter.esperar(page)
                await rec.screenshot(page, "pagina")
            else:
                await adapter.run_flow(page)
        except Interrupcao as e:
            meta["outcome"] = f"Interrompido: {e}"
            print(f"  ■ {e}")
        except Exception as e:
            meta["outcome"] = f"Erro: {type(e).__name__}: {e}"
            print(f"  ✖ erro: {type(e).__name__}: {e}")
            try:
                await rec.screenshot(page, "erro")
            except Exception:
                pass
        finally:
            await asyncio.sleep(1.5)  # deixa os últimos hits/pushes chegarem
            try:
                await browser.close()
            except Exception:
                pass

    meta["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    meta["test_data_cpf"] = cfg["test_data"].get("cpf")
    meta["consent_note"] = rec.consent_note
    exportar(rec, cfg, meta)
    return out


async def modo_manual(page, context, rec: Recorder, cfg: dict, a, adapter):
    """Você navega e compra no navegador; a ferramenta só grava. Screenshot a cada página carregada."""
    if rec.block_mode == "purchase":
        rec.block_url_pattern = cfg.get("urls", {}).get("confirmation_pattern")
        print(f"  ⛔ hits de coleta serão bloqueados em páginas que casem com: {rec.block_url_pattern}")

    async def ao_carregar(p):
        url = p.url
        rec.set_step(f"pag{len(rec.steps) + 1}", url)
        await asyncio.sleep(2.5)
        await rec.screenshot(p, url.split("?")[0].rstrip("/").split("/")[-1] or "home")

    def registrar(p):
        p.on("load", lambda: asyncio.ensure_future(ao_carregar(p)))

    registrar(page)
    context.on("page", registrar)
    await page.goto(adapter.url_entrada(cfg["urls"]["home"]), wait_until="domcontentloaded", timeout=60000)
    print("\n  Navegue e compre no navegador aberto.")
    print("  Quando terminar, volte aqui e pressione ENTER (ou feche o navegador).")
    fechado = asyncio.get_running_loop().create_future()
    context.on("close", lambda: fechado.done() or fechado.set_result(True))
    page.on("close", lambda: (not context.pages) and (fechado.done() or fechado.set_result(True)))
    print("@@PERGUNTA manual", flush=True)   # marcador lido pelo painel (server.py)
    enter = asyncio.ensure_future(esperar_enter(""))
    await asyncio.wait([enter, fechado], return_when=asyncio.FIRST_COMPLETED)
    if context.pages:
        try:
            await rec.screenshot(context.pages[-1], "final")
        except Exception:
            pass
    if not enter.done():
        print("  (navegador fechado — pressione ENTER se o terminal não voltar)")


def exportar(rec: Recorder, cfg: dict, meta: dict):
    decoders.redecode(rec.requests)   # decodificadores atuais também nas execuções antigas
    decoders.mark_mirrors(rec.requests)
    decoders.enrich(rec.requests)
    rec.save_raw()
    eventos = timeline.build(rec)
    (rec.out_dir / "events.json").write_text(
        json.dumps({"meta": meta, "timeline": eventos}, ensure_ascii=False, indent=2), encoding="utf-8")
    md = report.build(rec, cfg, meta, eventos)
    (rec.out_dir / "report.md").write_text(md, encoding="utf-8")
    (rec.out_dir / "pacote_ia.md").write_text(ai_export.build(rec, cfg, meta, eventos), encoding="utf-8")
    html = html_report.escrever_execucao(rec, cfg, meta, eventos)
    print(f"\n  ✔ {len(rec.pushes)} pushes, {len(rec.requests)} requests de tracking")
    print(f"  ✔ relatório: {rec.out_dir / 'report.md'}")
    print(f"  ✔ para IA:   {rec.out_dir / 'pacote_ia.md'}")
    print(f"  ✔ painel:    {html}   (todas as execuções: python -m rastro panel)")


def rebuild(pasta: Path, cfg: dict):
    """Reconstrói o Recorder a partir de events.json + requests.json (sem abrir navegador)."""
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
    ev["meta"]["client_display"] = cfg.get("display_name") or ev["meta"].get("client")
    exportar(rec, cfg, ev["meta"])


def main(argv=None):
    a = args_cli(argv)
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    cfg = config.load(a.cliente)
    if a.rebuild:
        rebuild(Path(a.rebuild), cfg)
        return
    cenarios = ["accept", "reject"] if a.consent == "both" else [a.consent]
    for c in cenarios:
        asyncio.run(executar(cfg, a, c))

