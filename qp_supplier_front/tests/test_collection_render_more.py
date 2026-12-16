# -*- coding: utf-8 -*-
"""
tests/test_collection_render_more.py
====================================
Prueba el endpoint render_more de collection con facade en memoria:
valida doctype, fuerza qp_sync_flow COLLECTION, resuelve filtro por nombre
de proveedor y entrega filas enriquecidas al template.
"""
import json
import unittest
from unittest.mock import MagicMock, patch

from qp_supplier_front.infrastructure.adapters.data_facade import DataFacade
from qp_supplier_front.simulation import collection_seeds as seeds
from qp_supplier_front.simulation.store import MemoryStore


class _ResponseCatcher(object):
    def __init__(self):
        self.calls = []

    def __call__(self, status, msg="", data=None):
        self.calls.append({"status": status, "msg": msg, "data": data})


class TestCollectionRenderMore(unittest.TestCase):

    def setUp(self):
        self.store = MemoryStore()
        seeds.seed_collection_scenario(self.store)
        self.data = DataFacade(store=self.store)
        self.catcher = _ResponseCatcher()
        self.fake_frappe = MagicMock()
        self.fake_frappe.get_roles.return_value = [
            "Administrador Documenteme",
        ]
        self.fake_frappe.session.user = "Administrator"
        self.fake_frappe.render_template.return_value = "HTML-ROWS"

    def _call(self, assign, **kwargs):
        with patch.object(assign, "runtime") as runtime_mock, \
                patch.object(assign, "frappe", self.fake_frappe), \
                patch.object(assign, "response", self.catcher):
            runtime_mock.resolve.return_value = {"data": self.data}
            assign.render_more(**kwargs)

    def test_rechaza_doctype_no_permitido(self):
        from qp_supplier_front.resources.collection_accounts import (
            collection_invoices as module,
        )
        self._call(
            module,
            page=0,
            doctype="qp_SP_DocumentDetail",
            order_by="registration_date",
            filters="{}",
        )
        self.assertEqual(self.catcher.calls[-1]["status"], 400)

    def test_forzar_collection_y_filtrar_por_proveedor(self):
        from qp_supplier_front.resources.collection_accounts import (
            collection_invoices as module,
        )
        # Factura de otro flujo que no debe aparecer aunque no se filtre.
        self.store.insert("qp_SP_PurchaseInvoice", {
            "name": "PI-BC-1", "nvfac_nume": "PI-BC-1",
            "qp_status": "V", "qp_sync_flow": "BC",
            "supplier": "999999999", "nvpro_ndoc": "999999999",
            "subtotal": 10, "total": 10, "registration_date": "2026-09-05",
        })

        self._call(
            module,
            page=0,
            doctype="qp_SP_PurchaseInvoice",
            order_by="registration_date",
            filters=json.dumps({
                "qp_sync_flow": "BC",
                "nvpro_nomb": ["like", "%Proveedor Simulación%"],
            }),
        )
        call = self.catcher.calls[-1]
        self.assertEqual(call["status"], 200)
        context = self.fake_frappe.render_template.call_args[0][1]
        rows = context["purchase_invoice_collection"]
        names = [row.get("name") for row in rows]
        self.assertNotIn("PI-BC-1", names)
        self.assertTrue(names)
        self.assertEqual(rows[0].get("nvpro_nomb"), "Proveedor Simulación")

    def test_filtro_tipo_documento_credito_devuelve_vacio(self):
        from qp_supplier_front.resources.collection_accounts import (
            collection_invoices as module,
        )
        self._call(
            module,
            page=0,
            doctype="qp_SP_PurchaseInvoice",
            order_by="registration_date",
            filters=json.dumps({"nvtip_docu": ["like", "C%"]}),
        )
        context = self.fake_frappe.render_template.call_args[0][1]
        self.assertEqual(context["purchase_invoice_collection"], [])

    def test_filtro_estado_y_orden_invalido_se_normalizan(self):
        from qp_supplier_front.resources.collection_accounts import (
            collection_invoices as module,
        )
        self._call(
            module,
            page=0,
            doctype="qp_SP_PurchaseInvoice",
            order_by="password desc",
            filters=json.dumps({"nvfac_esta": ["like", "V%"]}),
        )
        call = self.catcher.calls[-1]
        self.assertEqual(call["status"], 200)
        context = self.fake_frappe.render_template.call_args[0][1]
        rows = context["purchase_invoice_collection"]
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(row.get("qp_status"), "V")
        self.assertTrue(rows)

    def test_json_invalido_responde_400(self):
        from qp_supplier_front.resources.collection_accounts import (
            collection_invoices as module,
        )
        self._call(
            module,
            page=0,
            doctype="qp_SP_PurchaseInvoice",
            order_by="registration_date",
            filters="{bad json",
        )
        self.assertEqual(self.catcher.calls[-1]["status"], 400)
        self.assertEqual(self.catcher.calls[-1]["msg"], "Filtros invalidos")

    def test_no_aplica_contexto_supplier(self):
        from qp_supplier_front.resources.collection_accounts import (
            collection_invoices as module,
        )
        self.store.insert("qp_SP_PurchaseInvoice", {
            "name": "PI-OTRO-PROVEEDOR", "nvfac_nume": "PI-OTRO-PROVEEDOR",
            "qp_status": "V", "qp_sync_flow": "COLLECTION",
            "supplier": "9002", "nvpro_ndoc": "9002",
            "subtotal": 10, "total": 10,
            "registration_date": "2026-09-06",
        })
        self._call(
            module,
            page=0,
            doctype="qp_SP_PurchaseInvoice",
            order_by="registration_date",
            filters="{}",
        )
        context = self.fake_frappe.render_template.call_args[0][1]
        names = [
            row.get("name")
            for row in context["purchase_invoice_collection"]
        ]
        self.assertIn("PI-OTRO-PROVEEDOR", names)
        self.assertIn("PI-SIM-0001", names)


if __name__ == "__main__":
    unittest.main()
