# -*- coding: utf-8 -*-
"""
test_invoice_status_reconcile.py
=================================
Tests for the status reconciliation of already synced purchase invoices.

The insert path only creates missing rows, so a status changed in the source
(e.g. Abierto -> Historico) never reached the portal. The window core now
forwards existing invoices to `persist.update_invoices`, and the on-demand /
incremental window starts at the oldest locally-open invoice.

Run with: python -m unittest qp_supplier_front.tests.test_invoice_status_reconcile -v
"""
import sys
import types
import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch

sys.modules["frappe"] = MagicMock()
sys.modules["frappe.utils"] = MagicMock()
sys.modules["frappe.model"] = MagicMock()
sys.modules["frappe.model.document"] = MagicMock()

# Stub the qp_authorization import chain (external app not exercised here).
for _name in ("qp_authorization", "qp_authorization.use_case",
              "qp_authorization.use_case.bearer",
              "qp_authorization.use_case.oauth2"):
    _module = types.ModuleType(_name)
    _module.__path__ = []
    sys.modules[_name] = _module

_mock_authorize = types.ModuleType("qp_authorization.use_case.bearer.authorize")
_mock_authorize.send_request = MagicMock()
_mock_authorize.send_request_status = MagicMock()
sys.modules[_mock_authorize.__name__] = _mock_authorize

_mock_oauth = types.ModuleType("qp_authorization.use_case.oauth2.authorize")
_mock_oauth.get_token = MagicMock()
sys.modules[_mock_oauth.__name__] = _mock_oauth

from qp_supplier_front.infrastructure.adapters import filter_adapter  # noqa: E402
from qp_supplier_front.infrastructure.strategies.bc import transform as bc_transform  # noqa: E402
from qp_supplier_front.infrastructure.strategies.gp import persist_adapter  # noqa: E402
from qp_supplier_front.infrastructure.strategies.gp import transform as gp_transform  # noqa: E402
from qp_supplier_front.uses_cases.purchase_invoice import sync_core  # noqa: E402


def build_strategy(update_invoices=None):
    def transform(invoices_data, strategy_name, now):
        return {inv["invoiceId"]: inv for inv in invoices_data}

    return {
        "name": "GP",
        "endpoints": {
            "per_supplier_range": "range",
            "all_range": "all_range",
        },
        "db_fields": {
            "id_field": "invoice_id",
            "order_field": "create_date",
            "supplier_field": "supplier",
        },
        "doctype": "qp_SP_PurchaseInvoice",
        "request_key": "invoices",
        "request_key_id": "invoiceId",
        "source_supplier_field": "vendor",
        "status_fn": lambda inv: inv.get("status"),
        "build_param": lambda s, last_date=None, now=None: "param",
        "build_all_range_param": lambda ws, we: "param",
        "filter": lambda data, max_length=140: (data, []),
        "transform": transform,
        "persist": {
            "insert_invoices": lambda docs, now: None,
            "update_invoices": update_invoices,
        },
    }


def run_window(invoices, existing_ids, update_invoices=None):
    calls = {"updates": [], "inserts": []}
    strategy = build_strategy(update_invoices)

    def update_fn(invoices_data, id_key, supplier_key, status_fn):
        calls["updates"].append({
            "invoices": invoices_data,
            "id_key": id_key,
            "supplier_key": supplier_key,
            "statuses": [status_fn(inv) for inv in invoices_data],
        })
        return len(invoices_data)

    strategy["persist"]["update_invoices"] = update_fn
    strategy["persist"]["insert_invoices"] = lambda docs, now: calls["inserts"].append(docs)

    original = sync_core.get_strategy
    sync_core.get_strategy = lambda flow: strategy

    try:
        result = sync_core.sync_invoices_window(
            supplier_id="901977243",
            flow="GP",
            window_start=datetime(2024, 1, 1),
            window_end=datetime(2024, 1, 31),
            fetch_fn=lambda endpoint, param=None: {"invoices": invoices},
            existing_ids_fn=lambda *a, **k: set(existing_ids),
            commit_fn=lambda: None,
            log_sync_fn=lambda **kwargs: None,
            now=datetime(2026, 8, 6, 12, 0, 0),
        )
    finally:
        sync_core.get_strategy = original

    return result, calls


