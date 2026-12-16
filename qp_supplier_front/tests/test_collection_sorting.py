# -*- coding: utf-8 -*-
"""
tests/test_collection_sorting.py
================================
Verifica la paridad de ordenamiento de la tabla de collection:
- Encabezados `data-sort-field` permitidos por `table_sorting`.
- `render_more` respeta `sort_field`/`sort_dir` y cae al default ante
  campos invalidos.
"""
import json
import os
import re
import unittest
from unittest.mock import MagicMock, patch

from qp_supplier_front.infrastructure.adapters.data_facade import DataFacade
from qp_supplier_front.services.table_sorting import SORTABLE_FIELDS
from qp_supplier_front.simulation import collection_seeds as seeds
from qp_supplier_front.simulation.store import MemoryStore

APP_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", ".."))


class _ResponseCatcher(object):
    def __init__(self):
        self.calls = []

    def __call__(self, status, msg="", data=None):
        self.calls.append({"status": status, "msg": msg, "data": data})


class TestCollectionSorting(unittest.TestCase):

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

    def _call(self, sort_field="", sort_dir=""):
        from qp_supplier_front.resources.collection_accounts import (
            collection_invoices as module,
        )
        with patch.object(module, "runtime") as runtime_mock, \
                patch.object(module, "frappe", self.fake_frappe), \
                patch.object(module, "response", self.catcher):
            runtime_mock.resolve.return_value = {"data": self.data}
            module.render_more(
                page=0,
                doctype="qp_SP_PurchaseInvoice",
                order_by="registration_date",
                filters="{}",
                sort_field=sort_field,
                sort_dir=sort_dir,
            )
        context = self.fake_frappe.render_template.call_args[0][1]
        return [
            row.get("name")
            for row in context["purchase_invoice_collection"]
        ]

    def test_ordena_por_factura_asc_y_desc(self):
        self.assertEqual(
            self._call("nvfac_nume", "asc"),
            ["PI-SIM-0001", "PI-SIM-0002", "PI-SIM-0003"],
        )
        self.assertEqual(
            self._call("nvfac_nume", "desc"),
            ["PI-SIM-0003", "PI-SIM-0002", "PI-SIM-0001"],
        )

    def test_campo_invalido_cae_al_orden_por_defecto(self):
        rows = self._call("password", "asc")
        # Default: registration_date desc, name desc.
        self.assertEqual(rows[0], "PI-SIM-0003")

    def test_encabezados_sortables_estan_en_allowlist(self):
        path = os.path.join(
            APP_ROOT, "qp_supplier_front", "www", "monitor", "collection",
            "index.html",
        )
        with open(path, "r") as handler:
            content = handler.read()
        fields = set(re.findall(
            r'data-sort-field="([^"]+)"', content
        ))
        allowed = set(SORTABLE_FIELDS["qp_SP_PurchaseInvoice"])
        self.assertTrue(fields)
        self.assertEqual(fields - allowed, set())
        for expected in (
            "nvpro_ndoc", "supplier", "nvfac_nume", "invoice_id",
            "nvfac_fech", "purchase_order_id", "subtotal", "tax",
            "total", "qp_status",
        ):
            self.assertIn(expected, fields)


if __name__ == "__main__":
    unittest.main()
