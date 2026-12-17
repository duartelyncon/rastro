"""Gravador: liga o hook do dataLayer e a escuta de rede a um BrowserContext do Playwright."""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from playwright.async_api import BrowserContext, Page, Request, Route

from . import decoders

HOOK_JS = (Path(__file__).parent / "assets" / "datalayer_hook.js").read_text(encoding="utf-8")


# Com DLA_EVENTOS=1 (definido pelo painel), cada etapa/push/hit/screenshot vira uma linha
# "@@..." no stdout, que o painel lê para mostrar o progresso ao vivo.
AO_VIVO = os.environ.get("DLA_EVENTOS") == "1"


def emitir(tipo: str, dados) -> None:
    if AO_VIVO:
        print(f"@@{tipo} " + json.dumps(dados, ensure_ascii=False, default=str), flush=True)


def _espelho_ao_vivo(tipo: str, url: str) -> bool:
    """Cópias que o próprio Google manda (ficam fora do stream ao vivo; no relatório são marcadas depois)."""
    if tipo == "ga4":
        return "analytics.google.com" not in url and "google-analytics.com" not in url and \
            ("www.google.com" in url or "doubleclick.net" in url)
    if tipo in ("ads_remarketing", "ads_ccm"):
        return "/rmkt/collect" in url or "fmt=3" in url
    return False


def agora_ms() -> int:
    return int(time.time() * 1000)


