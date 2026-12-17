"""Painel local de gestão: rodar auditorias, acompanhar, responder perguntas e abrir os resultados.

  python -m rastro panel              # sobe o painel em http://127.0.0.1:8765 e abre no navegador
  python -m rastro panel --sem-abrir  # só sobe o servidor
  python -m rastro panel --porta 9000

Só escuta em 127.0.0.1 (nada fica acessível fora da sua máquina) e só serve a pasta output/
(os arquivos de clients/ com dados de teste nunca são servidos). Uma auditoria por vez.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import yaml

from . import config
from . import html_report as painel_html

RAIZ = Path(__file__).resolve().parent.parent   # raiz do projeto
OUTPUT = RAIZ / "output"
WEB = Path(__file__).resolve().parent / "web"


def pagina_app() -> str:
    """web/app.html com o CSS e o JS embutidos (tudo local, sem CDN)."""
    est = WEB / "static"
    return ((WEB / "app.html").read_text(encoding="utf-8")
            .replace("/*__CSS__*/", (est / "rastro.css").read_text(encoding="utf-8"))
            .replace("/*__JS__*/", (est / "rastro.js").read_text(encoding="utf-8")))

PY = RAIZ / ".venv" / "Scripts" / "python.exe"
if not PY.exists():
    PY = Path(sys.executable)

MODOS = {   # modo do painel -> opções do comando run
    "completo": ["--block-purchase-hits"],
    "manual": ["--manual"],
    "url": [],
}


# ------------------------------------------------------------------ execução
class Job:
    """Uma auditoria rodando como subprocesso (python -m rastro run ...)."""

    def __init__(self, cmd: list[str], descricao: str, info: dict | None = None):
        self.cmd, self.descricao = cmd, descricao
        self.info = info or {}             # cliente, modo, etapas previstas (para o funil)
        self.log: list[str] = []
        self.eventos: list[dict] = []      # pushes/hits ao vivo (@@EV)
        self.etapas: dict[str, dict] = {}  # etapa -> {push, hit, shots, ts}
        self.etapa_atual: str | None = None
        self.t0 = time.time()
        self.pergunta: str | None = None   # "pedido" | "captcha" | "manual"
        self.saidas: list[str] = []        # pastas de saída (relativas a output/)
        self.interrompido = False          # erro ou interrupção no fluxo (o processo ainda sai com 0)
        self.inicio = time.strftime("%Y-%m-%d %H:%M:%S")
        self.rc: int | None = None
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", DLA_EVENTOS="1")
        self.proc = subprocess.Popen(cmd, cwd=RAIZ, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                     errors="replace", bufsize=1, env=env)
        threading.Thread(target=self._ler, daemon=True).start()

    def _ler(self):
        for linha in self.proc.stdout:
            linha = linha.rstrip("\n")
            m = re.match(r"@@PERGUNTA (\w+)", linha.strip())
            if m:
                self.pergunta = m.group(1)
                continue
            m = re.match(r"@@(ETAPA|EV|SHOT) (.+)$", linha.strip())
            if m:
                try:
                    self._ao_vivo(m.group(1), json.loads(m.group(2)))
                except ValueError:
                    pass
                continue
            m = re.search(r"saída: (.+)$", linha)
            if m:
                try:
                    self.saidas.append(Path(m.group(1).strip()).relative_to(OUTPUT).as_posix())
                except ValueError:
                    pass
            if linha.lstrip().startswith(("✖ erro:", "■ ")):
                self.interrompido = True
            self.log.append(linha)
            del self.log[:-3000]
        self.rc = self.proc.wait()
        self.pergunta = None

    def _ao_vivo(self, tipo: str, d: dict):
        if tipo == "ETAPA":
            self.etapa_atual = d["step"]
            self.etapas.setdefault(d["step"], {"push": 0, "hit": 0, "shots": [], "ts": d.get("ts"), "url": d.get("url")})
            return
        et = self.etapas.setdefault(d.get("step") or "?", {"push": 0, "hit": 0, "shots": [], "ts": None})
        if tipo == "SHOT":
            if self.saidas:
                et["shots"].append(f"{self.saidas[-1]}/{d['arquivo']}")
            return
        et["push" if d.get("k") == "push" else "hit"] += 1
        self.eventos.append(d)
        del self.eventos[:-1500]

    def responder(self, texto: str):
        if self.proc.poll() is None:
            self.proc.stdin.write(texto + "\n")
            self.proc.stdin.flush()
        self.pergunta = None

    def parar(self):
        if self.proc.poll() is None:
            if sys.platform == "win32":   # derruba também o navegador aberto pelo Playwright
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.proc.pid)], capture_output=True)
            else:
                self.proc.terminate()

    def estado(self, desde: int = 0, desde_ev: int = 0) -> dict:
        return {"descricao": self.descricao, "info": self.info, "inicio": self.inicio, "rodando": self.rc is None,
                "decorrido": round(time.time() - self.t0), "rc": self.rc, "interrompido": self.interrompido, "pergunta": self.pergunta,
                "saidas": self.saidas, "log": self.log[desde:], "total": len(self.log),
                "etapas": self.etapas, "etapa_atual": self.etapa_atual,
                "eventos": self.eventos[desde_ev:], "total_ev": len(self.eventos)}


JOB: Job | None = None
TRAVA = threading.Lock()


PLATAFORMAS = ["loja_integrada"]   # adaptadores disponíveis (ver adapters/__init__.py)


def criar_cliente(p: dict) -> str:
    """Cria clients/<id>.yaml a partir de _example.yaml + seus padrões locais. Retorna o id."""
    cid = str(p.get("id") or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,39}", cid):
        raise ValueError("identificador: só letras minúsculas, números, - e _ (2 a 40 caracteres)")
    arq = RAIZ / "clients" / f"{cid}.yaml"
    if arq.exists():
        raise ValueError(f"já existe um cliente '{cid}'")
    plataforma = p.get("plataforma") or "loja_integrada"
    if plataforma not in PLATAFORMAS:
        raise ValueError("plataforma sem adaptador")
    urls = {}
    for chave, obrig in (("home", True), ("product", True), ("category", False)):
        v = str(p.get(chave) or "").strip()
        if not v and not obrig:
            continue
        if not re.match(r"^https?://[^\s]+$", v):
            raise ValueError(f"URL inválida em '{chave}'")
        urls[chave] = v
    gtms = [g.strip().upper() for g in re.split(r"[,\s]+", str(p.get("gtm") or "")) if g.strip()]
    if any(not re.fullmatch(r"GTM-[A-Z0-9]{4,12}", g) for g in gtms):
        raise ValueError("ID de GTM inválido (formato GTM-XXXXXXX)")
    senha = str(p.get("senha") or "")
    if len(senha) < 5:
        raise ValueError("senha da conta de teste: mínimo 5 caracteres")

    modelo = yaml.safe_load((RAIZ / "clients" / "_example.yaml").read_text(encoding="utf-8"))
    # dados de teste padrão (nome, e-mail...) vêm de clients/_defaults.local.yaml, que fica fora do git
    modelo["test_data"] = {**(modelo.get("test_data") or {}), **config.padroes_locais()}
    modelo["name"] = cid
    nome = str(p.get("nome") or "").strip()[:80]
    modelo = {"name": cid, "display_name": nome or cid, **{k: v for k, v in modelo.items() if k not in ("name", "display_name")}}
    modelo["platform"] = plataforma
    modelo["urls"] = dict(urls, confirmation_pattern=modelo["urls"].get("confirmation_pattern"))
    modelo["expected"] = {"gtm": gtms}
    td = modelo["test_data"]
    td["password"] = senha
    for campo in ("cep", "number"):
        if str(p.get(campo) or "").strip():
            td[campo] = str(p[campo]).strip()
    if str(p.get("shipping") or "").strip():
        s = str(p["shipping"]).strip()
        td["shipping"] = int(s) if s.isdigit() else s
    cab = (f"# Cliente criado pelo painel em {time.strftime('%Y-%m-%d %H:%M')}.\n"
           "# Documentação de cada campo: clients/_example.yaml. Arquivo fora do git (tem dados de teste).\n")
    arq.write_text(cab + yaml.safe_dump(modelo, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return cid


def clientes() -> list[dict]:
    out = []
    for f in sorted((RAIZ / "clients").glob("*.yaml")):
        if f.stem.startswith("_"):
            continue
        try:
            c = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError:
            continue
        out.append({"id": f.stem, "chave": c.get("name", f.stem), "nome": c.get("display_name") or c.get("name", f.stem),
                    "plataforma": c.get("platform"),
                    "home": (c.get("urls") or {}).get("home"),
                    "gtm": ((c.get("expected") or {}).get("gtm") or [])})
    return out


def execucoes() -> list[dict]:
    runs = []
    for s in OUTPUT.glob("*/*/summary.json"):
        try:
            r = json.loads(s.read_text(encoding="utf-8"))
        except ValueError:
            continue
        r["pasta"] = s.parent.relative_to(OUTPUT).as_posix()
        r["tem_pacote"] = (s.parent / "pacote_ia.md").exists()
        runs.append(r)
    runs.sort(key=lambda r: r["pasta"].split("/")[-1], reverse=True)
    return runs


def montar_comando(p: dict) -> tuple[list[str], str]:
    ids = {c["id"] for c in clientes()}
    cliente, modo = p.get("cliente"), p.get("modo")
    if cliente not in ids:
        raise ValueError("cliente inválido")
    if modo not in MODOS:
        raise ValueError("modo inválido")
    cmd = [str(PY), "-u", "-m", "rastro", "run", cliente] + MODOS[modo]
    if modo == "url":
        url = str(p.get("url") or "")
        if not re.match(r"^https?://", url):
            raise ValueError("informe uma URL http(s)")
        cmd += ["--url", url]
    if modo == "manual" and p.get("bloquear_compra"):
        cmd.append("--block-purchase-hits")
    consent = p.get("consent", "none")
    if consent not in ("none", "accept", "reject", "both"):
        raise ValueError("consent inválido")
    cmd += ["--consent", consent]
    if p.get("bloquear_tudo"):
        cmd.append("--block-all-hits")
    if p.get("reload") and modo == "completo":
        cmd.append("--reload-test")
    if p.get("gclid_on"):
        g = str(p.get("gclid") or "teste").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", g):
            raise ValueError("gclid: use só letras, números, _ . -")
        cmd += ["--gclid", g]
    if p.get("captcha"):
        cmd += ["--pause-on-captcha", "--headed"]
    elif p.get("visivel") and modo != "manual":
        cmd.append("--headed")
    desc = f"{cliente} · {modo}" + (f" · consent={consent}" if consent != "none" else "")
    return cmd, desc


def etapas_previstas(cliente: str, modo: str, reload: bool) -> list[str]:
    """Etapas que o fluxo automático vai percorrer (o painel desenha o funil antes delas acontecerem)."""
    if modo != "completo":
        return []
    from .adapters import ADAPTADORES
    plataforma = next((c["plataforma"] for c in clientes() if c["id"] == cliente), None)
    etapas = list(getattr(ADAPTADORES.get(plataforma), "ETAPAS", []))
    if reload and etapas:
        etapas.insert(etapas.index("add_to_cart_carrinho") + 1, "reload_carrinho") if "add_to_cart_carrinho" in etapas else None
        etapas.append("reload_pedido")
    return etapas


# ------------------------------------------------------------------ HTTP
class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(RAIZ), **kw)

    def log_message(self, *a):   # silencia o log de cada requisição
        pass

    def _host_ok(self) -> bool:
        # protege contra DNS rebinding: só aceita Host local
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def _json(self, obj, status=200):
        dados = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(dados)))
        self.end_headers()
        self.wfile.write(dados)

    def do_GET(self):
        if not self._host_ok():
            return self.send_error(403)
        u = urlsplit(self.path)
        if u.path in ("/", "/index.html", "/output/index.html"):
            if u.path == "/output/index.html":   # link "todas as execuções" do report.html
                self.send_response(302)
                self.send_header("Location", "/")
                return self.end_headers()
            dados = pagina_app().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(dados)))
            self.end_headers()
            return self.wfile.write(dados)
        if u.path == "/api/estado":
            q = parse_qs(u.query)
            desde = int((q.get("desde") or ["0"])[0] or 0)
            desde_ev = int((q.get("desde_ev") or ["0"])[0] or 0)
            return self._json({"clientes": clientes(), "plataformas": PLATAFORMAS, "execucoes": execucoes(),
                               "job": JOB.estado(desde, desde_ev) if JOB else None})
        if u.path.startswith("/output/") and ".." not in u.path:
            return super().do_GET()
        self.send_error(404)

    def do_POST(self):
        global JOB
        if not self._host_ok():
            return self.send_error(403)
        # só JSON: um formulário de outro site não consegue mandar application/json sem preflight
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            return self.send_error(415)
        try:
            corpo = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        except ValueError:
            return self._json({"erro": "JSON inválido"}, 400)
        caminho = urlsplit(self.path).path
        with TRAVA:
            if caminho == "/api/rodar":
                if JOB and JOB.rc is None:
                    return self._json({"erro": "já existe uma auditoria rodando"}, 409)
                try:
                    cmd, desc = montar_comando(corpo)
                except ValueError as e:
                    return self._json({"erro": str(e)}, 400)
                info = {"cliente": corpo.get("cliente"), "modo": corpo.get("modo"),
                        "previstas": etapas_previstas(corpo.get("cliente"), corpo.get("modo"), bool(corpo.get("reload")))}
                JOB = Job(cmd, desc, info)
                return self._json({"ok": True})
            if caminho == "/api/cliente":
                try:
                    return self._json({"ok": True, "id": criar_cliente(corpo)})
                except ValueError as e:
                    return self._json({"erro": str(e)}, 400)
            if caminho == "/api/comparar":
                pastas = []
                for chave in ("a", "b"):
                    pasta = (OUTPUT / str(corpo.get(chave) or "")).resolve()
                    if OUTPUT.resolve() not in pasta.parents or not (pasta / "events.json").exists():
                        return self._json({"erro": f"execução {chave.upper()} inválida"}, 400)
                    pastas.append(pasta)
                from .compare import comparar_dados, para_markdown
                dados = comparar_dados(*pastas)
                md = para_markdown(dados)
                destino = OUTPUT / "comparacoes" / (f"{pastas[0].parent.name}_{pastas[0].name}__vs__"
                                                    f"{pastas[1].parent.name}_{pastas[1].name}.md")
                destino.parent.mkdir(exist_ok=True)
                destino.write_text(md, encoding="utf-8")
                return self._json({"ok": True, "dados": dados, "md": md, "arquivo": destino.relative_to(OUTPUT).as_posix()})
            if caminho == "/api/responder" and JOB:
                JOB.responder(str(corpo.get("texto", ""))[:20])
                return self._json({"ok": True})
            if caminho == "/api/parar" and JOB:
                JOB.parar()
                return self._json({"ok": True})
        self._json({"erro": "nada a fazer"}, 400)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    porta = 8765
    if "--porta" in argv:
        porta = int(argv[argv.index("--porta") + 1])
    OUTPUT.mkdir(exist_ok=True)
    # execuções antigas sem painel: regera a partir dos JSONs
    from .cli import rebuild
    for ev in sorted(OUTPUT.glob("*/*/events.json")):
        pasta = ev.parent
        if (pasta / "summary.json").exists() and (pasta / "report.html").exists():
            continue
        try:
            cfg = config.load(pasta.parent.name)
        except SystemExit:
            cfg = {"name": pasta.parent.name, "expected": {}, "test_data": {}}
        print(f"  gerando painel de {pasta.relative_to(RAIZ)}")
        rebuild(pasta, cfg)
    painel_html.escrever_indice(OUTPUT)

    srv = ThreadingHTTPServer(("127.0.0.1", porta), Handler)
    url = f"http://127.0.0.1:{porta}/"
    print(f"\n  Rastro rodando em {url}  (Ctrl+C para encerrar)")
    if "--sem-abrir" not in argv:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if JOB:
            JOB.parar()

