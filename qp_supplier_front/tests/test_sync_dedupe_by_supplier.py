# -*- coding: utf-8 -*-
"""
test_sync_dedupe_by_supplier.py
================================
Regresion del dedupe por (id origen, proveedor) en el sync nuevo:

- filter_adapter.get_existing_ids debe limitar la consulta al proveedor de la
  ventana cuando recibe supplier_field/supplier_id.
- sync_invoices_window debe reenviar ese alcance solo para scope="supplier";
  con scope="global" conserva la dedupe por id.

Ejecutar con: python -m unittest qp_supplier_front.tests.test_sync_dedupe_by_supplier -v
"""
import sys
from unittest.mock import MagicMock

mock_frappe = MagicMock()
sys.modules['frappe'] = mock_frappe

import unittest
from datetime import datetime

from qp_supplier_front.infrastructure.adapters import filter_adapter
from qp_supplier_front.uses_cases.purchase_invoice import sync_core as invoice_core


def make_get_all(rows):
    def _get_all(doctype, filters=None, pluck=None, **kwargs):
        result = []
        for row in rows:
            if _matches(row, filters):
                result.append(row.get(pluck) if pluck else dict(row))
        return result
    return _get_all


def _matches(row, filters):
    for field, condition in (filters or {}).items():
        if isinstance(condition, (list, tuple)):
            operator, value = condition
            if operator == "in" and row.get(field) not in value:
                return False
            continue
        if row.get(field) != condition:
            return False
    return True


class TestGetExistingIdsScope(unittest.TestCase):

    def setUp(self):
        mock_frappe.reset_mock()
        filter_adapter.frappe = mock_frappe

    def test_other_supplier_rows_are_not_deduplicated(self):
        rows = [{"invoice_id": "FE13", "supplier": "000000000"}]
        mock_frappe.get_all.side_effect = make_get_all(rows)

        existing = filter_adapter.get_existing_ids(
            "qp_SP_PurchaseInvoice",
            "invoice_id",
            {"FE13", "FE5"},
            supplier_field="supplier",
            supplier_id="901977243",
        )

        self.assertEqual(set(), existing)

    def test_same_supplier_rows_are_deduplicated(self):
        rows = [{"invoice_id": "FE13", "supplier": "901977243"}]
        mock_frappe.get_all.side_effect = make_get_all(rows)

        existing = filter_adapter.get_existing_ids(
            "qp_SP_PurchaseInvoice",
            "invoice_id",
            {"FE13", "FE5"},
            supplier_field="supplier",
            supplier_id="901977243",
        )

        self.assertEqual({"FE13"}, existing)

    def test_legacy_call_without_supplier_keeps_id_only_behaviour(self):
        rows = [{"invoice_id": "FE13", "supplier": "000000000"}]
        mock_frappe.get_all.side_effect = make_get_all(rows)

        existing = filter_adapter.get_existing_ids(
            "qp_SP_PurchaseInvoice", "invoice_id", {"FE13"}
        )

        self.assertEqual({"FE13"}, existing)


def invoice_window_strategy():
    return {
        "name": "GP",
        "endpoints": {"per_supplier_range": "range", "all_range": "all_range"},
        "db_fields": {"id_field": "invoice_id", "supplier_field": "supplier"},
        "doctype": "qp_SP_PurchaseInvoice",
        "request_key": "invoices",
        "request_key_id": "invoiceId",
        "build_param": lambda s, last_date=None, now=None: "param",
        "build_all_range_param": lambda window_start, window_end: "param",
        "filter": lambda data, max_length=140: (data, []),
        "transform": lambda data, name, now: {doc["invoiceId"]: doc for doc in data},
        "persist": {"insert_invoices": lambda docs, now: None},
    }


class TestInvoiceWindowForwardsSupplierScope(unittest.TestCase):

    def setUp(self):
        self.calls = []
        self.original = invoice_core.get_strategy
        invoice_core.get_strategy = lambda flow: invoice_window_strategy()

    def tearDown(self):
        invoice_core.get_strategy = self.original

    def _run(self, scope):
        def existing_ids_fn(doctype, id_field, candidate_ids=None, **kwargs):
            self.calls.append(kwargs)
            return set()

        invoice_core.sync_invoices_window(
            supplier_id="901977243",
            flow="GP",
            window_start=datetime(2024, 1, 1),
            window_end=datetime(2024, 1, 31),
            fetch_fn=lambda endpoint, param=None: {
                "invoices": [{"invoiceId": "FE13", "vendor": "901977243"}]
            },
            existing_ids_fn=existing_ids_fn,
            commit_fn=lambda: None,
            log_sync_fn=lambda **kwargs: None,
            now=datetime(2026, 8, 6, 12, 0, 0),
            scope=scope,
        )

    def test_supplier_scope_query_is_limited_to_supplier(self):
        self._run("supplier")

        self.assertEqual(
            [{"supplier_field": "supplier", "supplier_id": "901977243"}],
            self.calls,
        )

    def test_global_scope_keeps_id_only_dedupe(self):
        self._run("global")

        self.assertEqual([{}], self.calls)


if __name__ == "__main__":
    unittest.main()