class Recorder:
    def __init__(self, out_dir: Path, dl_names: list[str] | None = None):
        self.out_dir = out_dir
        self.shots_dir = out_dir / "screenshots"
        self.shots_dir.mkdir(parents=True, exist_ok=True)
        self.dl_names = dl_names or []
        self.pushes: list[dict] = []
        self.requests: list[dict] = []
        self.steps: list[dict] = []       # etapas do fluxo (marcos na linha do tempo)
        self.navs: list[dict] = []        # navegações do frame principal
        self.acoes: list[dict] = []       # ações do script (clique, preenchimento, abrir/recarregar página)
        self.step = "inicio"
        # bloqueio de hits de coleta: "none" | "all" | "purchase" (só a partir de block_from_now)
        self.block_mode = "none"
        self.blocking = False
        self.block_url_pattern: str | None = None  # modo manual: bloqueia quando a URL casa
        self._req_por_obj: dict[int, dict] = {}
        self._shot_n = 0
        self.consent_note: str | None = None

    # ------------------------------------------------------------------ setup
    async def attach(self, context: BrowserContext):
        script = HOOK_JS.replace("/*__DL_NAMES__*/[]", json.dumps(self.dl_names))
        await context.expose_binding("__dlAuditReport", self._on_push)
        await context.add_init_script(script)
        context.on("request", self._on_request)
        context.on("requestfailed", self._on_request_failed)
        context.on("response", self._on_response)
        context.on("page", self._on_page)
        for p in context.pages:
            self._on_page(p)
        if self.block_mode != "none":
            # route só é registrada se houver bloqueio (route desativa o cache HTTP)
            await context.route("**/*", self._route)
            self.blocking = self.block_mode == "all"

    def _on_page(self, page: Page):
        page.on("framenavigated", lambda fr: self._on_nav(page, fr))

    def _on_nav(self, page: Page, frame):
        if frame == page.main_frame:
            self.navs.append({"kind": "navigation", "ts": agora_ms(), "step": self.step, "url": frame.url})

    # ------------------------------------------------------------------ etapas
    def acao(self, tipo: str, descricao: str, url: str | None = None):
        """Registra uma ação feita pelo script, para o relatório mostrar em que ação cada hit saiu."""
        self.acoes.append({"kind": "acao", "ts": agora_ms(), "step": self.step, "tipo": tipo,
                           "descricao": descricao, "url": url})

    def set_step(self, nome: str, url: str | None = None):
        self.step = nome
        self.steps.append({"kind": "step", "ts": agora_ms(), "step": nome, "url": url})
        print(f"  ▶ etapa: {nome}")
        emitir("ETAPA", {"step": nome, "url": url, "ts": agora_ms()})

    async def screenshot(self, page: Page, nome: str | None = None):
        self._shot_n += 1
        nome = re.sub(r"[^\w.-]+", "_", nome or self.step)[:60]
        arq = self.shots_dir / f"{self._shot_n:02d}_{nome}.png"
        try:
            await page.screenshot(path=str(arq), full_page=True, timeout=15000)
        except Exception:
            try:
                await page.screenshot(path=str(arq), timeout=10000)
            except Exception as e:
                print(f"  ! falha no screenshot: {e}")
                return None
        rel = str(arq.relative_to(self.out_dir)).replace("\\", "/")
        emitir("SHOT", {"step": self.step, "arquivo": rel})
        return rel

    def start_blocking(self):
        """Ativa o bloqueio de hits (usado na etapa final com --block-purchase-hits)."""
        if self.block_mode == "purchase":
            self.blocking = True
            print("  ⛔ bloqueando hits de coleta a partir de agora (payload é gravado)")

    # ------------------------------------------------------------------ dataLayer
    def _on_push(self, source, item: dict):
        frame = source.get("frame")
        item["frame_url"] = frame.url if frame else None
        item["frame_name"] = frame.name if frame else None
        item["step"] = self.step
        data = item.get("data")
        item["event"] = data.get("event") if isinstance(data, dict) else None
        if isinstance(data, dict) and "__gtag__" in data:
            # gtag('event','purchase',{...}) -> event = purchase
            args = data["__gtag__"]
            item["gtag"] = True
            if len(args) >= 2 and args[0] == "event":
                item["event"] = args[1]
            elif args:
                item["event"] = f"gtag:{args[0]}"
        self.pushes.append(item)
        ev = item.get("event")
        if ev and not str(ev).startswith(("gtm.", "gtag:")):
            emitir("EV", {"k": "push", "ts": item["ts"], "step": self.step, "plat": "DL", "name": ev,
                          "id": item.get("dl_name"), "iframe": not item.get("is_top", True)})

    # ------------------------------------------------------------------ rede
    def _deve_bloquear(self, request: Request, tipo: str | None) -> bool:
        if tipo not in decoders.TIPOS_COLETA:
            return False
        if self.blocking:
            return True
        if self.block_url_pattern:
            try:
                url_pag = request.frame.page.url
            except Exception:
                url_pag = ""
            return bool(re.search(self.block_url_pattern, url_pag))
        return False

    async def _route(self, route: Route):
        req = route.request
        tipo = decoders.classify(req.url, req.method)
        if self._deve_bloquear(req, tipo):
            reg = self._req_por_obj.get(id(req))
            if reg:
                reg["blocked"] = True
            await route.abort("blockedbyclient")
        else:
            await route.continue_()

    def _on_request(self, request: Request):
        tipo = decoders.classify(request.url, request.method)
        if not tipo:
            return
        try:
            body = request.post_data
        except Exception:
            body = None
        try:
            frame_url = request.frame.url
        except Exception:
            frame_url = None
        try:
            page_url = request.frame.page.url
        except Exception:
            page_url = frame_url
        reg = {
            "kind": "hit",
            "ts": agora_ms(),
            "step": self.step,
            "type": tipo,
            "method": request.method,
            "url": request.url,
            "host": re.sub(r"^https?://([^/]+).*", r"\1", request.url),
            "server_side": decoders.is_server_side(tipo, request.url),
            "page_url": page_url,
            "frame_url": frame_url,
            "body": body,
            "decoded": decoders.decode(tipo, request.url, body),
            "status": None,
            "blocked": self._deve_bloquear(request, tipo),
        }
        self._req_por_obj[id(request)] = reg
        self.requests.append(reg)
        if tipo in decoders.TIPOS_COLETA and not _espelho_ao_vivo(tipo, request.url):
            from .timeline import resumo_hit   # import tardio: evita ciclo
            plat = {"ga4": "GA4", "meta": "Meta", "tiktok": "TikTok"}.get(tipo, "Ads" if tipo.startswith("ads_") else "Outro")
            for r in resumo_hit(reg):
                if r.get("name") in (None, "timing_complete", "gtag.config"):
                    continue
                emitir("EV", {"k": "hit", "ts": reg["ts"], "step": self.step, "plat": plat, "name": r.get("name"),
                              "id": r.get("tag_id"), "value": r.get("value"), "currency": r.get("currency"),
                              "bloqueado": reg["blocked"]})

    def _on_response(self, response):
        reg = self._req_por_obj.get(id(response.request))
        if reg:
            reg["status"] = response.status

    def _on_request_failed(self, request: Request):
        reg = self._req_por_obj.get(id(request))
        if reg and not reg.get("blocked"):
            reg["status"] = f"failed: {request.failure}"

    # ------------------------------------------------------------------ export
    def save_raw(self):
        """Grava requests.json (hits decodificados)."""
        for r in self.requests:
            if r.get("body") and len(r["body"]) > 20000:
                r["body"] = r["body"][:20000] + "...[truncado]"
        (self.out_dir / "requests.json").write_text(
            json.dumps(self.requests, ensure_ascii=False, indent=2), encoding="utf-8")
