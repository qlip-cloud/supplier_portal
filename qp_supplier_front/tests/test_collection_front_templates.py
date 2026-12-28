# -*- coding: utf-8 -*-
"""
tests/test_collection_front_templates.py
========================================
Render de la tabla de collection (Jinja standalone, sin Frappe) y chequeos
estructurales del toolbar/filtros nuevos.
"""
import os
import re
import unittest

import jinja2

APP_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", ".."))


class _Utils(object):
    def formatdate(self, value, fmt=None):
        return "16-07-2026" if value else ""

    def fmt_money(self, value, currency=None):
        return "$" + str(value)


class _Frappe(object):
    utils = _Utils()


def _env():
    return jinja2.Environment(
        loader=jinja2.FileSystemLoader(APP_ROOT),
        autoescape=False,
    )


def _row():
    return {
        "name": "PI-1",
        "qp_status": "V",
        "nvpro_ndoc": "9001",
        "nvpro_nomb": "Proveedor Uno",
        "supplier": "SUP-1",
        "nvfac_nume": "PI-1",
        "invoice_id": "INV-BC-1",
        "nvfac_fech": "2026-07-16",
        "registration_date": "2026-07-16",
        "purchase_order_id": "PO-1",
        "ordenes_compra": ["PO-1", "PO-2", "PO-3", "PO-4", "PO-5"],
        "recepciones": ["REC1", "REC2", "REC3", "REC4"],
        "subtotal": 1000,
        "tax": 190,
        "total": 1190,
        "currency": "COP",
        "nvfac_conv": "2",
        "has_unread_comment": False,
        "notification_urgent": 0,
        "notification_open": 0,
        "non_xml_count": 1,
        "assigned_to_name": "Asignado a:\n- Ana",
        "detail_lines": [{
            "nvpro_codi": "ITEM-1",
            "nvuni_desc": "UND",
            "nvdet_tcan": 1,
            "nvdet_valo": 1000,
            "nvdet_stot": 1000,
        }],
        "allowance_charges": [],
        "productos_orden_compra": [{
            "codigo": "ITEM-1", "udm": "UND", "cantidad": 1,
            "valor_unitario": 1000, "valor_total": 1000,
        }],
        "recepciones_detalle": [{
            "name": "REC1", "etiqueta": "REC1", "fecha": "2026-07-16",
            "monto": 1000, "claimed_by_me": False, "selectable": True,
            "productos": [{
                "codigo": "ITEM-1", "udm": "UND", "cantidad": 1,
                "valor_unitario": 1000, "valor_total": 1000,
            }],
        }],
        "hide_unselected_recibos": False,
    }