class TestResolveStatus(unittest.TestCase):

    def test_gp_copies_source_status(self):
        self.assertEqual(
            "Historico",
            gp_transform.resolve_status({"status": "Historico"}),
        )

    def test_bc_historical_when_remaining_amount_is_zero(self):
        self.assertEqual(
            "Historico",
            bc_transform.resolve_status({"Remaining_Amt_LCY": 0}),
        )

    def test_bc_open_when_remaining_amount_is_positive(self):
        self.assertEqual(
            "Abierto",
            bc_transform.resolve_status({"Remaining_Amt_LCY": 1500}),
        )


class TestWindowReconcilesExistingStatus(unittest.TestCase):

    def test_existing_invoice_is_forwarded_to_update(self):
        invoices = [
            {"invoiceId": "FE5", "vendor": "901977243", "status": "Historico"},
            {"invoiceId": "FE6", "vendor": "901977243", "status": "Abierto"},
        ]

        result, calls = run_window(invoices, existing_ids=["FE5"])

        self.assertEqual(result["inserted"], 1)
        self.assertEqual(len(calls["updates"]), 1)
        self.assertEqual(["FE5"], [inv["invoiceId"] for inv in calls["updates"][0]["invoices"]])
        self.assertEqual("invoiceId", calls["updates"][0]["id_key"])
        self.assertEqual("vendor", calls["updates"][0]["supplier_key"])
        self.assertEqual(["Historico"], calls["updates"][0]["statuses"])

    def test_update_runs_even_when_there_are_no_new_invoices(self):
        invoices = [
            {"invoiceId": "FE5", "vendor": "901977243", "status": "Historico"},
        ]

        result, calls = run_window(invoices, existing_ids=["FE5"])

        self.assertEqual(result["status"], "NoNewRecords")
        self.assertEqual(len(calls["updates"]), 1)
        self.assertEqual(["FE5"], [inv["invoiceId"] for inv in calls["updates"][0]["invoices"]])

    def test_no_existing_invoices_does_not_call_update(self):
        invoices = [
            {"invoiceId": "FE6", "vendor": "901977243", "status": "Abierto"},
        ]

        result, calls = run_window(invoices, existing_ids=[])

        self.assertEqual(result["inserted"], 1)
        self.assertEqual([], calls["updates"])


class TestPersistUpdateInvoices(unittest.TestCase):

    def setUp(self):
        self.mock_frappe = MagicMock()
        persist_adapter.frappe = self.mock_frappe

    def _run(self, invoices, local_rows):
        self.mock_frappe.get_all.return_value = local_rows
        return persist_adapter.update_invoices(
            invoices,
            "invoiceId",
            "vendor",
            lambda inv: inv.get("status"),
        )

    def test_changed_status_updates_the_local_row(self):
        updated = self._run(
            [{"invoiceId": "FE5", "vendor": "901977243", "status": "Historico"}],
            [{"name": "FE5:901977243", "invoice_id": "FE5",
              "supplier": "901977243", "status": "Abierto"}],
        )

        self.assertEqual(1, updated)
        self.mock_frappe.db.set_value.assert_called_once_with(
            "qp_SP_PurchaseInvoice", "FE5:901977243", "status", "Historico"
        )

    def test_unchanged_status_is_not_written(self):
        updated = self._run(
            [{"invoiceId": "FE5", "vendor": "901977243", "status": "Historico"}],
            [{"name": "FE5:901977243", "invoice_id": "FE5",
              "supplier": "901977243", "status": "Historico"}],
        )

        self.assertEqual(0, updated)
        self.mock_frappe.db.set_value.assert_not_called()

    def test_legacy_hashed_name_is_reconciled(self):
        updated = self._run(
            [{"invoiceId": "EA2026-003524", "vendor": "900162414", "status": "Historico"}],
            [{"name": "abc123", "invoice_id": "EA2026-003524",
              "supplier": "900162414", "status": "Abierto"}],
        )

        self.assertEqual(1, updated)
        self.mock_frappe.db.set_value.assert_called_once_with(
            "qp_SP_PurchaseInvoice", "abc123", "status", "Historico"
        )

    def test_source_without_status_is_ignored(self):
        updated = self._run(
            [{"invoiceId": "FE5", "vendor": "901977243", "status": None}],
            [{"name": "FE5:901977243", "invoice_id": "FE5",
              "supplier": "901977243", "status": "Abierto"}],
        )

        self.assertEqual(0, updated)
        self.mock_frappe.db.set_value.assert_not_called()

    def test_empty_input_is_safe(self):
        self.assertEqual(0, persist_adapter.update_invoices([], "invoiceId", "vendor", None))
        self.mock_frappe.db.set_value.assert_not_called()


