# -*- coding: utf-8 -*-
"""Regression: approving a documenteme invoice (BCC) clears its assignment.

Covers: real mark_registered / mark_duplicate_registered, simulation memory,
read-path visibility (restricted lose it, see-all keep it), failure isolation
and the collection flow not being affected.
"""
import sys
import unittest
from unittest.mock import MagicMock, patch

for _name in ("frappe", "frappe.utils", "frappe.model", "frappe.model.document"):
    sys.modules[_name] = MagicMock()

from qp_supplier_front.services.documenteme_access import (  # noqa: E402
    can_see_all_documenteme,
    get_assigned_sync_line_names,
    get_assigned_sync_lines_filters,
)
from qp_supplier_front.resources.documenteme import _approve_base as base  # noqa: E402
from qp_supplier_front.simulation.store import MemoryStore  # noqa: E402
from qp_supplier_front.simulation import documents_memory as mem  # noqa: E402
from qp_supplier_front.infrastructure.adapters.data_facade import DataFacade  # noqa: E402
from qp_supplier_front.resources.collection_accounts import (  # noqa: E402
    _collection_invoice_base as col,
)


class _Line(object):
    def __init__(self):
        self.assigned_to = "old@x"
        self.assigned_users = [{"user": "old@x"}]
        self.saved = 0

    def set(self, field, value):
        if field == "assigned_users":
            self.assigned_users = list(value)
        else:
            setattr(self, field, value)

    def save(self, ignore_permissions=False):
        self.saved += 1


def _real_mark(method, get_doc=None):
    line = _Line()
    frappe_mock = MagicMock()
    frappe_mock.db.exists.return_value = True
    frappe_mock.get_doc.side_effect = get_doc or (lambda *a, **k: line)
    doc = {"name": "FAC1", "document_sync_line": "NIT:FAC1", "nvfac_esta": "V"}
    with patch.object(base, "frappe", frappe_mock), \
         patch.object(base, "resolve_open_alerts"), \
         patch.object(base, "insert_alert"), \
         patch("qp_supplier_front.infrastructure.adapters.timeline_adapter."
               "RealTimelineAdapter", return_value=MagicMock()):
        if method == "registered":
            base.mark_registered(doc, "123")
        else:
            base.mark_duplicate_registered(doc, "dup", "2026-01-01 00:00:00")
    return line, doc, frappe_mock


class TestRealClear(unittest.TestCase):
    def test_mark_registered_really_clears(self):
        line, doc, _ = _real_mark("registered")
        self.assertIsNone(line.assigned_to)
        self.assertEqual([], line.assigned_users)
        self.assertEqual(1, line.saved)
        self.assertEqual("BCC", doc["nvfac_esta"])

    def test_duplicate_really_clears(self):
        line, doc, _ = _real_mark("duplicate")
        self.assertIsNone(line.assigned_to)
        self.assertEqual([], line.assigned_users)

    def test_clear_failure_does_not_raise_nor_alert_error(self):
        def boom(*a, **k):
            raise RuntimeError("boom")
        line, doc, frappe_mock = _real_mark("registered", get_doc=boom)
        self.assertEqual("BCC", doc["nvfac_esta"])
        frappe_mock.log_error.assert_called_once()


def _store():
    store = MemoryStore()
    sl = "NIT:FAC1"
    store.insert("qp_SP_DocumentSyncLine", {"name": sl, "assigned_to": "a@x"})
    store.insert("qp_SP_SyncLineAssignedUser", {
        "name": "ASG1", "parent": sl,
        "parenttype": "qp_SP_DocumentSyncLine", "user": "a@x"})
    store.insert("qp_SP_SyncLineAssignedUser", {
        "name": "OTHER", "parent": "NIT:OTHER",
        "parenttype": "qp_SP_DocumentSyncLine", "user": "z@x"})
    store.insert("qp_SP_DocumentDetail", {
        "name": sl, "nvfac_nume": "FAC1", "nvfac_esta": "V",
        "document_sync_line": sl})
    return store, sl


class TestMemoryAndVisibility(unittest.TestCase):
    def test_memory_clear_and_visibility(self):
        for method in ("memory_mark_registered",
                       "memory_mark_duplicate_registered"):
            store, sl = _store()
            doc = {"name": sl, "document_sync_line": sl}
            if method == "memory_mark_registered":
                mem.memory_mark_registered(store, doc)
            else:
                mem.memory_mark_duplicate_registered(store, doc, "dup", None)
            self.assertIsNone(store.get_value(
                "qp_SP_DocumentSyncLine", sl, "assigned_to"))
            self.assertEqual(0, store.count(
                "qp_SP_SyncLineAssignedUser", {"parent": sl}))
            self.assertEqual(1, store.count(
                "qp_SP_SyncLineAssignedUser", {"parent": "NIT:OTHER"}))
            facade = DataFacade(store=store)
            names = get_assigned_sync_line_names("a@x", data=facade)
            self.assertEqual([], names)
            self.assertEqual(
                {"document_sync_line": ["in", []]},
                get_assigned_sync_lines_filters(
                    ["Administrador Sede Documenteme"], "a@x", lambda u: names),
            )
            self.assertEqual(
                {"document_sync_line": ["in", []]},
                get_assigned_sync_lines_filters(
                    ["Administrador Compras Documenteme"], "a@x",
                    lambda u: names),
            )
            for see_all in (["Administrador Documenteme"], ["Administrator"]):
                self.assertTrue(can_see_all_documenteme(see_all))
                self.assertEqual(
                    {}, get_assigned_sync_lines_filters(
                        see_all, "x", lambda u: names))


class TestCollectionUnaffected(unittest.TestCase):
    def test_collection_mark_registered_does_not_clear(self):
        with patch.object(base, "clear_document_assignment") as clear:
            frappe_mock = MagicMock()
            with patch.object(col, "frappe", frappe_mock):
                col.mark_registered({"name": "PI1"}, "123")
            clear.assert_not_called()
            args = frappe_mock.db.set_value.call_args[0]
            self.assertEqual(("qp_status", "BCC"), (args[2], args[3]))


if __name__ == "__main__":
    unittest.main()
