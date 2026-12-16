# -*- coding: utf-8 -*-
"""
tests/test_collection_attachments.py
====================================
Tests de recursos de adjuntos de collection (get_attachments/add_attachment)
en modo memoria, con fallback al documento de la cuenta de cobro.
"""
import os
import unittest
from unittest.mock import MagicMock, patch

from qp_supplier_front.infrastructure.adapters.data_facade import DataFacade
from qp_supplier_front.resources.collection_accounts import (
    attachments as att,
)
from qp_supplier_front.simulation.store import MemoryStore

APP_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", ".."))


class _ResponseCatcher(object):
    def __init__(self):
        self.calls = []

    def __call__(self, status, msg="", data=None):
        self.calls.append({"status": status, "msg": msg, "data": data})


class TestCollectionAttachmentsMemory(unittest.TestCase):

    def setUp(self):
        self.store = MemoryStore()
        self.data = DataFacade(store=self.store)
        self.store.insert("qp_SP_PurchaseInvoice", {
            "name": "PI-1",
            "nvfac_nume": "PI-1",
            "qp_status": "V",
            "qp_sync_flow": "COLLECTION",
            "collection_account": "CA-1",
        })
        self.store.insert("qp_SP_CollectionAccounts", {
            "name": "CA-1",
            "docs": "",
        })
        self.catcher = _ResponseCatcher()
        self.fake_frappe = MagicMock()

    def _call_get(self, doc_name):
        with patch.object(att, "runtime") as runtime_mock, \
                patch.object(att, "frappe", self.fake_frappe), \
                patch.object(att, "response", self.catcher):
            runtime_mock.resolve.return_value = {"data": self.data}
            att.get_attachments(doc_name)
        return self.catcher.calls[-1]

    def _call_add(self, doc_name, file_doc=None, **kwargs):
        with patch.object(att, "runtime") as runtime_mock, \
                patch.object(att, "frappe", self.fake_frappe), \
                patch.object(att, "response", self.catcher), \
                patch.object(att, "_resolve_file", return_value=file_doc):
            runtime_mock.resolve.return_value = {"data": self.data}
            att.add_attachment(doc_name, **kwargs)
        return self.catcher.calls[-1]

    def test_sin_adjuntos_devuelve_lista_vacia(self):
        call = self._call_get("PI-1")
        self.assertEqual(call["status"], 200)
        self.assertEqual(call["data"]["attachments"], [])
        self.assertFalse(call["data"]["has_downloadable"])

    def test_fallback_a_documento_de_cuenta_de_cobro(self):
        self.store.set_value(
            "qp_SP_CollectionAccounts", "CA-1", "docs",
            "/files/factura-cuenta.pdf",
        )
        call = self._call_get("PI-1")
        self.assertEqual(call["status"], 200)
        self.assertTrue(call["data"]["has_downloadable"])
        attachments = call["data"]["attachments"]
        self.assertEqual(attachments[0]["file_name"], "factura-cuenta.pdf")
        self.assertEqual(attachments[0]["file_type"], "PDF")
        self.assertEqual(attachments[0]["file_url"], "/files/factura-cuenta.pdf")

    def test_lista_adjuntos_del_child(self):
        self.store.insert("qp_SP_PurchaseInvoiceDoc", {
            "name": "DOC-1", "parent": "PI-1",
            "parenttype": "qp_SP_PurchaseInvoice",
            "parentfield": "docs_attach",
            "file_name": "soporte.pdf", "file_type": "PDF",
            "file_url": "/files/soporte.pdf", "file_id": "FILE-1",
        })
        call = self._call_get("PI-1")
        self.assertEqual(call["status"], 200)
        self.assertEqual(call["data"]["count"], 1)
        self.assertEqual(call["data"]["non_xml_count"], 1)
        self.assertTrue(call["data"]["has_downloadable"])
        self.assertEqual(
            call["data"]["attachments"][0]["file_name"], "soporte.pdf"
        )

    def test_factura_inexistente_y_sin_nombre(self):
        call = self._call_get("NOEXISTE")
        self.assertEqual(call["status"], 404)
        call = self._call_get("")
        self.assertEqual(call["status"], 400)

    def test_add_attachment_guarda_en_docs_attach_e_es_idempotente(self):
        file_doc = {
            "name": "FILE-NEW",
            "file_name": "nuevo.pdf",
            "file_url": "/files/nuevo.pdf",
            "is_folder": 0,
            "is_private": 0,
            "owner": "Administrator",
        }
        call = self._call_add("PI-1", file_doc=file_doc, file_id="FILE-NEW")
        self.assertEqual(call["status"], 200)
        rows = self.store.query(
            "qp_SP_PurchaseInvoiceDoc",
            filters={"parent": "PI-1"},
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["file_name"], "nuevo.pdf")
        self.assertEqual(rows[0]["file_type"], "PDF")

        call = self._call_add("PI-1", file_doc=file_doc, file_id="FILE-NEW")
        self.assertEqual(call["status"], 200)
        rows = self.store.query(
            "qp_SP_PurchaseInvoiceDoc",
            filters={"parent": "PI-1"},
        )
        self.assertEqual(len(rows), 1)

    def test_add_attachment_validaciones(self):
        call = self._call_add("PI-1", file_doc=None, file_id="NOFILE")
        self.assertEqual(call["status"], 400)
        call = self._call_add("NOEXISTE", file_doc={}, file_id="FILE-1")
        self.assertEqual(call["status"], 404)

        private_doc = {
            "name": "FILE-PRIV",
            "file_name": "privado.pdf",
            "file_url": "/private/privado.pdf",
            "is_folder": 0,
            "is_private": 1,
            "owner": "otro@example.com",
        }
        self.fake_frappe.session.user = "actual@example.com"
        with patch.object(
            self.fake_frappe, "session",
            MagicMock(user="actual@example.com"),
        ):
            call = self._call_add(
                "PI-1", file_doc=private_doc, file_id="FILE-PRIV"
            )
        self.assertEqual(call["status"], 403)

    def test_template_incluye_modal_de_carga(self):
        path = os.path.join(
            APP_ROOT, "qp_supplier_front", "www", "monitor", "collection",
            "index.html",
        )
        with open(path, "r") as handler:
            content = handler.read()
        self.assertIn(
            "templates/modal/upload_invoice_file.html", content
        )


if __name__ == "__main__":
    unittest.main()
