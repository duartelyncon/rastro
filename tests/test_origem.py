"""Testes da classificação de origem e das regras de achados (dados sintéticos).

  python -m unittest discover -s tests
"""
import json
import unittest
from types import SimpleNamespace

from rastro import checks, decoders

PAG = "https://www.lojaexemplo.com.br"


def req(tipo, url, ts, body=None, blocked=False, status=200, pagina="/checkout/1/finalizacao"):
    return {"type": tipo, "url": url, "body": body, "ts": ts, "step": "pedido", "method": "POST",
            "host": "x", "server_side": False, "page_url": PAG + pagina, "frame_url": PAG + pagina,
            "blocked": blocked, "status": None if blocked else status, "decoded": None}


def push_purchase(ts, pedido="1001", event_id=None, pagina="/checkout/1/finalizacao"):
    data = {"event": "purchase", "ecommerce": {"transaction_id": pedido, "value": 100, "currency": "BRL",
                                               "items": [{"item_id": "1"}]}}
    if event_id:
        data["eventID"] = event_id
    return {"kind": "push", "ts": ts, "step": "pedido", "dl_name": "dataLayer", "origin": "push", "event": "purchase",
            "url": PAG + pagina, "frame_url": PAG + pagina, "is_top": True, "gtag": False, "data": data}


def montar(requests, pushes, navs=None):
    rec = SimpleNamespace(requests=requests, pushes=pushes, steps=[{"step": "pedido", "ts": 0}],
                          navs=navs or [{"kind": "navigation", "ts": 0, "url": PAG + "/checkout/1/finalizacao"}],
                          acoes=[], consent_note=None)
    decoders.redecode(rec.requests)
    decoders.mark_mirrors(rec.requests)
    decoders.enrich(rec.requests)
    return rec


def meta(ev, ts, extra="", **kw):
    return req("meta", f"https://www.facebook.com/tr/?id=123&ev={ev}{extra}", ts, **kw)


class Origem(unittest.TestCase):
    def hits(self, rec):
        return checks.analisar(rec)[1]

    def test_meta_automatico_pela_marca_es(self):
        h = self.hits(montar([meta("Purchase", 1000, "&es=automatic&est_source=999")], []))[0]
        self.assertEqual(h["origem"], "automatico")
        self.assertEqual(h["regra"], "999")

    def test_meta_loja_pelo_eid(self):
        rec = montar([meta("Purchase", 1500, "&eid=abc-123&cd[value]=100&cd[currency]=BRL")],
                     [push_purchase(1000, event_id="abc-123")])
        h = self.hits(rec)[0]
        self.assertEqual((h["origem"], h["origem_forca"]), ("loja", "forte"))

    def test_meta_loja_pelo_pedido(self):
        rec = montar([meta("Purchase", 1500, "&cd[order_id]=1001&cd[value]=100&cd[currency]=BRL")], [push_purchase(1000)])
        self.assertEqual(self.hits(rec)[0]["origem_forca"], "forte")

    def test_sem_evidencia_e_nao_identificada(self):
        h = self.hits(montar([meta("Purchase", 1000)], []))[0]
        self.assertEqual(h["origem"], "nao_identificada")

    def test_tiktok_automatico(self):
        body = json.dumps({"event": "EngagedSession", "_inspection": {"trigger_source": "pixel_self"},
                           "context": {"pixel": {"code": "TT1"}}})
        h = self.hits(montar([req("tiktok", "https://analytics.tiktok.com/api/v2/pixel", 1000, body)], []))[0]
        self.assertEqual(h["origem"], "automatico")

    def test_ga4_automatico_pelo_parametro_ae(self):
        url = "https://analytics.google.com/g/collect?v=2&tid=G-X&cid=1.2&en=form_start&ae=a"
        h = self.hits(montar([req("ga4", url, 1000)], []))[0]
        self.assertEqual(h["origem"], "automatico")

    def test_envio_separa_bloqueado(self):
        hs = self.hits(montar([meta("Purchase", 1000, blocked=True), meta("PageView", 1100)], []))
        self.assertEqual(hs[0]["envio"], "bloqueado pelo teste")
        self.assertEqual(hs[1]["envio"], "enviado")


class Achados(unittest.TestCase):
    def achados(self, rec):
        return checks.run(rec, {"expected": {}}, "none", {"started": "2026-12-01 10:00:00"})

    def test_duplicado_exige_mesma_origem_e_mesmo_pedido(self):
        extra = "&cd[order_id]=1001&cd[value]=100&cd[currency]=BRL&cd[content_ids]=[\"1\"]"
        rec = montar([meta("Purchase", 1500, extra), meta("Purchase", 1800, extra)], [push_purchase(1000)])
        dup = [a for a in self.achados(rec) if a["code"] == "conversao_duplicada"]
        self.assertEqual(len(dup), 1)
        self.assertEqual(dup[0]["confianca"], "confirmado")

    def test_automatico_mais_loja_nao_e_duplicado(self):
        rec = montar([meta("Purchase", 900, "&es=automatic&est_source=999"),
                      meta("Purchase", 1500, "&cd[order_id]=1001&cd[value]=100&cd[currency]=BRL")], [push_purchase(1000)])
        codigos = [a["code"] for a in self.achados(rec)]
        self.assertNotIn("conversao_duplicada", codigos)
        self.assertIn("conversao_automatica", codigos)

    def test_evidencia_fraca_vira_provavel_sem_correcao(self):
        body = json.dumps({"event": "CompletePayment", "context": {"pixel": {"code": "TT1"}}, "properties": {}})
        rec = montar([req("tiktok", "https://analytics.tiktok.com/api/v2/pixel", 1500, body)], [push_purchase(1000)])
        incompletos = [a for a in self.achados(rec) if a["code"] == "conversao_incompleta"]
        self.assertTrue(incompletos)
        self.assertTrue(all(a["confianca"] == "provável" and a["fazer"] is None and a["confirmar"] for a in incompletos))

    def test_todo_achado_tem_os_campos_obrigatorios(self):
        rec = montar([meta("Purchase", 900, "&es=automatic"), meta("Purchase", 1000)], [push_purchase(800)])
        for a in self.achados(rec):
            self.assertTrue(a["evidencia"], a["msg"])
            self.assertIn(a["confianca"], ("confirmado", "provável", "inconclusivo"))
            self.assertTrue(a["nao_mexer"], a["msg"])
            if a["confianca"] == "confirmado":
                self.assertTrue(a["fazer"], a["msg"])
            else:
                self.assertIsNone(a["fazer"], a["msg"])
                self.assertTrue(a["confirmar"], a["msg"])


if __name__ == "__main__":
    unittest.main()
