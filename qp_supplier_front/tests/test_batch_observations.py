# -*- coding: utf-8 -*-
"""
test_batch_observations.py
==========================
Pruebas de las observaciones en lote para facturas documenteme y collection:

- resources/documenteme/timeline.py::add_batch_comment
- resources/collection_accounts/comments.py::add_batch_comment

Cubre la ruta real (frappe mockeado, sin base) y la ruta de simulacion
(DataFacade sobre MemoryStore).

Ejecutar con: python -m unittest qp_supplier_front.tests.test_batch_observations -v
"""
import json
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

_SHARED_RESPONSE = {}


def _make_frappe():
    frappe = types.ModuleType("frappe")
    utils = types.ModuleType("frappe.utils")
    utils.get_fullname = lambda user: "Admin Name"
    frappe.utils = utils

    def _whitelist(*args, **kwargs):
        def decorator(fn):
            return fn
        return decorator

    frappe.whitelist = _whitelist
    frappe.response = _SHARED_RESPONSE
    frappe.db = MagicMock()
    frappe.log_error = MagicMock()
    frappe.get_traceback = MagicMock(return_value="tb")
    frappe.get_roles = MagicMock(return_value=["Administrador Documenteme"])
    frappe.session = MagicMock()
    frappe.session.user = "admin@example.com"
    frappe.get_all = MagicMock(return_value=[])
    frappe.generate_hash = MagicMock(return_value="HASH001")
    frappe.parse_json = lambda value: (
        json.loads(value) if isinstance(value, str) else value
    )
    return frappe, utils


_FRAPPE, _UTILS = _make_frappe()
sys.modules["frappe"] = _FRAPPE
sys.modules["frappe.utils"] = _UTILS
sys.modules.setdefault("requests", MagicMock())

from qp_supplier_front.resources.documenteme import timeline as dm_timeline  # noqa: E402
from qp_supplier_front.resources.collection_accounts import comments as co_comments  # noqa: E402
from qp_supplier_front.infrastructure.adapters.data_facade import DataFacade  # noqa: E402
from qp_supplier_front.simulation.store import MemoryStore  # noqa: E402


def _sql_side_effect(query, params=None):
    if str(query).lstrip().upper().startswith("SELECT"):
        return [[0]]
    return None


def _reset_frappe():
    _SHARED_RESPONSE.clear()
    _FRAPPE.db = MagicMock()
    _FRAPPE.db.sql.side_effect = _sql_side_effect
    _FRAPPE.log_error = MagicMock()
    _FRAPPE.get_traceback = MagicMock(return_value="tb")
    _FRAPPE.get_roles = MagicMock(return_value=["Administrador Documenteme"])
    _FRAPPE.session = MagicMock()
    _FRAPPE.session.user = "admin@example.com"
    _FRAPPE.get_all = MagicMock(return_value=[])
    _FRAPPE.generate_hash = MagicMock(return_value="HASH001")
    _FRAPPE.utils.get_fullname = lambda user: "Admin Name"


def _response():
    return dict(_SHARED_RESPONSE).get("message") or {}


def _seed_detail(store, name, sync_line=None):
    row = {"name": name, "nvfac_esta": "E"}
    if sync_line:
        row["document_sync_line"] = sync_line
    store.insert("qp_SP_DocumentDetail", row)


def _seed_purchase_invoice(store, name):
    store.insert("qp_SP_PurchaseInvoice", {
        "name": name,
        "qp_sync_flow": "COLLECTION",
        "qp_status": "E",
    })


