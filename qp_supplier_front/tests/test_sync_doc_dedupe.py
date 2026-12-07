# -*- coding: utf-8 -*-
"""
test_sync_doc_dedupe.py
=======================
Tests for the sync deduplication in services/sync_doc.py.

A document is identified by BOTH its source id (invoiceId, orderId, vchrnmbr)
and its vendor. The same source id can legitimately exist for different
suppliers, so the dedupe must not treat a row owned by another supplier as
already synchronized.

Run with: python3 -m unittest qp_supplier_front/tests/test_sync_doc_dedupe.py -v
"""
import sys
import types
from unittest.mock import MagicMock

mock_frappe = MagicMock()
sys.modules['frappe'] = mock_frappe

# sync_doc imports send_request from qp_authorization (external app not exercised
# here). Stub that import chain so a mocked 'frappe' cannot break its transitive
# imports and the tests run in a plain unittest process.
for _name in ("qp_authorization", "qp_authorization.use_case",
              "qp_authorization.use_case.bearer"):
    _module = types.ModuleType(_name)
    _module.__path__ = []
    sys.modules[_name] = _module
_mock_authorize = types.ModuleType("qp_authorization.use_case.bearer.authorize")
_mock_authorize.send_request = MagicMock()
sys.modules[_mock_authorize.__name__] = _mock_authorize

import unittest

from qp_supplier_front.services import sync_doc



def make_get_list(rows):
    """Minimal frappe.get_list stand-in supporting `["in", values]` filters."""

    def _get_list(doctype, filters=None, fields=None, pluck=None, **kwargs):
        result = []

        for row in rows:
            if not _matches(row, filters):
                continue
            if pluck:
                result.append(row.get(pluck))
            else:
                result.append(dict(row))

        return result

    return _get_list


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


def invoice(invoice_id, vendor):
    return {"invoiceId": invoice_id, "vendor": vendor}


class TestGetDocsNewDedupeBySupplier(unittest.TestCase):

    def setUp(self):
        mock_frappe.reset_mock()
        sync_doc.frappe = mock_frappe

    def _get_docs_new(self, payload, rows):
        mock_frappe.get_list.side_effect = make_get_list(rows)

        result = {"invoices": payload}

        return sync_doc.get_docs_new(
            result, "invoices", "invoiceId", "invoice_id", "qp_SP_PurchaseInvoice"
        )

    def test_invoice_of_other_supplier_is_not_considered_synced(self):
        rows = [{"invoice_id": "FE13", "supplier": "000000000"}]

        docs_new = self._get_docs_new(
            [invoice("FE13", "901977243"), invoice("FE5", "901977243")], rows
        )

        self.assertEqual(["FE13", "FE5"], [doc.get("invoiceId") for doc in docs_new])

    def test_invoice_already_synced_for_same_supplier_is_skipped(self):
        rows = [{"invoice_id": "FE13", "supplier": "901977243"}]

        docs_new = self._get_docs_new(
            [invoice("FE13", "901977243"), invoice("FE5", "901977243")], rows
        )

        self.assertEqual(["FE5"], [doc.get("invoiceId") for doc in docs_new])

    def test_legacy_row_identified_by_invoice_and_supplier_is_skipped(self):
        # Legacy rows may have name == invoiceId, but the supplier column is
        # still authoritative for deduplication.
        rows = [{"invoice_id": "FE13", "supplier": "901977243"}]

        docs_new = self._get_docs_new([invoice("FE13", "901977243")], rows)

        self.assertEqual([], docs_new)

    def test_same_invoice_id_for_two_suppliers_is_synced_for_both(self):
        rows = [{"invoice_id": "FE13", "supplier": "000000000"}]

        docs_new = self._get_docs_new(
            [invoice("FE13", "901977243"), invoice("FE13", "000000000")], rows
        )

        self.assertEqual(["901977243"], [doc.get("vendor") for doc in docs_new])


if __name__ == "__main__":
    unittest.main()
