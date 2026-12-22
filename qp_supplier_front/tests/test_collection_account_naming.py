# -*- coding: utf-8 -*-
"""
tests/test_collection_account_naming.py
=======================================
Reglas del numero de factura de la cuenta de cobro:
- nvfac_nume obligatorio en qp_SP_CollectionAccounts (se recorta).
- name unico compuesto NIT:numero de factura (el numero se repite entre
  proveedores, el NIT desambigua).
- La factura de compra hereda nvfac_nume de la cuenta (numero de factura
  proveedor).
- La vista de cuentas de cobro muestra solo el numero, nunca el name
  compuesto.
"""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import jinja2

from qp_supplier_front.uses_cases.collection_invoices import naming

APP_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)


def _controller():
    from qp_supplier_front.qp_supplier_front.doctype.qp_sp_collectionaccounts import (
        qp_sp_collectionaccounts as controller,
    )
    return controller


class _FakeDoc(dict):
    def __init__(self, **kwargs):
        super(_FakeDoc, self).__init__(**kwargs)
        self.name = None

    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError:
            raise AttributeError(key)

    def __setattr__(self, key, value):
        self[key] = value

    def get(self, key, default=None):
        return dict.get(self, key, default)

    def is_new(self):
        return True


class TestCollectionAccountNaming(unittest.TestCase):

    def test_nombre_compuesto_por_nit_y_numero_de_factura(self):
        self.assertEqual(
            naming.build_collection_account_name("900123", " FAC-9 "),
            "900123:FAC-9",
        )

    def test_mismo_numero_en_otro_proveedor_no_colisiona(self):
        first = naming.build_collection_account_name("900123", "FAC-9")
        second = naming.build_collection_account_name("800456", "FAC-9")
        self.assertNotEqual(first, second)

    def test_numero_vacio_no_genera_nombre(self):
        self.assertEqual(
            naming.build_collection_account_name("900123", "   "), ""
        )

    def test_autoname_usa_nit_y_numero_de_factura(self):
        controller = _controller()
        doc = _FakeDoc(supplier_id="SUP-1", nvfac_nume=" FAC-9 ")
        fake_frappe = MagicMock()
        fake_frappe.db.get_value.return_value = "900123"

        with patch.object(controller, "frappe", fake_frappe):
            controller.qp_SP_CollectionAccounts.autoname(doc)

        self.assertEqual(doc.name, "900123:FAC-9")
        fake_frappe.db.get_value.assert_called_once_with(
            "Supplier", "SUP-1", "tax_id"
        )

    def test_validate_exige_numero_de_factura_en_cuenta_nueva(self):
        controller = _controller()
        doc = _FakeDoc(supplier_id="SUP-1", nvfac_nume="   ")
        fake_frappe = MagicMock()
        fake_frappe.throw.side_effect = ValueError("missing number")

        with patch.object(controller, "frappe", fake_frappe):
            with self.assertRaises(ValueError):
                controller.qp_SP_CollectionAccounts.validate(doc)

        self.assertEqual(doc.get("nvfac_nume"), "")
        fake_frappe.throw.assert_called_once_with(
            "El número de factura es obligatorio."
        )


