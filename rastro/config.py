"""Leitura da config do cliente (clients/<cliente>.yaml) e geração de dados de teste."""
from __future__ import annotations

import random
import time
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parent.parent


def gerar_cpf() -> str:
    """CPF válido gerado pelo algoritmo dos dígitos verificadores (não pertence a ninguém específico)."""
    while True:
        base = [random.randint(0, 9) for _ in range(9)]
        if len(set(base)) > 1:
            break
    for n in (10, 11):
        soma = sum(d * (n - i) for i, d in enumerate(base))
        dv = (soma * 10) % 11
        base.append(0 if dv == 10 else dv)
    return "".join(map(str, base))


def padroes_locais() -> dict:
    """Dados de teste padrão do analista (nome, e-mail...) em clients/_defaults.local.yaml.

    Esse arquivo fica fora do git; serve para não repetir os mesmos dados em cada cliente
    e para o modelo versionado (_example.yaml) não carregar dados pessoais.
    """
    arq = RAIZ / "clients" / "_defaults.local.yaml"
    if not arq.exists():
        return {}
    return dict((yaml.safe_load(arq.read_text(encoding="utf-8")) or {}).get("test_data") or {})


def load(cliente: str) -> dict:
    arq = RAIZ / "clients" / f"{cliente}.yaml"
    if not arq.exists():
        raise SystemExit(f"Config não encontrada: {arq}\nCopie clients/_example.yaml para clients/{cliente}.yaml")
    cfg = yaml.safe_load(arq.read_text(encoding="utf-8")) or {}
    cfg.setdefault("name", cliente)
    # nome de exibição (painel, relatórios, pacote); "name" continua sendo o identificador (pasta/arquivo)
    cfg["display_name"] = str(cfg.get("display_name") or cfg["name"])
    cfg.setdefault("datalayer_names", [])
    cfg.setdefault("selectors", {})
    cfg.setdefault("consent", {})
    cfg.setdefault("expected", {})

    # dados de teste: CPF "auto" é gerado; {ts} no e-mail vira timestamp (e-mail único por execução)
    td = {**padroes_locais(), **(cfg.get("test_data") or {})}   # o que o cliente define tem prioridade
    if str(td.get("cpf", "auto")).lower() == "auto":
        td["cpf"] = gerar_cpf()
    if str(td.get("phone", "auto")).lower() == "auto":
        td["phone"] = "119" + "".join(str(random.randint(0, 9)) for _ in range(8))
    if "email" in td:
        td["email"] = str(td["email"]).replace("{ts}", time.strftime("%Y%m%d%H%M%S"))
    cfg["test_data"] = td
    return cfg
