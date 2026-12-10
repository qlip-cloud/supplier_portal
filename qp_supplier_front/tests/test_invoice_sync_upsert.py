# -*- coding: utf-8 -*-
"""
test_invoice_sync_upsert.py
===========================
Tests for the status reconciliation of already synced purchase invoices.

The insert path only creates missing rows, so a status changed in the source
(e.g. Abierto -> Historico) never reached the portal. The sync now updates the
source-owned `status` of existing rows and starts its on-demand window at the
oldest locally-open invoice, so older open invoices are re-fetched.

Run with: python3 -m unittest qp_supplier_front/tests/test_invoice_sync_upsert.py -v
"""
import sys
import types
from unittest.mock import MagicMock, patch

mock_frappe = MagicMock()
mock_frappe.whitelist.return_value = lambda fn: fn
sys.modules['frappe'] = mock_frappe

# Stub the qp_authorization import chain (external app not exercised here).
for _name in ("qp_authorization", "qp_authorization.use_case",
              "qp_authorization.use_case.bearer"):
    _module = types.ModuleType(_name)
    _module.__path__ = []
    sys.modules[_name] = _module
_mock_authorize = types.ModuleType("qp_authorization.use_case.bearer.authorize")
_mock_authorize.send_request = MagicMock()
sys.modules[_mock_authorize.__name__] = _mock_authorize

import unittest

from qp_supplier_front.uses_cases.sales_invoices import sync_by_supplier as invoice_sync


INVOICE_DOCTYPE = "qp_SP_PurchaseInvoice"


def source_invoice(invoice_id, vendor, status):
    return {"invoiceId": invoice_id, "vendor": vendor, "status": status}


def local_row(name, invoice_id, supplier, status):
    return {
        "name": name,
        "invoice_id": invoice_id,
        "supplier": supplier,
        "status": status,
    }


class TestUpdateStatus(unittest.TestCase):

    def setUp(self):
        mock_frappe.reset_mock()
        mock_frappe.whitelist.return_value = lambda fn: fn
        invoice_sync.frappe = mock_frappe

    def _mock_local_rows(self, rows):
        mock_frappe.get_all.return_value = rows

    def test_changed_status_is_updated_on_the_local_row(self):
        self._mock_local_rows(
            [local_row("FE5:901977243", "FE5", "901977243", "Abierto")]
        )

        result = {
            "invoices": [source_invoice("FE5", "901977243", "Historico")]
        }

        updated = invoice_sync.update_status(result)

        self.assertEqual(1, updated)
        mock_frappe.db.set_value.assert_called_once_with(
            INVOICE_DOCTYPE, "FE5:901977243", "status", "Historico"
        )

    def test_unchanged_status_is_not_written(self):
        self._mock_local_rows(
            [local_row("FE5:901977243", "FE5", "901977243", "Historico")]
        )

        result = {
            "invoices": [source_invoice("FE5", "901977243", "Historico")]
        }

        updated = invoice_sync.update_status(result)

        self.assertEqual(0, updated)
        mock_frappe.db.set_value.assert_not_called()

    def test_legacy_named_row_is_updated_by_its_real_name(self):
        # Some sites keep rows named by a hash instead of "<id>:<vendor>".
        self._mock_local_rows(
            [local_row("abc123", "EA2026-003524", "900162414", "Abierto")]
        )

        result = {
            "invoices": [source_invoice("EA2026-003524", "900162414", "Historico")]
        }

        updated = invoice_sync.update_status(result)

        self.assertEqual(1, updated)
        mock_frappe.db.set_value.assert_called_once_with(
            INVOICE_DOCTYPE, "abc123", "status", "Historico"
        )

    def test_new_invoice_without_local_row_is_left_to_the_insert_path(self):
        self._mock_local_rows([])

        result = {"invoices": [source_invoice("FE9", "901977243", "Abierto")]}

        updated = invoice_sync.update_status(result)

        self.assertEqual(0, updated)
        mock_frappe.db.set_value.assert_not_called()

    def test_source_without_status_is_ignored(self):
        result = {"invoices": [source_invoice("FE5", "901977243", None)]}

        updated = invoice_sync.update_status(result)

        self.assertEqual(0, updated)
        mock_frappe.get_all.assert_not_called()
        mock_frappe.db.set_value.assert_not_called()

    def test_empty_or_missing_result_is_safe(self):
        self.assertEqual(0, invoice_sync.update_status(None))
        self.assertEqual(0, invoice_sync.update_status({}))
        self.assertEqual(0, invoice_sync.update_status({"invoices": []}))
        mock_frappe.db.set_value.assert_not_called()


class TestGetSyncStart(unittest.TestCase):

    def setUp(self):
        mock_frappe.reset_mock()
        mock_frappe.whitelist.return_value = lambda fn: fn
        invoice_sync.frappe = mock_frappe

    def test_starts_at_the_oldest_open_invoice(self):
        mock_frappe.db.get_list.return_value = ["2026-09-25"]

        start = invoice_sync.get_sync_start("901977243")

        self.assertEqual("2026-09-25", start)
        filters = mock_frappe.db.get_list.call_args[1]["filters"]
        self.assertEqual("901977243", filters["supplier"])
        self.assertEqual("Abierto", filters["status"])

    def test_falls_back_to_last_creation_when_there_are_no_open_invoices(self):
        mock_frappe.db.get_list.return_value = []

        with patch.object(
            invoice_sync, "get_last_creation", return_value="2026-10-19"
        ) as get_last_creation:
            start = invoice_sync.get_sync_start("901977243")

        self.assertEqual("2026-10-19", start)
        get_last_creation.assert_called_once_with(
            INVOICE_DOCTYPE, "901977243", "create_date"
        )


if __name__ == "__main__":
    unittest.main()
