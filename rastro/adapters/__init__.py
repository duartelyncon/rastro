"""Registro dos adaptadores por plataforma. Para adicionar uma plataforma nova:
crie adapters/<plataforma>.py com uma classe herdando BaseAdapter e registre aqui."""
from .base import BaseAdapter
from .loja_integrada import LojaIntegradaAdapter

ADAPTADORES = {
    "loja_integrada": LojaIntegradaAdapter,
    # "tray": TrayAdapter,
    # "nuvemshop": NuvemshopAdapter,
    # "vtex": VtexAdapter,
}


def get_adapter(cfg, rec, opts, consent) -> BaseAdapter:
    plataforma = cfg.get("platform", "loja_integrada")
    if plataforma not in ADAPTADORES:
        raise SystemExit(f"Plataforma sem adaptador: {plataforma}. Disponíveis: {', '.join(ADAPTADORES)}")
    return ADAPTADORES[plataforma](cfg, rec, opts, consent)
