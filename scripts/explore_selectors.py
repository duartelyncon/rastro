"""Ferramenta de apoio para descobrir seletores: abre uma URL (com hits de coleta bloqueados),
opcionalmente clica em seletores em sequência, e lista botões/links/inputs visíveis.

  python scripts/explore_selectors.py URL [--click "seletor" ...] [--headed]
"""
import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from playwright.async_api import async_playwright  # noqa: E402
from rastro.browser import abrir  # noqa: E402
from rastro.capture import Recorder  # noqa: E402

JS_LISTAR = """() => {
  const vis = e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const out = [];
  for (const e of document.querySelectorAll('input,select,textarea,button,a.botao,a[class*=btn],a[class*=botao],label[for],[role=button],.botao')) {
    if (!vis(e)) continue;
    out.push([e.tagName.toLowerCase(), e.id ? '#'+e.id : '', (e.getAttribute('name')||''),
      (e.getAttribute('type')||''), (typeof e.className==='string'?e.className:'').slice(0,60),
      (e.innerText||e.value||e.placeholder||'').trim().replace(/\\s+/g,' ').slice(0,50)].join(' | '));
  }
  return out;
}"""


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--click", action="append", default=[])
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--out", default="output/_explore")
    a = ap.parse_args()
    rec = Recorder(Path(a.out))
    rec.block_mode = "all"
    async with async_playwright() as pw:
        b, ctx = await abrir(pw, a.headed)
        await rec.attach(ctx)
        p = await ctx.new_page()
        await p.goto(a.url, wait_until="load")
        await asyncio.sleep(3)
        for i, s in enumerate(a.click):
            print(f"\n>>> clicando {s}")
            if s.startswith("fill:"):          # fill:seletor=>valor
                sel, val = s[5:].split("=>", 1)
                await p.locator(sel).first.press_sequentially(val, delay=30)
                continue
            if s.startswith("wait:"):
                await asyncio.sleep(float(s[5:]))
                continue
            await p.locator(s).first.click()
            await asyncio.sleep(5)
            await p.screenshot(path=f"{a.out}/explorar_{i}.png", full_page=True)
        print("URL:", p.url)
        for linha in await p.evaluate(JS_LISTAR):
            print("  ", linha)
        (Path(a.out) / "pagina.html").write_text(await p.content(), encoding="utf-8")
        print("\npushes:", [x.get("event") for x in rec.pushes])
        await b.close()


asyncio.run(main())
