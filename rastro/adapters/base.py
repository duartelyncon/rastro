"""Base dos adaptadores de plataforma.

Um adaptador só sabe NAVEGAR na plataforma (seletores, ordem das telas). Captura,
linha do tempo e relatório ficam no núcleo (core/), iguais para todas as plataformas.
"""
from __future__ import annotations

import asyncio
from urllib.parse import quote

from playwright.async_api import Page


class Interrupcao(Exception):
    """Parada intencional do fluxo (ex.: usuário não autorizou gerar o pedido)."""


# Padrões genéricos de banner de consentimento (o adaptador/config podem acrescentar)
CONSENT_ACCEPT = [
    "#onetrust-accept-btn-handler", "button#accept-cookies", ".cc-allow", ".cc-btn.cc-dismiss",
    "button:has-text('Aceitar todos')", "button:has-text('Aceitar')", "a:has-text('Aceitar')",
    "button:has-text('Concordo')", "button:has-text('Entendi')", "button:has-text('Permitir')",
]
CONSENT_REJECT = [
    "#onetrust-reject-all-handler", ".cc-deny", "button:has-text('Rejeitar')",
    "button:has-text('Recusar')", "a:has-text('Recusar')", "button:has-text('Rejeitar todos')",
    "button:has-text('Apenas necessários')", "button:has-text('Somente necessários')",
]
CAPTCHA = [
    "iframe[src*='recaptcha/api2/bframe']", "iframe[src*='hcaptcha.com']",
    "iframe[src*='challenges.cloudflare.com']", "#challenge-form", "text=Verifique que você é humano",
]


