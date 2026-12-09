"""Abertura do navegador/contexto com perfil de "usuário comum" (pt-BR, São Paulo).

Algumas plataformas (ex.: Varnish da Loja Integrada) bloqueiam o user-agent
"HeadlessChrome", então usamos o UA de um Chrome normal com a versão real do Chromium.
"""
from playwright.async_api import Playwright


async def abrir(pw: Playwright, headed: bool):
    browser = await pw.chromium.launch(headless=not headed,
                                       args=["--disable-blink-features=AutomationControlled"])
    versao = browser.version.split(".")[0]
    ua = (f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          f"(KHTML, like Gecko) Chrome/{versao}.0.0.0 Safari/537.36")
    context = await browser.new_context(viewport={"width": 1366, "height": 900}, locale="pt-BR",
                                        timezone_id="America/Sao_Paulo", user_agent=ua)
    return browser, context
