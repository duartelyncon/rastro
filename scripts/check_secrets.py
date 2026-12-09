"""Verifica se há dados sensíveis nos arquivos que vão para o git.

  python scripts/check_secrets.py            # todos os arquivos que o git versionaria
  python scripts/check_secrets.py --staged   # só os preparados para o commit (usado pelo hook pre-commit)

Procura:
  - valores reais tirados das configs locais (clients/*.yaml e _defaults.local.yaml): senhas,
    e-mails, nomes, domínios e IDs de GTM dos clientes;
  - IDs reais das contas (GTM, GA4, Ads, Meta, TikTok) vistos nas execuções em output/;
  - padrões genéricos: e-mail, CPF válido, chaves privadas, tokens de API;
  - arquivos que nunca devem ser versionados (output/, clients/*.yaml, local/, .env).
Termina com código 1 se encontrar algo (o commit é bloqueado pelo hook).
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

import yaml

RAIZ = Path(__file__).resolve().parent.parent
PROIBIDOS = re.compile(r"^(output/|local/|\.env|clients/(?!_example\.yaml$))")
IGNORAR_DIRS = {".venv", "venv", "output", "local", "__pycache__", ".git", ".idea", ".vscode"}
EMAILS_PERMITIDOS = re.compile(r"@(seudominio\.com\.br|example\.(com|org)|minhaloja\.com\.br)$|^noreply@", re.I)
GENERICOS = {
    "e-mail": re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"),
    "chave privada": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "chave de API Google": re.compile(r"AIza[0-9A-Za-z_-]{35}"),
    "token": re.compile(r"(?i)\b(bearer|api[_-]?key|secret|token)\b\s*[:=]\s*['\"]?[A-Za-z0-9_\-.]{16,}"),
}
CPF = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")


def cpf_valido(txt: str) -> bool:
    d = [int(c) for c in re.sub(r"\D", "", txt)]
    if len(d) != 11 or len(set(d)) == 1:
        return False
    for n in (9, 10):
        dv = sum(d[i] * (n + 1 - i) for i in range(n)) * 10 % 11 % 10
        if dv != d[n]:
            return False
    return True


def git(*args) -> list[str] | None:
    try:
        r = subprocess.run(["git", *args], cwd=RAIZ, capture_output=True, text=True, encoding="utf-8")
    except FileNotFoundError:
        return None
    return r.stdout.splitlines() if r.returncode == 0 else None


def arquivos(staged: bool) -> list[str]:
    if staged:
        return git("diff", "--cached", "--name-only", "--diff-filter=ACMR") or []
    lista = git("ls-files", "--cached", "--others", "--exclude-standard")
    if lista is not None:
        return lista
    # ainda não é um repositório git: percorre aplicando as mesmas regras do .gitignore
    out = []
    for p in RAIZ.rglob("*"):
        rel = p.relative_to(RAIZ)
        if p.is_file() and not set(rel.parts) & IGNORAR_DIRS and p.suffix not in (".pyc",) \
                and not PROIBIDOS.match(rel.as_posix()):
            out.append(rel.as_posix())
    return out


def valores_sensiveis() -> dict[str, str]:
    """valor -> descrição, a partir dos dados locais (que nunca são versionados)."""
    v: dict[str, str] = {}

    def add(valor, desc):
        valor = str(valor or "").strip()
        if len(valor) >= 4 and valor.lower() not in ("auto", "none", "true", "false", "teste", "exemplo"):
            v[valor] = desc

    for f in (RAIZ / "clients").glob("*.yaml"):
        if f.name == "_example.yaml":
            continue
        c = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        td = c.get("test_data") or {}
        add(td.get("password"), f"senha de teste ({f.name})")
        add(td.get("email"), f"e-mail de teste ({f.name})")
        add(td.get("name"), f"nome de teste ({f.name})")
        if f.stem != "_defaults.local":
            add(c.get("name"), f"identificador do cliente ({f.name})")
            add(c.get("display_name"), f"nome do cliente ({f.name})")
            for u in (c.get("urls") or {}).values():
                host = urlsplit(str(u)).hostname or ""
                add(host.removeprefix("www."), f"domínio do cliente ({f.name})")
            for g in (c.get("expected") or {}).get("gtm") or []:
                add(g, f"GTM do cliente ({f.name})")
    # IDs reais das contas vistos nas execuções (linhas de tags do report.md)
    for rep in (RAIZ / "output").glob("*/*/report.md"):
        for linha in rep.read_text(encoding="utf-8", errors="ignore").splitlines():
            if linha.startswith(("- GTM", "- Tag do Google", "- gtag", "- Hits ")):
                for tok in re.findall(r"`([^`]+)`", linha):
                    if re.fullmatch(r"(GTM-|G-|AW-)[A-Z0-9-]+|\d{8,}|[A-Z0-9]{16,}", tok):
                        add(tok, f"ID real de conta ({rep.parent.parent.name})")
    return v


def main() -> int:
    staged = "--staged" in sys.argv
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    sensiveis = valores_sensiveis()
    achados = []
    for rel in arquivos(staged):
        if PROIBIDOS.match(rel):
            achados.append((rel, 0, "arquivo que nunca deve ser versionado", rel))
            continue
        p = RAIZ / rel
        if not p.is_file():
            continue
        try:
            txt = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for n, linha in enumerate(txt.splitlines(), 1):
            baixa = linha.lower()
            for valor, desc in sensiveis.items():
                if valor.lower() in baixa:
                    achados.append((rel, n, desc, valor))
            for desc, rx in GENERICOS.items():
                for m in rx.finditer(linha):
                    if desc == "e-mail" and EMAILS_PERMITIDOS.search(m.group(0)):
                        continue
                    achados.append((rel, n, desc, m.group(0)))
            for m in CPF.finditer(linha):
                if cpf_valido(m.group(0)):
                    achados.append((rel, n, "CPF válido", m.group(0)))

    if not achados:
        print(f"OK: nenhum dado sensível em {'arquivos preparados' if staged else 'arquivos versionáveis'}.")
        return 0
    print("Dados sensíveis encontrados — remova antes de versionar:\n")
    vistos = set()
    for rel, n, desc, valor in achados:
        chave = (rel, n, desc)
        if chave in vistos:
            continue
        vistos.add(chave)
        oculto = valor if desc == "arquivo que nunca deve ser versionado" else valor[:3] + "…" * (len(valor) > 3)
        print(f"  {rel}:{n}  [{desc}]  {oculto}")
    print(f"\n{len(vistos)} ocorrência(s). Commit bloqueado.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
