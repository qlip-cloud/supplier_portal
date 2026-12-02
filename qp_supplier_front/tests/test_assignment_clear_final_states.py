# -*- coding: utf-8 -*-
"""Limpieza de asignacion en estados finales de documenteme.

Cubre:
- Rechazo manual (R directo y PR) limpia la asignacion.
- Rechazo automatico (PR) limpia la asignacion.
- Reconciliacion de re-sync a A/R limpia la asignacion.
- Backfill de facturas ya procesadas (A/BCC/R/PR).

Ejecutar con:
python -m pytest qp_supplier_front/tests/test_assignment_clear_final_states.py -v
"""
import json
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.modules["frappe"] = MagicMock()
sys.modules["frappe"].whitelist = lambda *a, **k: (lambda fn: fn)
sys.modules["frappe"].parse_json = lambda value: (
    json.loads(value) if isinstance(value, str) else value
)

from qp_supplier_front.services import document_sync  # noqa: E402
from qp_supplier_front.resources.documenteme import auto_reject  # noqa: E402
from qp_supplier_front.resources.documenteme import _reject_base  # noqa: E402
from qp_supplier_front.simulation import documents_memory as mem  # noqa: E402
from qp_supplier_front.simulation import reject_memory  # noqa: E402
from qp_supplier_front.simulation import seeds  # noqa: E402
from qp_supplier_front.simulation.store import MemoryStore  # noqa: E402
from qp_supplier_front.patches import (  # noqa: E402
    clear_assignment_on_processed_invoices as backfill,
)


class TestReconcileClearsAssignment(unittest.TestCase):

    def _run(self, origin_state, origin_ueve):
        frappe_mock = MagicMock()
        frappe_mock.db.get_value.return_value = {
            "nvfac_esta": "E",
            "nvfac_ueve": "",
            "document_sync_line": "NIT:F1",
        }
        with patch.dict(sys.modules, {"frappe": frappe_mock}), \
             patch.object(
                 document_sync, "_get_existing_detail_name",
                 return_value="NIT:F1"), \
             patch.object(document_sync, "_record_origin_history"), \
             patch.object(
                 document_sync, "_clear_assignment_on_final") as clear:
            document_sync.reconcile_detail_from_line({
                "Nvfac_nume": "F1",
                "Nvpro_ndoc": "NIT",
                "Nvfac_esta": origin_state,
                "Nvfac_ueve": origin_ueve,
            })
        return clear, frappe_mock

    def test_origen_aprobado_limpia(self):
        clear, _ = self._run("A", "033")
        clear.assert_called_once_with("NIT:F1", "NIT:F1")

    def test_origen_rechazado_limpia(self):
        clear, _ = self._run("R", "031")
        clear.assert_called_once_with("NIT:F1", "NIT:F1")

    def test_origen_en_cola_no_limpia(self):
        clear, _ = self._run("E", "030")
        clear.assert_not_called()


class TestMemoryReconcileClearsAssignment(unittest.TestCase):

    def setUp(self):
        self.store = MemoryStore()
        self.name = "999999999:F1"
        self.store.insert("qp_SP_DocumentDetail", {
            "name": self.name,
            "nvfac_nume": "F1",
            "nvpro_ndoc": "999999999",
            "nvfac_esta": "E",
            "document_sync_line": self.name,
        })
        self.store.insert("qp_SP_DocumentSyncLine", {
            "name": self.name,
            "assigned_to": "op@sim.local",
        })
        self.store.insert("qp_SP_SyncLineAssignedUser", {
            "name": "ASG-1",
            "parent": self.name,
            "parenttype": "qp_SP_DocumentSyncLine",
            "user": "op@sim.local",
        })

    def _assert_clear(self):
        self.assertIsNone(self.store.get_value(
            "qp_SP_DocumentSyncLine", self.name, "assigned_to"))
        self.assertEqual(0, self.store.count(
            "qp_SP_SyncLineAssignedUser", filters={"parent": self.name}))

    def test_origen_final_limpia(self):
        for origin, ueve in (("A", "033"), ("R", "031")):
            self.setUp()
            mem._memory_reconcile_detail(self.store, {
                "Nvpro_ndoc": "999999999",
                "Nvfac_nume": "F1",
                "Nvfac_esta": origin,
                "Nvfac_ueve": ueve,
            })
            self._assert_clear()