class TestPurchaseInvoiceInheritsInvoiceNumber(unittest.TestCase):

    def test_factura_toma_nvfac_nume_de_la_cuenta(self):
        from qp_supplier_front.resources.collection_accounts import (
            collection_accounts as resource,
        )

        inserted = []
        set_calls = []

        class _FakeInvoice(object):
            def __init__(self):
                self.name = "PI-HASH-1"

            def insert(self, ignore_permissions=False):
                inserted.append(self)
                return self

        def new_doc(doctype):
            self.assertEqual(doctype, "qp_SP_PurchaseInvoice")
            return _FakeInvoice()

        def get_value(doctype, filters_or_name, field=None, as_dict=False):
            if doctype == "qp_SP_PurchaseInvoice":
                return None
            if doctype == "Supplier":
                return "900123"
            if doctype == "Purchase Order":
                return {"grand_total": 500000, "currency": "COP"}
            return None

        def set_value(doctype, name, field, value):
            set_calls.append((doctype, name, field, value))

        fake_frappe = SimpleNamespace(
            db=SimpleNamespace(get_value=get_value, set_value=set_value),
            new_doc=new_doc,
            utils=SimpleNamespace(nowdate=lambda: "2026-12-22"),
        )
        values = {
            "supplier_id": "SUP-1",
            "purchase_order": "PO-1",
            "amount_payable": 100000,
            "creation_date": "2026-12-22",
            "docs": None,
            "nvfac_nume": "FAC-9",
        }
        account = SimpleNamespace(
            name="900123:FAC-9",
            get=lambda key, default=None: values.get(key, default),
        )

        with patch.object(resource, "frappe", fake_frappe):
            pi_name = resource.create_purchase_invoice_for_collection_account(
                account
            )

        self.assertEqual(pi_name, "PI-HASH-1")
        self.assertEqual(inserted[0].nvfac_nume, "FAC-9")
        self.assertNotIn(
            ("qp_SP_PurchaseInvoice", "PI-HASH-1", "nvfac_nume", "PI-HASH-1"),
            set_calls,
        )
        self.assertIn(
            ("qp_SP_CollectionAccounts", "900123:FAC-9",
             "purchase_invoice", "PI-HASH-1"),
            set_calls,
        )


def _render_accounts(accounts):
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(APP_ROOT),
        autoescape=False,
    )
    template = env.get_template(
        "qp_supplier_front/templates/list/collection_accounts/list.html"
    )
    frappe = SimpleNamespace(
        format_date=lambda value, fmt=None: "22/12/2026",
        format_value=lambda value, fieldtype=None, currency=None: str(value),
    )
    return template.render(
        collection_accounts=accounts,
        show_result=True,
        frappe=frappe,
    )


def _account_row(name="900123:FAC-9", nvfac_nume="FAC-9"):
    return {
        "name": name,
        "nvfac_nume": nvfac_nume,
        "purchase_order": "PO-1",
        "status": "Borrador",
        "creation_date": "2026-12-22",
        "total_due": 500000,
        "available_amount": 400000,
        "amount_payable": 100000,
    }


class TestCollectionAccountListView(unittest.TestCase):

    def test_vista_muestra_numero_de_factura_no_el_name_compuesto(self):
        html = _render_accounts([_account_row()])
        self.assertIn("FAC-9", html)
        self.assertNotIn("900123:FAC-9", html)

    def test_vista_legacy_sin_numero_muestra_el_name(self):
        html = _render_accounts([
            _account_row(name="hash-legacy", nvfac_nume="")
        ])
        self.assertIn("hash-legacy", html)

    def test_index_del_listado_solicita_nvfac_nume(self):
        path = os.path.join(
            APP_ROOT, "qp_supplier_front", "www", "monitor",
            "collection_account", "index.py",
        )
        with open(path, "r") as handler:
            content = handler.read()
        self.assertIn('"nvfac_nume"', content)

    def test_creacion_pide_y_envia_numero_de_factura(self):
        base = os.path.join(
            APP_ROOT, "qp_supplier_front", "www", "monitor",
            "collection_account",
        )
        with open(os.path.join(base, "new.html"), "r") as handler:
            html = handler.read()
        with open(os.path.join(base, "new.js"), "r") as handler:
            js = handler.read()
        self.assertIn('id="nvfac_nume"', html)
        self.assertIn("El número de factura es obligatorio.", js)
        self.assertIn("nvfac_nume: invoiceNumber", js)

    def test_creacion_muestra_blackscreen_mientras_envia(self):
        base = os.path.join(
            APP_ROOT, "qp_supplier_front", "www", "monitor",
            "collection_account",
        )
        with open(os.path.join(base, "new.html"), "r") as handler:
            html = handler.read()
        with open(os.path.join(base, "new.js"), "r") as handler:
            js = handler.read()
        with open(os.path.join(base, "new.css"), "r") as handler:
            css = handler.read()
        self.assertIn('id="collection-account-loading"', html)
        self.assertIn("collection-account-loading", css)
        self.assertIn("position: fixed", css)
        self.assertIn('toggleClass("is-visible", isLoading)', js)
        self.assertIn("setLoading(true)", js)
        self.assertIn("setLoading(false)", js)
