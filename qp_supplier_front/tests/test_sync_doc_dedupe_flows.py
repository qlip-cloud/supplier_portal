# -*- coding: utf-8 -*-
"""Shared dedupe for receipts/orders flows (vendor+source-id identity)."""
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
    def _get_list(doctype, filters=None, fields=None, pluck=None, **kwargs):
        result = []
        for row in rows:
            if not _matches(row, filters):
                continue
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


class TestSharedFlowsDedupe(unittest.TestCase):
    def setUp(self):
        mock_frappe.reset_mock()
        sync_doc.frappe = mock_frappe

    def _get_docs_new(self, payload, rows, req_key, id_key, db_col, doctype):
        mock_frappe.get_list.side_effect = make_get_list(rows)
        return sync_doc.get_docs_new({req_key: payload}, req_key, id_key, db_col, doctype)

    def test_receipt_other_supplier_not_considered_synced(self):
        rows = [{"qp_receipt_id": "V1", "supplier": "000000000"}]
        docs_new = self._get_docs_new(
            [{"vchrnmbr": "V1", "vendor": "901977243"},
             {"vchrnmbr": "V2", "vendor": "901977243"}],
            rows, "payments", "vchrnmbr", "qp_receipt_id", "Purchase Receipt")
        self.assertEqual(["V1", "V2"], [d.get("vchrnmbr") for d in docs_new])

    def test_receipt_same_supplier_is_skipped(self):
        rows = [{"qp_receipt_id": "V1", "supplier": "901977243"}]
        docs_new = self._get_docs_new(
            [{"vchrnmbr": "V1", "vendor": "901977243"},
             {"vchrnmbr": "V2", "vendor": "901977243"}],
            rows, "payments", "vchrnmbr", "qp_receipt_id", "Purchase Receipt")
        self.assertEqual(["V2"], [d.get("vchrnmbr") for d in docs_new])

    def test_order_other_supplier_not_considered_synced(self):
        rows = [{"qp_order_id": "O1", "supplier": "000000000"}]
        docs_new = self._get_docs_new(
            [{"orderId": "O1", "vendor": "901977243"},
             {"orderId": "O2", "vendor": "901977243"}],
            rows, "orders", "orderId", "qp_order_id", "Purchase Order")
        self.assertEqual(["O1", "O2"], [d.get("orderId") for d in docs_new])

    def test_order_same_supplier_is_skipped(self):
        rows = [{"qp_order_id": "O1", "supplier": "901977243"}]
        docs_new = self._get_docs_new(
            [{"orderId": "O1", "vendor": "901977243"},
             {"orderId": "O2", "vendor": "901977243"}],
            rows, "orders", "orderId", "qp_order_id", "Purchase Order")
        self.assertEqual(["O2"], [d.get("orderId") for d in docs_new])


if __name__ == "__main__":
    unittest.main()
