"""Adaptador Loja Integrada.

Fluxo: home -> categoria -> PDP -> adicionar ao carrinho (cai em /carrinho/index) ->
checkout (e-mail) -> cadastro/CEP -> frete + endereço -> Pix -> [confirmação] -> pedido gerado.

O checkout da LI é uma página só (/checkout): os blocos de entrega e pagamento
vão se abrindo conforme os campos são preenchidos.
"""
import asyncio
import os
import secrets

from .base import BaseAdapter, Interrupcao


class LojaIntegradaAdapter(BaseAdapter):
    nome = "loja_integrada"
    # etapas do fluxo, na ordem (o painel desenha o funil com elas antes de rodar)
    ETAPAS = ["home", "categoria", "pdp", "add_to_cart_carrinho", "checkout_email", "checkout_identificacao",
              "checkout_dados_cep", "frete_endereco", "pagamento_pix", "pedido_pix_gerado"]
    SELETORES = {
        "menu_categoria": [".menu.superior li[class*='categoria-id'] > a", "li[class*='categoria-id'] > a"],
        "produto_na_lista": [".listagem-item a.produto-sobrepor", ".listagem a[title]"],
        "comprar": ["a.botao-comprar[href*='/carrinho/produto/']", ".acoes-produto a.botao-comprar",
                    "button.botao-comprar"],
        "finalizar_carrinho": ["button:has-text('Finalizar compra')", "a:has-text('Finalizar compra')"],
        "email_login": ["#id_email_login"],
        "continuar_email": ["a.submit-email", "button:has-text('Continuar')"],
        "senha": ["#id_senha"],
        "senha_login": ["#id_senha_login"],
        "botao_login": ["#id_botao_login", "button:has-text('Entrar')", "a:has-text('Entrar')"],
        "senha_conf": ["#id_confirmacao_senha"],
        "nome": ["#id_nome"],
        # cliente já reconhecido pelo e-mail: a LI pula cadastro/login e mostra os dados salvos
        "ja_identificado": [":text('Não é você?')", ":text('Dados cadastrais')"],
        "cpf": ["#id_cpf"],
        "celular": ["#id_telefone_celular"],
        "cep": ["#id_cep"],
        "frete": ["input[name='forma_envio']"],
        "numero": ["#id_numero"],
        "complemento": ["#id_complemento"],
        "estado": ["#id_estado"],
        "pix": ["label[for*='pix']", "input[name='forma_pagamento'][id*='pix']"],
        "finalizar_pedido": ["#finalizarCompra"],
    }

    async def run_flow(self, page):
        urls = self.cfg["urls"]
        td = self.td

        # 1) home
        async def abrir_home():
            await self.abrir(page, self.url_entrada(urls["home"]), "abrir a home")
        await self.etapa(page, "home", abrir_home)
        await self.tratar_consent(page)

        # 2) categoria: URL da config ou 1º link de categoria do menu
        async def abrir_categoria():
            url = urls.get("category")
            if not url:
                el = await self.primeiro_visivel(page, self.sel("menu_categoria"), timeout=5)
                if el:
                    self.rec.acao("clique", f"clique em {await self._rotulo(el, 'menu_categoria')}", page.url)
                    await el.click()
                    return
                link = page.locator(self.sel("menu_categoria")[-1]).first
                url = await link.get_attribute("href")
            await self.abrir(page, url, "abrir a categoria")
        await self.etapa(page, "categoria", abrir_categoria)

        # 3) PDP: produto da config (simples, com estoque) ou o 1º da listagem
        async def abrir_pdp():
            if urls.get("product"):
                await self.abrir(page, urls["product"], "abrir o produto")
            else:
                await self.clicar(page, "produto_na_lista")
        await self.etapa(page, "pdp", abrir_pdp)

        # 4) adicionar ao carrinho -> a LI redireciona para /carrinho/index (add_to_cart dispara lá)
        async def adicionar():
            await self.clicar(page, "comprar")
            try:
                await page.wait_for_url("**/carrinho/**", timeout=20000)
            except Exception:
                # temas com carrinho em modal: vai para o carrinho manualmente
                await asyncio.sleep(3)
                await self.abrir(page, urls["home"].rstrip("/") + "/carrinho/index", "abrir o carrinho")
        await self.etapa(page, "add_to_cart_carrinho", adicionar)
        if self.opts.reload_test:          # add_to_cart não deveria disparar de novo
            await self.recarregar(page, "reload_carrinho")

        # 5) carrinho -> checkout (tela de e-mail)
        async def ir_checkout():
            await self.clicar(page, "finalizar_carrinho")
            await page.wait_for_url("**/checkout**", timeout=30000)
        await self.etapa(page, "checkout_email", ir_checkout)

        # 6) identificação por e-mail: e-mail novo -> cadastro; e-mail já cadastrado -> login com a senha da config
        #    (ou, em algumas lojas, a LI reconhece o e-mail e já abre o checkout com os dados salvos)
        senha = td.get("password") or ""
        if not senha or senha == "auto":
            senha = "Tst" + secrets.token_hex(5)
        self.logado = False

        async def identificar():
            await self.preencher(page, "email_login", td["email"], obrigatorio=True)
            await self.clicar(page, "continuar_email")
            el = await self.primeiro_visivel(page, self.sel("nome") + self.sel("senha_login")
                                             + self.sel("ja_identificado"), timeout=30)
            if el is None:
                raise RuntimeError("após o e-mail não apareceu cadastro, login nem os dados salvos do cliente")
            id_el = await el.get_attribute("id")
            if id_el not in ("id_nome", "id_senha_login"):
                print("  · e-mail reconhecido pela loja: checkout aberto com os dados e o endereço salvos")
                self.logado = True
            elif id_el == "id_senha_login":
                if os.environ.get("DLA_SEM_LOGIN"):
                    raise Interrupcao("e-mail já cadastrado e login desativado (DLA_SEM_LOGIN)")
                print("  · e-mail já cadastrado: fazendo login com a senha da config")
                await self.preencher(page, "senha_login", senha, obrigatorio=True)
                await self.clicar(page, "botao_login")
                await page.wait_for_load_state("load")
                await self.primeiro_visivel(page, self.sel("cep") + self.sel("frete"), timeout=30)
                self.logado = True
        await self.etapa(page, "checkout_identificacao", identificar)

        # 7) dados pessoais + CEP (as opções de frete aparecem depois do CEP)
        async def dados():
            if not self.logado:   # logado, a LI já traz os dados/endereço do cadastro
                await self.preencher(page, "senha", senha)
                await self.preencher(page, "senha_conf", senha)
                await self.preencher(page, "nome", td["name"], obrigatorio=True)
                await self.preencher(page, "cpf", td["cpf"], obrigatorio=True)
                await self.preencher(page, "celular", td["phone"], obrigatorio=True)
            cep = await self.primeiro_visivel(page, self.sel("cep"), timeout=3)
            if cep and await cep.is_editable() and not (await cep.input_value()).strip():
                await self.preencher(page, "cep", td["cep"], obrigatorio=True)
            await page.locator(self.sel("frete")[0]).first.wait_for(state="attached", timeout=30000)
        await self.etapa(page, "checkout_dados_cep", dados)

        # 8) frete + endereço (a LI completa rua/bairro/cidade pelo CEP)
        async def frete():
            opcoes = page.locator(self.sel("frete")[0])
            n = await opcoes.count()
            escolha = td.get("shipping", 0)
            idx = 0
            if isinstance(escolha, int):
                idx = min(escolha, n - 1)
            else:   # texto: escolhe a opção cujo rótulo contém o texto
                for i in range(n):
                    rot = await opcoes.nth(i).evaluate("e => (e.closest('label, li, div')||e).innerText")
                    if str(escolha).lower() in rot.lower():
                        idx = i
                        break
            self.rec.acao("clique", f"clique na opção de frete nº {idx + 1}", page.url)
            opcao = opcoes.nth(idx)
            await opcao.click(force=True)
            # o aviso de cookies pode cobrir as opções e engolir o clique: confere e, se preciso, clica via JS
            if not await opcao.is_checked():
                await opcao.evaluate("e => e.click()")
            if not await opcao.is_checked():
                raise RuntimeError(f"a opção de frete nº {idx + 1} não ficou marcada")
            await asyncio.sleep(2)   # a LI recalcula o total depois de escolher o frete
            # logado: a LI usa o endereço salvo ("Meus endereços") e não mostra o formulário
            num = await self.primeiro_visivel(page, self.sel("numero"), timeout=8 if self.logado else 30)
            if num is None:
                if self.logado:
                    print("  · usando endereço salvo da conta")
                    return
                raise RuntimeError("campo 'Número' do endereço não apareceu após escolher o frete")
            if not (await num.input_value()).strip():
                await self.preencher(page, "numero", td.get("number", "100"), obrigatorio=True)
            if td.get("complement"):
                await self.preencher(page, "complemento", td["complement"])
            est = page.locator(self.sel("estado")[0])
            if await est.count() and not await est.input_value() and td.get("state"):
                await est.select_option(td["state"])
        await self.etapa(page, "frete_endereco", frete)

        # 9) forma de pagamento: Pix
        async def pix():
            await self.clicar(page, "pix")
            await asyncio.sleep(1)
        await self.etapa(page, "pagamento_pix", pix)

        # 10) gerar pedido (PEDIDO REAL) — sempre pergunta antes
        btn = await self.primeiro_visivel(page, self.sel("finalizar_pedido"), timeout=5)
        if not btn:
            raise RuntimeError("botão 'Finalizar compra' não encontrado")
        if "disabled" in (await btn.get_attribute("class") or ""):
            await self.rec.screenshot(page, "finalizar_desabilitado")
            raise Interrupcao("botão 'Finalizar compra' desabilitado — algum campo obrigatório faltando")
        await self.confirmar_pedido()
        self.rec.start_blocking()

        async def gerar_pedido():
            url_antes = page.url
            self.rec.acao("clique", f"clique em {await self._rotulo(btn, 'finalizar_pedido')}", page.url)
            await btn.click()
            await page.wait_for_url(lambda u: u != url_antes, timeout=90000)
        await self.etapa(page, "pedido_pix_gerado", gerar_pedido)
        await asyncio.sleep(6)   # purchase costuma disparar depois do load
        await self.rec.screenshot(page, "pedido_pix_final")

        # a LI volta para /checkout/finalizar com alerta quando recusa o pedido
        if await page.get_by_text("Não foi possível concluir seu pedido").count():
            erros = await page.evaluate("""() => [...document.querySelectorAll(
                '.error .help-inline, .error .help-block, .help-inline, .help-block, span.error, .erro')]
                .filter(e => e.offsetParent && e.innerText.trim()).map(e => e.innerText.trim()).slice(0, 5)""")
            raise RuntimeError("a loja recusou o pedido (nenhum pedido gerado): "
                               + ("; ".join(erros) or "veja o screenshot"))

        if self.opts.reload_test:          # purchase NÃO pode disparar de novo (duplica receita)
            await self.recarregar(page, "reload_pedido")
