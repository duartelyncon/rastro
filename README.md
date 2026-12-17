<div align="center">

<img src="docs/images/logo.svg" width="84" alt="Rastro">

# Rastro

**Auditoria de tracking para e-commerce.**
Percorre o funil de compra de verdade e mostra, evento por evento, o que o `dataLayer` envia
e o que chega ao GA4, Meta, Google Ads e TikTok.

![Python](https://img.shields.io/badge/python-3.11+-3776AB?logo=python&logoColor=white)
![Playwright](https://img.shields.io/badge/playwright-chromium-2EAD33?logo=playwright&logoColor=white)
![Plataforma](https://img.shields.io/badge/plataforma-Loja%20Integrada-2170E4)
![Interface](https://img.shields.io/badge/interface-pt--BR-6D28D9)
![Execução](https://img.shields.io/badge/execu%C3%A7%C3%A3o-100%25%20local-047857)
[![Licença MIT](https://img.shields.io/badge/licen%C3%A7a-MIT-6B7280)](LICENSE)

[Recursos](#recursos) · [Início rápido](#início-rápido) · [Uso](#uso) · [Relatório](#o-relatório) ·
[Como funciona](#como-funciona) · [Segurança](#segurança-e-privacidade)

</div>

<br>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/painel-clientes-escuro.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/painel-clientes-claro.png">
  <img src="docs/images/painel-clientes-escuro.png" alt="Painel do Rastro com clientes, KPIs e diagnóstico da última auditoria">
</picture>

## Por que

Auditar o tracking de uma loja costuma ser manual: abrir o GTM Preview, o Tag Assistant, a aba
Network e o Pixel Helper, comprar um produto de teste e anotar o que disparou em cada etapa. É lento,
difícil de repetir e não deixa registro.

O Rastro automatiza esse percurso. Ele compra na loja como um cliente faria (até gerar um pedido Pix
não pago), grava tudo o que o tracking faz e entrega um relatório com os problemas já apontados,
pronto para corrigir o container e para comparar com a próxima auditoria.

## Recursos

| | |
|---|---|
| **Funil completo automatizado** | Home → categoria → produto → carrinho → checkout → frete → Pix → pedido gerado, com screenshot de cada etapa |
| **Captura de qualquer dataLayer** | Estado inicial e todos os `push`, inclusive arrays com nome customizado e iframes (ex.: GTM em sandbox no checkout) |
| **Hits decodificados** | GA4, Meta Pixel, Google Ads (conversão, remarketing, ccm), TikTok e endpoints server-side em domínio próprio |
| **Achados com origem e confiança** | Cada hit é classificado como da loja, automático da plataforma ou de origem não identificada. Cada achado traz evidência, confiança (confirmado, provável, inconclusivo), o que fazer e o que não mexer |
| **Testes extras** | Recarregar carrinho e pedido (`purchase` dispara de novo?) e entrada com `gclid` (a conversão leva o `gclaw`?) |
| **Painel local** | Cadastro de clientes, auditoria ao vivo, histórico, relatórios e comparação antes × depois |
| **Pacote para análise** | Um texto compacto com o dicionário do `dataLayer`, os hits e os problemas, para analisar junto com o JSON do container |
| **Sem impacto nos dados da loja** | Os hits da etapa final são gravados mas não enviados, para o pedido de teste não entrar nos relatórios |

## Em ação

<img src="docs/images/auditoria-ao-vivo.gif" alt="Auditoria rodando ao vivo: funil avançando etapa por etapa e stream de pushes e hits">

<sub>Funil avançando etapa a etapa, com cada push do <code>dataLayer</code> e cada hit aparecendo em tempo real.</sub>

## Início rápido

Requer **Python 3.11+**. Testado no Windows; os comandos abaixo usam os caminhos do Windows
(no macOS/Linux, troque `.venv\Scripts\python` por `.venv/bin/python`).

```bash
git clone <url-do-repositorio> rastro && cd rastro
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m playwright install chromium
```

Crie seus dados de teste padrão em `clients/_defaults.local.yaml` (fica fora do git):

```yaml
test_data:
  name: Teste Tracking
  email: voce@seudominio.com.br   # caixa que você controla: os e-mails do pedido chegam aqui
```

Abra o painel e cadastre a primeira loja em **+ novo cliente**:

```bash
.venv\Scripts\python -m rastro panel
```

## Uso

### Painel

```bash
python -m rastro panel                 # http://127.0.0.1:8765
python -m rastro panel --porta 9000    # outra porta
```

| Tela | O que faz |
|---|---|
| **Clientes** | KPIs, cadastro de lojas e diagnóstico da última auditoria completa de cada uma |
| **Auditoria ao vivo** | Dispara a auditoria e mostra o funil, o stream de eventos e o log em tempo real |
| **Execuções** | Histórico com filtros; abre relatórios, copia o pacote e seleciona duas execuções para comparar |
| **Comparar** | Achados resolvidos, pendentes e novos, e as diferenças de hits e eventos entre duas execuções |

<details>
<summary><b>Ver as telas de Execuções e Comparar</b></summary>
<br>

<img src="docs/images/painel-execucoes.png" alt="Histórico de execuções">
<img src="docs/images/painel-comparar.png" alt="Comparação entre duas execuções">

</details>

### Linha de comando

```bash
python -m rastro run <cliente> --block-purchase-hits              # fluxo completo até o pedido Pix
python -m rastro run <cliente> --manual                           # você navega, o Rastro grava
python -m rastro run <cliente> --url https://www.loja.com.br/     # uma página só
python -m rastro run <cliente> --rebuild output/<cliente>/<pasta>  # regera os relatórios sem navegador
python -m rastro compare <cliente>/<pasta_A> <cliente>/<pasta_B>   # antes × depois
```

<details>
<summary><b>Todas as opções do <code>run</code></b></summary>
<br>

| Opção | Efeito |
|---|---|
| `--block-purchase-hits` | Na etapa final, grava os hits de coleta mas não os envia |
| `--block-all-hits` | Grava e não envia nenhum hit (testes sem afetar os dados da loja) |
| `--reload-test` | Recarrega carrinho e página do pedido e verifica se `add_to_cart` / `purchase` disparam de novo |
| `--gclid [VALOR]` | Entra com `?gclid=VALOR` e verifica o `gclaw` nos hits do Google Ads |
| `--consent accept\|reject\|none\|both` | Trata o banner de consentimento (ou roda os dois cenários) |
| `--headed` / `--headless` | Mostra ou esconde o navegador |
| `--pause-on-captcha` | Pausa para resolução manual se aparecer captcha |
| `--stop-before-order` | Para antes de gerar o pedido (útil para ajustar seletores) |
| `--wait N` | Segundos de espera em cada página (padrão: 6) |

</details>

> [!IMPORTANT]
> O fluxo completo gera um **pedido real** (Pix, não pago) e, na primeira vez, uma conta de cliente
> na loja com o e-mail de teste. Cancele os pedidos de teste no painel da plataforma.

## O relatório

Cada execução gera um `report.html` autocontido: abre com duplo clique, sem servidor e sem internet.

<img src="docs/images/relatorio.gif" alt="Navegando pelo relatório: resumo, problemas, linha do tempo e pacote para análise">

<table>
<tr>
<td width="50%"><img src="docs/images/relatorio-resumo.png" alt="Resumo com matriz funil × plataforma"></td>
<td width="50%"><img src="docs/images/relatorio-linha-do-tempo.png" alt="Linha do tempo com payload do purchase"></td>
</tr>
<tr>
<td><b>Resumo.</b> A matriz funil × plataforma mostra o que disparou em cada etapa; células tracejadas são etapas sem evento.</td>
<td><b>Linha do tempo.</b> Pushes e hits por etapa, com o payload decodificado de cada um.</td>
</tr>
</table>

Arquivos de cada execução, em `output/<cliente>/<data-hora>/`:

| Arquivo | Conteúdo |
|---|---|
| `report.html` | Relatório visual (resumo, achados, linha do tempo, tags, screenshots, pacote) |
| `report.md` | Resumo em texto |
| `pacote_ia.md` | Dicionário do `dataLayer`, hits por plataforma e origem e os achados, com dados pessoais redigidos |
| `events.json` | Linha do tempo completa: etapas, pushes com payload e hits |
| `requests.json` | Requisições de tracking com parâmetros decodificados e resultado (HTTP, bloqueado, falhou) |
| `screenshots/` | Uma imagem por etapa |

### O que é verificado

| Severidade | Exemplos |
|---|---|
| **Erro** | Compra da loja sem `transaction_id` ou `value` · compra da loja duplicada (mesma origem, mesmo evento, mesmo pedido ou `eid`) · conversão do Ads sem `gclaw` · hit com consentimento concedido após rejeitar |
| **Alerta** | Conversão automática da plataforma (ex.: Purchase gerado pelo Meta no clique de um botão) · evento de e-commerce sem `value`/`currency` · `value` divergente entre plataformas no mesmo pedido · tag GA4 rodando em iframe · mais de um `client_id` |
| **Info** | Mesmo evento em dois `dataLayer` (GTM + integração nativa) · eventos de origem não identificada |

Como a origem é decidida:

- **Da loja**: o hit tem o mesmo `eventID` ou o mesmo pedido de um push do `dataLayer` (evidência forte), ou o mesmo evento na mesma página logo depois do push (evidência média, vira “provável”).
- **Automático da plataforma**: marcas que a própria plataforma coloca no hit: `es=automatic` no Meta, `trigger_source=pixel_self` no TikTok, `ae=` no GA4 e no Google Ads.
- **Origem não identificada**: todo o resto. Na dúvida o Rastro não atribui à loja.

Só achados confirmados trazem correção. Prováveis e inconclusivos trazem o passo para confirmar.
Hits bloqueados pelo teste (`--block-purchase-hits`) aparecem separados dos enviados: foram gravados mas não chegaram à plataforma.

## Como funciona

```mermaid
flowchart LR
    A[Adaptador da plataforma] -->|navega o funil| B(Chromium via Playwright)
    B -->|hook injetado antes da página| C[Pushes do dataLayer]
    B -->|escuta de rede| D[Hits GA4 · Meta · Ads · TikTok · sGTM]
    C --> E{Linha do tempo}
    D --> E
    E --> F[Regras de problemas]
    F --> G[report.html · report.md · pacote_ia.md]
```

1. **Hook do dataLayer** — um script é injetado em todos os frames antes de qualquer código da página.
   Ele registra o estado inicial e intercepta `Array.prototype.push`, o que funciona mesmo depois de o
   GTM substituir o `dataLayer.push`.
2. **Escuta de rede** — cada requisição é classificada pelo formato (caminho + parâmetros), não só pelo
   domínio, o que inclui GTM server-side em domínio próprio. Cópias que o próprio Google envia para mais
   de um endereço são agrupadas.
3. **Linha do tempo e regras** — pushes e hits são cruzados por etapa e janela de tempo, e as regras
   apontam o que falta, sobra ou diverge.

### Estrutura

```
rastro/
├── __main__.py         comandos run, panel e compare
├── cli.py              execução de uma auditoria
├── server.py           painel local (HTTP em 127.0.0.1)
├── capture.py          gravação de pushes e requisições
├── decoders.py         classificação e decodificação dos hits
├── checks.py           regras de problemas
├── report.py           report.md
├── html_report.py      report.html
├── ai_export.py        pacote de análise
├── compare.py          comparação entre execuções
├── adapters/           navegação por plataforma
├── assets/             hook do dataLayer
└── web/                painel e template do relatório
scripts/
├── explore_selectors.py   lista campos e botões de uma página (para novos adaptadores)
├── check_secrets.py       verifica dados sensíveis antes do commit
└── pre-commit             hook do git que roda o check_secrets
clients/
└── _example.yaml       modelo de configuração de loja
```

### Adicionando uma plataforma

1. Use `python scripts/explore_selectors.py <url>` para listar os campos e botões das páginas da loja.
2. Crie `rastro/adapters/<plataforma>.py` com uma classe que herda `BaseAdapter`, define `ETAPAS` e
   implementa `run_flow`.
3. Registre a classe em `rastro/adapters/__init__.py`.

Seletores podem ser ajustados por loja, sem mexer no código, no campo `selectors` do YAML do cliente.

## Configuração de uma loja

`clients/<identificador>.yaml` (crie pelo painel ou copie `clients/_example.yaml`):

```yaml
name: minhaloja                 # identificador: nome do arquivo e da pasta de saída
display_name: Minha Loja        # como aparece no painel e nos relatórios
platform: loja_integrada
urls:
  home: https://www.minhaloja.com.br/
  product: https://www.minhaloja.com.br/produto-simples   # sem variação, com estoque
expected:
  gtm: [GTM-XXXXXXX]
test_data:
  cpf: auto                     # CPF válido gerado a cada execução
  phone: auto
  cep: "01310100"
  password: "defina-uma-senha"  # conta de teste nesta loja; não mude depois
```

## Segurança e privacidade

- Tudo roda na máquina de quem executa. O painel só escuta em `127.0.0.1` e só serve a pasta `output/`.
- `clients/*.yaml` (exceto o modelo), `clients/_defaults.local.yaml`, `output/` e `local/` ficam fora
  do git: contêm senhas das contas de teste, dados de teste e informações das contas dos clientes.
- O `pacote_ia.md` sai com e-mail, telefone, CPF e nome redigidos.
- `scripts/check_secrets.py` procura senhas, e-mails, CPFs, nomes e domínios de clientes e IDs reais de
  contas nos arquivos versionáveis. Instale como hook para rodar em todo commit:

```bash
cp scripts/pre-commit .git/hooks/pre-commit        # Windows: copy scripts\pre-commit .git\hooks\pre-commit
```

## Solução de problemas

<details>
<summary><b>A loja retorna "Acesso bloqueado"</b></summary>
<br>
Algumas plataformas bloqueiam o user-agent <code>HeadlessChrome</code>. O Rastro já usa o user-agent de um
Chrome comum; se ainda assim bloquear, rode com <code>--headed</code>.
</details>

<details>
<summary><b>Apareceu um captcha</b></summary>
<br>
Rode com <code>--headed --pause-on-captcha</code> (ou marque a opção no painel). A auditoria pausa até você
resolver no navegador.
</details>

<details>
<summary><b>"Não foi possível concluir seu pedido"</b></summary>
<br>
A plataforma recusou algum dado do checkout. O motivo mais comum é o e-mail de teste: use um provedor
real e uma caixa que você controla. O screenshot <code>erro</code> da execução mostra o campo recusado.
</details>

<details>
<summary><b>O fluxo parou depois do e-mail</b></summary>
<br>
Com e-mail fixo, a partir da segunda compra a loja pede login. Confira se <code>test_data.password</code> é
a mesma senha usada na primeira compra naquela loja.
</details>

## Roadmap

- [x] Adaptador Loja Integrada
- [x] Painel local com auditoria ao vivo e comparação
- [x] Testes de reload e de `gclid`
- [ ] Adaptadores Tray, Nuvemshop e VTEX

## Licença

Distribuído sob a licença MIT. Veja [LICENSE](LICENSE).

---

<div align="center"><sub>Feito por <a href="https://github.com/duartelyncon">duartelyncon</a></sub></div>
