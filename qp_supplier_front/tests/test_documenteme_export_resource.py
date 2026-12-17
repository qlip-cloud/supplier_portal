# -*- coding: utf-8 -*-
"""Tests del endpoint resources/documenteme/export.py (frappe mockeado)."""
import importlib
import json
import sys
import types
import unittest
from unittest.mock import MagicMock, patch


def make_frappe():
    frappe = types.ModuleType("frappe")
    frappe.session = types.SimpleNamespace(user="u@x.com")
    frappe.local = types.SimpleNamespace(
        response=types.SimpleNamespace())
    frappe.response = {}
    frappe.roles = []
    frappe.get_roles = lambda user=None: list(frappe.roles)
    frappe.whitelist = lambda *a, **k: (lambda fn: fn)
    frappe.db = types.SimpleNamespace(rollback=lambda: None)
    frappe.log_error = lambda *a, **k: None
    frappe.get_traceback = lambda: "tb"
    return frappe


class Base(unittest.TestCase):
    def setUp(self):
        self.frappe = make_frappe()
        self.p = patch.dict(sys.modules, {"frappe": self.frappe})
        self.p.start()
        import qp_supplier_front.resources.response as resp
        import qp_supplier_front.resources.documenteme.export as mod
        importlib.reload(resp)
        self.mod = importlib.reload(mod)
        self.mod.response = MagicMock()
        self.collected = {}

        def collect(filters, roles, user, **kwargs):
            self.collected.update({
                "filters": filters,
                "roles": roles,
                "user": user,
                "kwargs": kwargs,
            })
            return [["row"]]

        self.mod.collect_export_rows = collect
        self.mod.build_workbook_bytes = lambda rows: b"xlsx-bytes"
        self.mod.build_filename = lambda: "facturas_documenteme_x.xlsx"
        self.mod.get_sync_backend = lambda: "BC"
        self.mod.runtime = types.SimpleNamespace(
            resolve=lambda: {"data": None})

    def tearDown(self):
        self.p.stop()

    def call(self, **kwargs):
        with patch.object(self.mod, "normalize_filters",
                          wraps=self.mod.normalize_filters):
            self.mod.export_excel(**kwargs)


class TestExportEndpoint(Base):
    def test_admin_puede_incluir_arrived_final(self):
        self.frappe.roles = ["Administrador Documenteme"]
        self.call(filters=json.dumps({"nvfac_esta": ["like", "A%"]}),
                  include_arrived_final="1")
        self.assertTrue(
            self.collected["kwargs"]["include_arrived_final"])
        self.assertEqual(
            self.collected["filters"], {"nvfac_esta": ["like", "A%"]})
        self.assertEqual(
            self.frappe.local.response.filename,
            "facturas_documenteme_x.xlsx")
        self.assertEqual(
            self.frappe.local.response.filecontent, b"xlsx-bytes")
        self.assertEqual(self.frappe.local.response.type, "download")

    def test_roles_restringidos_no_incluyen_arrived_final(self):
        self.frappe.roles = ["Administrador Sede Documenteme"]
        self.call(filters="{}", include_arrived_final="1")
        self.assertFalse(
            self.collected["kwargs"]["include_arrived_final"])

    def test_administrator_es_rol_de_vision_total(self):
        self.frappe.roles = ["Administrator"]
        self.call(filters="{}", include_arrived_final=True)
        self.assertTrue(
            self.collected["kwargs"]["include_arrived_final"])

    def test_filtros_invalidos_responden_400(self):
        self.frappe.roles = ["Administrador Documenteme"]
        self.mod.export_excel(filters="{bad json")
        self.mod.response.assert_called_once()
        self.assertEqual(self.mod.response.call_args[0][0], 400)
        self.assertFalse(hasattr(self.frappe.local.response, "filename"))

    def test_filtros_saneados_antes_de_servicio(self):
        self.frappe.roles = ["Administrador Documenteme"]
        self.call(filters=json.dumps({
            "nvpro_ndoc": ["like", "900%"],
            "document_sync_line": ["like", "X%"],
        }))
        self.assertEqual(
            self.collected["filters"], {"nvpro_ndoc": ["like", "900%"]})


if __name__ == "__main__":
    unittest.main()