class BaseAdapter:
    nome = "base"
    SELETORES: dict[str, list[str]] = {}

    def __init__(self, cfg: dict, rec, opts, consent: str):
        self.cfg = cfg
        self.rec = rec
        self.opts = opts
        self.consent = consent
        self.td = cfg.get("test_data", {})
        self._consent_feito = False

    # --------------------------------------------------------------- utilidades
    def sel(self, chave: str) -> list[str]:
        """Seletores: os da config do cliente têm prioridade sobre os do adaptador."""
        extra = self.cfg.get("selectors", {}).get(chave) or []
        if isinstance(extra, str):
            extra = [extra]
        return list(extra) + self.SELETORES.get(chave, [])

    async def primeiro_visivel(self, page: Page, seletores: list[str], timeout: float = 8):
        """Retorna o primeiro locator visível entre os seletores (tenta até `timeout` s)."""
        fim = asyncio.get_running_loop().time() + timeout
        while True:
            for s in seletores:
                try:
                    loc = page.locator(s)
                    n = await loc.count()
                    for i in range(min(n, 5)):
                        el = loc.nth(i)
                        if await el.is_visible():
                            return el
                except Exception:
                    pass
            if asyncio.get_running_loop().time() > fim:
                return None
            await asyncio.sleep(0.4)

    @staticmethod
    async def _rotulo(el, chave: str) -> str:
        """Texto visível do elemento clicado (ex.: “Finalizar compra”); se não houver, o nome do seletor."""
        try:
            txt = " ".join((await el.inner_text(timeout=1500)).split())[:60]
        except Exception:   # noqa: BLE001
            txt = ""
        return f"“{txt}”" if txt else f"[{chave}]"

    async def abrir(self, page: Page, url: str, descricao: str = "abrir"):
        """page.goto com registro da ação."""
        self.rec.acao("navegar", f"{descricao} {url}", url)
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)

    async def clicar(self, page: Page, chave: str, timeout: float = 10, obrigatorio=True):
        el = await self.primeiro_visivel(page, self.sel(chave), timeout)
        if not el:
            if obrigatorio:
                raise RuntimeError(f"não achei elemento '{chave}' ({self.sel(chave)[:3]}...)")
            return False
        await el.scroll_into_view_if_needed()
        self.rec.acao("clique", f"clique em {await self._rotulo(el, chave)}", page.url)
        await el.click()
        return True

    async def preencher(self, page: Page, chave: str, valor: str, timeout: float = 6, obrigatorio=False):
        el = await self.primeiro_visivel(page, self.sel(chave), timeout)
        if not el:
            if obrigatorio:
                raise RuntimeError(f"não achei campo '{chave}'")
            return False
        self.rec.acao("preenchimento", f"preenchimento do campo {chave}", page.url)
        await el.click()
        await el.fill("")
        # digita devagar: os campos com máscara (CPF, CEP, telefone) dependem dos eventos de tecla
        await el.press_sequentially(str(valor), delay=40)
        await el.blur()
        return True

    async def esperar(self, page: Page, segundos: float | None = None):
        """Espera a página estabilizar (load + rede ociosa curta) e mais alguns segundos para tags."""
        try:
            await page.wait_for_load_state("load", timeout=30000)
        except Exception:
            pass
        try:
            await page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        await asyncio.sleep(self.opts.wait if segundos is None else segundos)
        await self.checar_captcha(page)

    async def etapa(self, page: Page, nome: str, acao=None):
        """Marca a etapa, executa a ação, espera os hits e tira screenshot."""
        self.rec.set_step(nome, page.url)
        if acao:
            await acao()
        await self.esperar(page)
        self.rec.steps[-1]["url_after"] = page.url
        await self.rec.screenshot(page, nome)

    def url_entrada(self, url: str) -> str:
        """--gclid: acrescenta ?gclid=VALOR na URL de entrada (simula clique em anúncio do Google)."""
        g = getattr(self.opts, "gclid", None)
        if not g:
            return url
        return url + ("&" if "?" in url else "?") + "gclid=" + quote(str(g), safe="")

    async def recarregar(self, page: Page, nome: str):
        """--reload-test: recarrega a página atual como etapa própria (reload_*)."""
        async def f5():
            self.rec.acao("recarregar", "recarregar a página (F5)", page.url)
            await page.reload(wait_until="domcontentloaded", timeout=60000)
        await self.etapa(page, nome, f5)
        await asyncio.sleep(3)   # GA4 costuma mandar em lote alguns segundos depois

    # --------------------------------------------------------------- consentimento
    async def tratar_consent(self, page: Page):
        if self.consent == "none" or self._consent_feito:
            return
        chave = "accept" if self.consent == "accept" else "reject"
        seletores = list(self.cfg.get("consent", {}).get(chave) or []) + \
            (CONSENT_ACCEPT if chave == "accept" else CONSENT_REJECT)
        el = await self.primeiro_visivel(page, seletores, timeout=6)
        if el:
            txt = (await el.inner_text()).strip()[:40]
            self.rec.set_step(f"consent_{chave}", page.url)
            await el.click()
            print(f"  ✔ consentimento: cliquei '{txt}'")
            self._consent_feito = True
            await asyncio.sleep(2)
        else:
            print(f"  · consentimento: nenhum banner/botão de '{chave}' encontrado")
            self._consent_feito = True
            self.rec.consent_note = f"banner de consentimento não encontrado (pedido: {chave})"

    # --------------------------------------------------------------- captcha
    async def checar_captcha(self, page: Page):
        for s in CAPTCHA:
            try:
                if await page.locator(s).first.is_visible(timeout=300):
                    break
            except Exception:
                continue
        else:
            return
        print("  ⚠ captcha/antifraude detectado!")
        self.rec.set_step("captcha", page.url)
        await self.rec.screenshot(page, "captcha")
        if self.opts.pause_on_captcha:
            print("@@PERGUNTA captcha", flush=True)   # marcador lido pelo painel (server.py)
            await asyncio.to_thread(input, "  Resolva no navegador e pressione ENTER para continuar... ")
        else:
            raise Interrupcao("captcha detectado (use --headed --pause-on-captcha para resolver manualmente)")

    # --------------------------------------------------------------- pedido real
    async def confirmar_pedido(self) -> None:
        """O fluxo sempre vai até o pedido (precisamos validar o purchase).
        Só para antes com --stop-before-order (uso de depuração de seletores)."""
        if self.opts.stop_before_order:
            raise Interrupcao("parado antes de gerar o pedido (--stop-before-order)")
        print("  ⚠ gerando pedido real (Pix, não pago)")

    async def run_flow(self, page: Page):
        raise NotImplementedError