class TestCollectionFrontTemplates(unittest.TestCase):

    def _render_list(self, rows, **extra):
        template = _env().get_template(
            "qp_supplier_front/templates/list/"
            "purchase_invoice_collection/list.html"
        )
        context = {
            "purchase_invoice_collection": rows,
            "frappe": _Frappe(),
            "show_result": True,
            "documenteme_backend": "BC",
            "can_reassign": True,
            "can_assign_bc": True,
            "can_see_all": True,
        }
        context.update(extra)
        return template.render(**context)

    def _checkbox_for(self, html, name):
        match = re.search(
            r'<input[^>]*name="seleccion"[^>]*value="%s"[^>]*>' % re.escape(name),
            html,
        )
        self.assertIsNotNone(match)
        return match.group(0)

    def test_fila_muestra_columnas_de_documenteme(self):
        html = self._render_list([_row()])
        self.assertIn("9001", html)
        self.assertIn("Proveedor Uno", html)
        self.assertIn("FAC", html)
        self.assertIn("PI-1", html)
        self.assertIn("INV-BC-1", html)
        self.assertIn("status-ready", html)
        self.assertIn("status-badge", html)
        self.assertIn("btn-control-timeline", html)
        self.assertIn("btn-control-alert", html)
        self.assertIn("btn-control-download", html)
        self.assertIn("btn-control-assign", html)
        self.assertIn("colspan=\"14\"", html)
        self.assertIn("Productos Factura", html)
        self.assertIn("Crédito", html)

    def test_trunca_oc_y_recepciones(self):
        html = self._render_list([_row()])
        self.assertIn("PO-1, PO-2, PO-3", html)
        self.assertIn(">+2<", html)
        self.assertIn("REC1", html)
        self.assertIn(">+1<", html)

    def test_banco_recibos_seleccionable_visible(self):
        html = self._render_list([_row()])
        self.assertIn('class="receipt-select', html)
        self.assertNotIn("receipt-select-hidden", html)
        self.assertIn('data-claimed="0"', html)
        self.assertIn("receipt-selection-summary", html)
        self.assertIn("receipt-apply", html)
        self.assertIn("renderReceiptBankFor", html)
        self.assertNotIn('<div style="display:none">', html)

    def test_banco_recibos_definitivo_oculta_resumen(self):
        row = _row()
        row["hide_unselected_recibos"] = True
        row["recepciones_detalle"][0]["selectable"] = False
        html = self._render_list([row])
        self.assertNotIn("receipt-selection-summary", html)
        self.assertIn("receipt-select", html)
        self.assertIn("disabled", html)

    def test_checkbox_bcc_respeta_permiso(self):
        row = _row()
        row["qp_status"] = "BCC"
        html = self._render_list([row], can_assign_bc=False)
        checkbox = self._checkbox_for(html, "PI-1")
        self.assertIn("disabled", checkbox)
        self.assertNotIn("btn-control-assign", html)

        html = self._render_list([row], can_assign_bc=True)
        checkbox = self._checkbox_for(html, "PI-1")
        self.assertNotIn("disabled", checkbox)
        self.assertIn("btn-control-assign", html)
        self.assertIn("Creada en BC", html)

    def test_bcc_usa_backend_gp_en_etiqueta(self):
        row = _row()
        row["qp_status"] = "BCC"
        html = self._render_list([row], documenteme_backend="GP")
        self.assertIn("Creada en GP", html)
        self.assertNotIn("Creada en BC", html)

    def test_estados_y_clases(self):
        row = _row()
        row["qp_status"] = "R"
        html = self._render_list([row])
        self.assertIn("status-cancelled", html)
        self.assertIn("Rechazada", html)
        checkbox = self._checkbox_for(html, "PI-1")
        self.assertIn("disabled", checkbox)

    def test_vacio_muestra_mensaje(self):
        html = self._render_list([])
        self.assertIn("No hay facturas para mostrar.", html)
        self.assertIn("colspan=\"14\"", html)

    def test_toolbar_y_filtros_en_index_html(self):
        path = os.path.join(
            APP_ROOT, "qp_supplier_front", "www", "monitor", "collection",
            "index.html",
        )
        with open(path, "r") as handler:
            content = handler.read()
        for token in (
            "dm-toolbar", "nvpro_ndoc", "nvpro_nomb", "nvfac_nume",
            "nvtip_docu", "start_date", "end_date", "qp_status",
            "assign-document", "reject-document", "approve-document",
            "refresh_filter_list", "Tipo Doc.", "Factura Proveedor",
            "Factura Interna", "Rechazar", "Aprobar", "Actualizar",
        ):
            self.assertIn(token, content)

    def test_parte_dinamica_toolbar(self):
        path = os.path.join(
            APP_ROOT, "qp_supplier_front", "www", "monitor", "collection",
            "index.html",
        )
        with open(path, "r") as handler:
            content = handler.read()
        self.assertIn('id="assign-document"', content)
        self.assertIn('data-can-see-all', content)
        self.assertIn('data-is-administrator', content)
        self.assertIn(
            'data-documenteme-backend="{{ documenteme_backend }}"', content)
        self.assertIn(
            'Creada en {{ "GP" if documenteme_backend == "GP" else "BC" }}',
            content,
        )
        js_path = os.path.join(
            APP_ROOT, "qp_supplier_front", "www", "monitor", "collection",
            "index.js",
        )
        with open(js_path, "r") as handler:
            js = handler.read()
        self.assertNotIn(
            "Las facturas creadas en BC no se pueden aprobar", js)
        self.assertNotIn(
            "Las facturas creadas en BC no se pueden rechazar", js)

    def test_sidebar_collection_sin_contexto_supplier(self):
        path = os.path.join(
            APP_ROOT, "qp_supplier_front", "templates", "includes",
            "container.html",
        )
        with open(path, "r") as handler:
            content = handler.read()
        self.assertIn('href="/monitor/collection"', content)
        self.assertNotIn('href="/monitor/collection?supplier=', content)


if __name__ == "__main__":
    unittest.main()