class TestOldestOpenInvoice(unittest.TestCase):

    def setUp(self):
        self.mock_frappe = MagicMock()
        filter_adapter.frappe = self.mock_frappe

    def test_queries_oldest_open_invoice(self):
        self.mock_frappe.db.get_list.return_value = ["2026-09-25"]

        oldest = filter_adapter.get_oldest_open_invoice(
            "qp_SP_PurchaseInvoice", "901977243", "create_date"
        )

        self.assertEqual("2026-09-25", oldest)
        filters = self.mock_frappe.db.get_list.call_args[1]["filters"]
        self.assertEqual("Abierto", filters["status"])
        self.assertEqual(["is", "set"], filters["create_date"])

    def test_returns_none_without_open_invoices(self):
        self.mock_frappe.db.get_list.return_value = []

        oldest = filter_adapter.get_oldest_open_invoice(
            "qp_SP_PurchaseInvoice", "901977243", "create_date"
        )

        self.assertIsNone(oldest)


class TestResolveStartIncludesOpenInvoices(unittest.TestCase):

    def setUp(self):
        from qp_supplier_front.uses_cases.purchase_invoice import sync_by_supplier
        self.mod = sync_by_supplier

    def _strategy(self):
        return {"doctype": "qp_SP_PurchaseInvoice", "db_fields": {"order_field": "create_date"}}

    def test_on_demand_start_goes_back_to_oldest_open(self):
        with patch.object(self.mod, "get_strategy", return_value=self._strategy()), \
             patch.object(self.mod, "get_initial_sync_date", return_value=datetime(2024, 1, 1)), \
             patch.object(self.mod, "get_checkpoint", return_value="2026-12-01"), \
             patch.object(self.mod, "get_last_creation", return_value="2026-12-01"), \
             patch.object(self.mod, "get_oldest_open_invoice", return_value="2026-09-25"), \
             patch.object(self.mod, "resolve_on_demand_start", return_value=datetime(2026, 12, 1)):
            start = self.mod._resolve_start(
                "901977243", "GP", "on_demand", datetime(2026, 12, 10)
            )

        self.assertEqual(datetime(2026, 9, 25), start)

    def test_incremental_start_goes_back_to_oldest_open(self):
        with patch.object(self.mod, "get_strategy", return_value=self._strategy()), \
             patch.object(self.mod, "get_initial_sync_date", return_value=datetime(2024, 1, 1)), \
             patch.object(self.mod, "get_checkpoint", return_value="2026-12-01"), \
             patch.object(self.mod, "get_oldest_open_invoice", return_value="2026-09-25"):
            start = self.mod._resolve_start(
                "901977243", "GP", "incremental", datetime(2026, 12, 10)
            )

        self.assertEqual(datetime(2026, 9, 25), start)

    def test_start_is_kept_when_there_are_no_open_invoices(self):
        with patch.object(self.mod, "get_strategy", return_value=self._strategy()), \
             patch.object(self.mod, "get_initial_sync_date", return_value=datetime(2024, 1, 1)), \
             patch.object(self.mod, "get_checkpoint", return_value="2026-12-01"), \
             patch.object(self.mod, "get_last_creation", return_value="2026-12-01"), \
             patch.object(self.mod, "get_oldest_open_invoice", return_value=None), \
             patch.object(self.mod, "resolve_on_demand_start", return_value=datetime(2026, 12, 1)):
            start = self.mod._resolve_start(
                "901977243", "GP", "on_demand", datetime(2026, 12, 10)
            )

        self.assertEqual(datetime(2026, 12, 1), start)


if __name__ == "__main__":
    unittest.main()