class TestDocumentemeBatchCommentMemory(unittest.TestCase):

    def setUp(self):
        _reset_frappe()
        self.store = MemoryStore()
        _seed_detail(self.store, "D1")
        _seed_detail(self.store, "D2")
        self.facade = DataFacade(store=self.store)

    def _call(self, doc_names, comment):
        with patch.object(
            dm_timeline.runtime, "resolve", return_value={"data": self.facade}
        ):
            dm_timeline.add_batch_comment(json.dumps(doc_names), comment)
        return _response()

    def test_agrega_la_misma_observacion_a_varias_facturas(self):
        message = self._call(["D1", "D2", "D1"], "Revisar cantidad")
        self.assertEqual(message["status"], 200)
        self.assertEqual(message["data"]["count"], 2)
        self.assertEqual(message["data"]["updated"], ["D1", "D2"])

        comments_d1 = self.facade.timeline.get_comments("D1")
        comments_d2 = self.facade.timeline.get_comments("D2")
        self.assertEqual(len(comments_d1), 1)
        self.assertEqual(len(comments_d2), 1)
        self.assertEqual(comments_d1[0]["message"], "Revisar cantidad")
        self.assertEqual(comments_d2[0]["message"], "Revisar cantidad")
        self.assertEqual(comments_d1[0]["entry_by"], "Administrator")
        self.assertEqual(
            comments_d1[0]["entry_date"], comments_d2[0]["entry_date"]
        )

    def test_comentario_vacio(self):
        message = self._call(["D1"], "   ")
        self.assertEqual(message["status"], 400)
        self.assertEqual(message["msg"], "El comentario no puede estar vacío")
        self.assertEqual(self.facade.timeline.get_comments("D1"), [])

    def test_lote_vacio(self):
        message = self._call([], "Revisar")
        self.assertEqual(message["status"], 400)
        self.assertEqual(message["msg"], "Seleccione al menos una factura")

    def test_documento_inexistente_no_escribe_nada(self):
        message = self._call(["D1", "NOEXISTE"], "Revisar")
        self.assertEqual(message["status"], 403)
        self.assertEqual(
            message["msg"], "No tiene acceso a una o más facturas seleccionadas"
        )
        self.assertEqual(self.facade.timeline.get_comments("D1"), [])

    def test_respeta_acceso_por_asignacion(self):
        _reset_frappe()
        _FRAPPE.get_roles.return_value = ["Administrador Sede Documenteme"]
        store = MemoryStore()
        _seed_detail(store, "D1", sync_line="SYNC1")
        _seed_detail(store, "D2", sync_line="SYNC2")
        facade = DataFacade(store=store)
        with patch(
            "qp_supplier_front.services.documenteme_access.get_assigned_sync_line_names",
            return_value=["SYNC1"],
        ), patch.object(
            dm_timeline.runtime, "resolve", return_value={"data": facade}
        ):
            dm_timeline.add_batch_comment(json.dumps(["D1", "D2"]), "Revisar")
        message = _response()
        self.assertEqual(message["status"], 403)
        self.assertEqual(facade.timeline.get_comments("D1"), [])


class TestDocumentemeBatchCommentReal(unittest.TestCase):

    def setUp(self):
        _reset_frappe()
        self.facade = None

    def _call(self, doc_names, comment):
        _FRAPPE.get_all.return_value = [
            {"name": name} for name in doc_names
        ]
        with patch.object(
            dm_timeline.runtime, "resolve", return_value={"data": None}
        ):
            dm_timeline.add_batch_comment(json.dumps(doc_names), comment)
        return _response()

    def test_escribe_una_fila_por_factura_y_un_solo_commit(self):
        message = self._call(["D1", "D2"], "Revisar monto")
        self.assertEqual(message["status"], 200)
        self.assertEqual(message["data"]["count"], 2)
        inserts = [
            call for call in _FRAPPE.db.sql.call_args_list
            if str(call[0][0]).lstrip().upper().startswith("INSERT")
        ]
        self.assertEqual(len(inserts), 2)
        for call in inserts:
            self.assertIn("Revisar monto", call[0][1])
        _FRAPPE.db.commit.assert_called_once()

    def test_error_en_una_factura_hace_rollback(self):
        class _FailingAdapter(object):
            calls = 0

            def add_comment(self, doc_name, comment, **kwargs):
                _FailingAdapter.calls += 1
                if _FailingAdapter.calls == 2:
                    raise RuntimeError("boom")
                return {}

        with patch.object(
            dm_timeline, "RealTimelineAdapter", return_value=_FailingAdapter()
        ):
            message = self._call(["D1", "D2"], "Revisar monto")
        self.assertEqual(message["status"], 500)
        self.assertTrue(_FRAPPE.db.rollback.called)
        _FRAPPE.db.commit.assert_not_called()


