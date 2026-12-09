"""Ponto de entrada: python -m rastro <comando> [opções]

Comandos:
  run      executa uma auditoria         (python -m rastro run minhaloja --block-purchase-hits)
  panel    abre o painel local           (python -m rastro panel)
  compare  compara duas execuções        (python -m rastro compare minhaloja/<A> minhaloja/<B>)
"""
import sys


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help", "help"):
        print(__doc__)
        return
    comando, argv = sys.argv[1], sys.argv[2:]
    if comando == "run":
        from .cli import main as rodar
        rodar(argv)
    elif comando == "panel":
        from .server import main as painel
        painel(argv)
    elif comando == "compare":
        from .compare import main as comparar
        comparar(argv)
    else:
        raise SystemExit(f"Comando desconhecido: {comando}\n{__doc__}")


if __name__ == "__main__":
    main()