class TestAutoRejectClearsAssignment(unittest.TestCase):

    def test_mark_pending_limpia(self):
        doc = MagicMock()
        doc.nvfac_esta = "E"
        doc.nvfac_nume = "F1"
        frappe_mock = MagicMock()
        frappe_mock.get_doc.return_value = doc
        with patch.object(auto_reject, "frappe", frappe_mock), \
             patch.object(auto_reject, "initialize_event_schedule"), \
             patch.object(auto_reject, "_clear_assignment") as clear:
            auto_reject._mark_pending([
                {"doc": "D1", "motive": "m", "rule": "R"},
            ])
        clear.assert_called_once_with(doc)


class TestMemoryAutoRejectClearsAssignment(unittest.TestCase):

    def setUp(self):
        self.store = MemoryStore()
        seeds.seed_reject_rule(self.store, "RULE-NO-PO", "no_po")
        seeds.seed_master_setup(
            self.store, auto_approve=1, auto_reject="RULE-NO-PO")
        self.name = "999999999:F1"
        self.store.insert("qp_SP_DocumentDetail", {
            "name": self.name,
            "nvfac_nume": "F1",
            "nvpro_ndoc": "999999999",
            "nvfac_cont": "12345",
            "nvfac_esta": "E",
            "nvfac_ueve": "",
            "nvfac_conv": "2",
            "nvfac_orde": "PO-X",
            "document_sync_line": self.name,
        })
        self.store.insert("qp_SP_DocumentSyncLine", {
            "name": self.name,
            "assigned_to": "op@sim.local",
        })
        self.store.insert("qp_SP_SyncLineAssignedUser", {
            "name": "ASG-1",
            "parent": self.name,
            "parenttype": "qp_SP_DocumentSyncLine",
            "user": "op@sim.local",
        })

    def test_rechazo_automatico_en_memoria_limpia(self):
        with patch(
            "qp_supplier_front.resources.documenteme.runtime"
            ".is_simulation_enabled", return_value=True):
            result = reject_memory.run_reject(
                self.store, doc_names=[self.name])
        self.assertEqual(result["rejected"], ["F1"])
        self.assertIsNone(self.store.get_value(
            "qp_SP_DocumentSyncLine", self.name, "assigned_to"))
        self.assertEqual(0, self.store.count(
            "qp_SP_SyncLineAssignedUser", filters={"parent": self.name}))


class TestManualRejectClearsAssignment(unittest.TestCase):

    def _doc(self, conv):
        doc = MagicMock()
        doc.name = "D1"
        doc.nvfac_esta = "E"
        doc.nvfac_conv = conv
        doc.qp_reject_orig_state = None
        doc.get = lambda key, default=None: {
            "name": "D1", "document_sync_line": "SL-1",
        }.get(key, default)
        return doc

    def _run(self, conv):
        doc = self._doc(conv)
        frappe_mock = MagicMock()
        frappe_mock.get_roles.return_value = ["Administrador Documenteme"]
        frappe_mock.get_doc.return_value = doc
        with patch.object(_reject_base, "frappe", frappe_mock), \
             patch.object(_reject_base, "_clear_assignment") as clear, \
             patch.object(_reject_base, "_release_claimed_receipts"), \
             patch.object(_reject_base, "resolve_open_alerts"), \
             patch.object(_reject_base, "response"), \
             patch(
                 "qp_supplier_front.resources.documenteme.event_job"
                 ".initialize_event_schedule"), \
             patch(
                 "qp_supplier_front.resources.documenteme.event_job"
                 ".schedule_event"):
            _reject_base.run_reject('["D1"]', "motivo", "true", None)
        return clear

    def test_rechazo_contado_directo_limpia(self):
        clear = self._run("1")
        clear.assert_called_once()

    def test_rechazo_credito_en_proceso_limpia(self):
        clear = self._run("2")
        clear.assert_called_once()


class TestBackfillProcessedInvoices(unittest.TestCase):

    def test_backfill_limpia_estados_procesados(self):
        frappe_mock = MagicMock()
        frappe_mock.db.table_exists.return_value = True
        with patch.object(backfill, "frappe", frappe_mock):
            backfill.execute()

        sqls = [call[0][0] for call in frappe_mock.db.sql.call_args_list]
        self.assertEqual(2, len(sqls))
        self.assertIn("UPDATE `tabqp_SP_DocumentSyncLine`", sqls[0])
        self.assertIn("DELETE FROM `tabqp_SP_SyncLineAssignedUser`", sqls[1])
        for sql in sqls:
            self.assertIn("nvfac_esta IN", sql)
        params = [call[0][1] for call in frappe_mock.db.sql.call_args_list]
        self.assertEqual(
            ("BCC", "A", "PR", "R"), tuple(params[0][0]))
        frappe_mock.db.commit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