class TestCollectionBatchCommentMemory(unittest.TestCase):

    def setUp(self):
        _reset_frappe()
        self.store = MemoryStore()
        _seed_purchase_invoice(self.store, "PI1")
        _seed_purchase_invoice(self.store, "PI2")
        self.facade = DataFacade(store=self.store)

    def _call(self, doc_names, comment):
        with patch.object(
            co_comments.runtime, "resolve", return_value={"data": self.facade}
        ):
            co_comments.add_batch_comment(json.dumps(doc_names), comment)
        return _response()

    def _comments(self, doc_name):
        return self.facade.get_all(
            "qp_SP_PurchaseInvoiceComment",
            filters={"parent": doc_name},
            fields=["message", "entry_by", "entry_date"],
        )

    def test_agrega_la_misma_observacion_a_varias_facturas(self):
        message = self._call(["PI1", "PI2", "PI1"], "Revisar cantidad")
        self.assertEqual(message["status"], 200)
        self.assertEqual(message["data"]["count"], 2)
        self.assertEqual(message["data"]["updated"], ["PI1", "PI2"])
        c1 = self._comments("PI1")
        c2 = self._comments("PI2")
        self.assertEqual(len(c1), 1)
        self.assertEqual(len(c2), 1)
        self.assertEqual(c1[0]["message"], "Revisar cantidad")
        self.assertEqual(c2[0]["message"], "Revisar cantidad")
        self.assertEqual(c1[0]["entry_date"], c2[0]["entry_date"])

    def test_comentario_vacio(self):
        message = self._call(["PI1"], "  ")
        self.assertEqual(message["status"], 400)
        self.assertEqual(message["msg"], "El comentario no puede estar vacío")
        self.assertEqual(self._comments("PI1"), [])

    def test_lote_vacio(self):
        message = self._call([], "Revisar")
        self.assertEqual(message["status"], 400)
        self.assertEqual(message["msg"], "Seleccione al menos una factura")

    def test_documento_inexistente_no_escribe_nada(self):
        message = self._call(["PI1", "NOEXISTE"], "Revisar")
        self.assertEqual(message["status"], 400)
        self.assertEqual(
            message["msg"], "Una o más facturas seleccionadas no existen"
        )
        self.assertEqual(self._comments("PI1"), [])


class TestCollectionBatchCommentReal(unittest.TestCase):

    def setUp(self):
        _reset_frappe()

    def _call(self, doc_names, comment):
        _FRAPPE.get_all.return_value = [
            {"name": name} for name in doc_names
        ]
        with patch.object(
            co_comments.runtime, "resolve", return_value={"data": None}
        ):
            co_comments.add_batch_comment(json.dumps(doc_names), comment)
        return _response()

    def test_escribe_una_fila_por_factura_y_un_solo_commit(self):
        message = self._call(["PI1", "PI2"], "Revisar monto")
        self.assertEqual(message["status"], 200)
        self.assertEqual(message["data"]["count"], 2)
        inserts = [
            call for call in _FRAPPE.db.sql.call_args_list
            if str(call[0][0]).lstrip().upper().startswith("INSERT")
        ]
        self.assertEqual(len(inserts), 2)
        for call in inserts:
            self.assertIn("Revisar monto", call[0][1])
        _FRAPPE.db.commit.assert_called_once()

    def test_error_en_una_factura_hace_rollback(self):
        calls = {"count": 0}

        def _failing_insert(doc_name, row):
            calls["count"] += 1
            if calls["count"] == 2:
                raise RuntimeError("boom")

        with patch.object(
            co_comments, "_insert_comment_row", side_effect=_failing_insert
        ):
            message = self._call(["PI1", "PI2"], "Revisar monto")
        self.assertEqual(message["status"], 500)
        self.assertTrue(_FRAPPE.db.rollback.called)
        _FRAPPE.db.commit.assert_not_called()


class TestCollectionBatchCommentAccess(unittest.TestCase):

    def setUp(self):
        _reset_frappe()
        self.store = MemoryStore()
        _seed_purchase_invoice(self.store, "PI1")
        _seed_purchase_invoice(self.store, "PI2")
        self.store.insert("qp_SP_PurchaseInvoiceAssignedUser", {
            "name": "ASG-1",
            "parent": "PI1",
            "parenttype": "qp_SP_PurchaseInvoice",
            "user": "sede@x.com",
        })
        self.facade = DataFacade(store=self.store)
        _FRAPPE.get_roles.return_value = [
            "Administrador Sede Documenteme",
        ]
        _FRAPPE.session.user = "sede@x.com"

    def _call(self, doc_names, comment):
        with patch.object(
            co_comments.runtime, "resolve", return_value={"data": self.facade}
        ):
            co_comments.add_batch_comment(json.dumps(doc_names), comment)
        return _response()

    def test_rol_restringido_solo_comenta_facturas_asignadas(self):
        message = self._call(["PI1"], "Revisar")
        self.assertEqual(message["status"], 200)
        comments = self.facade.get_all(
            "qp_SP_PurchaseInvoiceComment",
            filters={"parent": "PI1"},
            fields=["message"],
        )
        self.assertEqual(len(comments), 1)

    def test_rol_restringido_rechaza_lote_con_factura_no_asignada(self):
        message = self._call(["PI1", "PI2"], "Revisar")
        self.assertEqual(message["status"], 403)
        self.assertEqual(
            message["msg"],
            "No tiene acceso a una o m\u00e1s facturas seleccionadas",
        )
        comments = self.facade.get_all(
            "qp_SP_PurchaseInvoiceComment",
            fields=["parent"],
        )
        self.assertEqual(comments, [])


if __name__ == "__main__":
    unittest.main()
