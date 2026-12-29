# -*- coding: utf-8 -*-
"""
test_enrich_document_detail.py
===============================
Pruebas unitarias para services/enrich_document_detail.py.

Aisladas de la base de datos: frappe se inyecta en sys.modules como mock.
Ejecutar con: python -m pytest qp_supplier_front/tests/test_enrich_document_detail.py -v
"""
import sys
import unittest
from datetime import datetime
from unittest.mock import patch, MagicMock

from qp_supplier_front.infrastructure.adapters import (
    receipt_consumption_adapter,
)
from qp_supplier_front.services.enrich_document_detail import (
    _enqueue_auto_approve,
    build_alert_tooltip,
    build_po_products,
    build_receipt_products,
    enrich_document_detail,
    mark_price_mismatches,
)


class TestPureHelpers(unittest.TestCase):

    def test_build_po_products_mapea_campos(self):
        items = [
            {"item_code": "SH00086", "uom": "UN", "qty": 1, "qp_unit_cost": 1000, "qp_extd_cost": 1000},
            {"item_code": "SH00087", "uom": "CAJA", "qty": 2, "qp_unit_cost": 500, "qp_extd_cost": 1000},
        ]
        products = build_po_products(items)
        self.assertEqual(len(products), 2)
        self.assertEqual(products[0], {
            "codigo": "SH00086",
            "udm": "UN",
            "cantidad": 1,
            "valor_unitario": 1000,
            "valor_total": 1000,
        })
        self.assertEqual(products[1]["codigo"], "SH00087")

    def test_build_po_products_sin_items(self):
        self.assertEqual(build_po_products([]), [])

    def test_build_receipt_products_usa_rate_y_amount_por_item(self):
        items = [
            {"item_code": "SH00086", "uom": "UN", "qty": 1, "rate": 1000, "amount": 1000},
            {"item_code": "SH00087", "uom": "CAJA", "qty": 2, "rate": 500, "amount": 1000},
        ]
        products = build_receipt_products(items)
        self.assertEqual(products, [
            {"codigo": "SH00086", "udm": "UN", "cantidad": 1,
             "valor_unitario": 1000, "valor_total": 1000},
            {"codigo": "SH00087", "udm": "CAJA", "cantidad": 2,
             "valor_unitario": 500, "valor_total": 1000},
        ])

    def test_build_receipt_products_sin_amount_retorna_none(self):
        items = [{"item_code": "SH00086", "uom": "UN", "qty": 1, "rate": 1000}]
        products = build_receipt_products(items)
        self.assertIsNone(products[0]["valor_total"])


class TestBuildAlertTooltip(unittest.TestCase):

    def test_sin_alertas_retorna_none(self):
        self.assertIsNone(build_alert_tooltip([]))

    def test_arma_tooltip_multilinea(self):
        alerts = [
            {"alert_date": "2026-08-13 10:00:00", "alert_message": "Error en BC"},
            {"alert_date": "2026-08-13 11:00:00", "alert_message": "Ya existe"},
        ]
        tooltip = build_alert_tooltip(alerts)
        self.assertIn("Alertas:", tooltip)
        self.assertIn("2026-08-13 10:00", tooltip)
        self.assertIn("Error en BC", tooltip)
        self.assertIn("Ya existe", tooltip)

    def test_arma_tooltip_con_alert_date_datetime(self):
        alerts = [
            {"alert_date": datetime(2026, 8, 13, 10, 0, 0), "alert_message": "Error en BC"},
        ]
        tooltip = build_alert_tooltip(alerts)
        self.assertIn("2026-08-13 10:00", tooltip)
        self.assertIn("Error en BC", tooltip)


class TestEnrichDocumentDetail(unittest.TestCase):

    def _make_document(self, nvfac_orde="OC111", nvfac_totp=1000, nvfac_esta="E", name="DOC1"):
        return {
            "name": name,
            "nvfac_nume": name,
            "nvfac_orde": nvfac_orde,
            "nvfac_rece": "REC222",
            "nvfac_totp": nvfac_totp,
            "nvfac_stot": 1000,
            "nvfac_esta": nvfac_esta,
            "nvpro_ndoc": "9001",
        }

    def _mock_frappe(self, po_exists=True, po_items=None, receipts=None, alerts=None,
                     receipt_items=None, supplier="SUP-A", po_belongs=None,
                     purchase_orders=None, headquarter_rows=None):
        frappe_mock = MagicMock()
        if po_belongs is None:
            po_belongs = po_exists

        def _exists(doctype, name=None):
            if isinstance(name, dict):
                return po_belongs
            return po_exists

        frappe_mock.db.exists.side_effect = _exists
        po_items = po_items if po_items is not None else [
            {"item_code": "SH00086", "uom": "UN", "qty": 1, "qp_unit_cost": 1000, "qp_extd_cost": 1000}
        ]
        receipts = receipts if receipts is not None else [
            {"name": "REC1:9001", "supplier_delivery_note": "REC1",
             "posting_date": "2026-07-16", "total": 1000}
        ]
        if receipt_items is None:
            receipt_items = [
                {"item_code": "SH00086", "uom": "UN", "qty": 1,
                 "rate": receipt.get("total") or 0,
                 "amount": receipt.get("total") or 0}
                for receipt in receipts
            ]
        alerts = alerts if alerts is not None else []

        def _get_all(doctype, filters=None, fields=None, order_by=None, **kwargs):
            if doctype == "Supplier":
                return [supplier] if supplier else []
            if doctype == "Purchase Order Item":
                return po_items
            if doctype == "Purchase Order":
                rows = list(purchase_orders or [])
                order_filter = (filters or {}).get("name")
                if (isinstance(order_filter, (list, tuple))
                        and len(order_filter) == 2
                        and order_filter[0] == "in"):
                    rows = [
                        row for row in rows
                        if row.get("name") in order_filter[1]
                    ]
                pluck = kwargs.get("pluck")
                if pluck:
                    return [row.get(pluck) for row in rows]
                return rows
            if doctype == "qp_md_headquarter":
                rows = list(headquarter_rows or [])
                code_filter = (filters or {}).get("code")
                if (isinstance(code_filter, (list, tuple))
                        and len(code_filter) == 2
                        and code_filter[0] == "in"):
                    rows = [
                        row for row in rows
                        if row.get("code") in code_filter[1]
                    ]
                return rows
            if doctype == "Purchase Receipt":
                return receipts
            if doctype == "Purchase Receipt Item":
                return receipt_items
            if doctype == "qp_SP_Alert":
                return alerts
            return []

        frappe_mock.get_all.side_effect = _get_all
        return frappe_mock

    def _run(self, document, frappe_mock):
        with patch.dict(sys.modules, {"frappe": frappe_mock}):
            enrich_document_detail(document)
        return document

    def test_con_oc_y_recibos_poblados(self):
        frappe_mock = self._mock_frappe()
        document = self._make_document(nvfac_orde="OC111", nvfac_totp=1000, nvfac_esta="E")
        self._run(document, frappe_mock)

        self.assertEqual(document["ordenes_compra"], ["OC111"])
        self.assertEqual(len(document["productos_orden_compra"]), 1)
        self.assertEqual(document["productos_orden_compra"][0]["codigo"], "SH00086")
        self.assertEqual(document["recepciones"], ["REC1"])
        self.assertEqual(document["productos_recepcion"][0]["valor_total"], 1000)

    def test_sede_de_la_oc_se_expone_en_el_detalle(self):
        frappe_mock = self._mock_frappe(
            purchase_orders=[{"name": "OC111", "qp_headquarter": "102"}],
            headquarter_rows=[
                {"code": "102", "title": "DAVITA BARRANQUILLA"},
            ],
        )
        document = self._make_document(nvfac_orde="OC111")
        self._run(document, frappe_mock)

        group = document["ordenes_compra_detalle"][0]
        self.assertEqual(group["sede"], "102")
        self.assertEqual(group["sede_nombre"], "DAVITA BARRANQUILLA")

    def test_cada_oc_conserva_su_sede_en_el_detalle(self):
        frappe_mock = self._mock_frappe(
            purchase_orders=[
                {"name": "OC111", "qp_headquarter": "102"},
                {"name": "OC222", "qp_headquarter": "134"},
                {"name": "OC333", "qp_headquarter": "102"},
                {"name": "OC444", "qp_headquarter": "  "},
            ],
        )
        document = self._make_document(
            nvfac_orde="OC111, OC222, OC333, OC444")
        self._run(document, frappe_mock)

        self.assertEqual(
            [group["sede"] for group in document["ordenes_compra_detalle"]],
            ["102", "134", "102", ""])

    def test_oc_sin_sede_deja_sede_vacia(self):
        frappe_mock = self._mock_frappe(
            purchase_orders=[{"name": "OC111", "qp_headquarter": ""}],
        )
        document = self._make_document(nvfac_orde="OC111")
        self._run(document, frappe_mock)

        self.assertEqual(
            document["ordenes_compra_detalle"][0]["sede"], "")

    def test_con_alertas_abiertas_muestra_tooltip(self):
        frappe_mock = self._mock_frappe(alerts=[
            {"alert_date": "2026-08-13 10:00:00", "alert_message": "Error en BC"},
        ])
        document = self._make_document()
        self._run(document, frappe_mock)

        self.assertTrue(document["has_alert"])
        self.assertIn("Error en BC", document["alert_tooltip"])

    def test_sin_alertas_no_muestra_tooltip(self):
        frappe_mock = self._mock_frappe(alerts=[])
        document = self._make_document()
        self._run(document, frappe_mock)

        self.assertFalse(document["has_alert"])
        self.assertIsNone(document["alert_tooltip"])

    def test_sin_oc_registrada_no_se_muestra_oc(self):
        frappe_mock = self._mock_frappe(po_exists=False)
        document = self._make_document(nvfac_orde="OC111", nvfac_totp=1000, nvfac_esta="E")
        self._run(document, frappe_mock)

        self.assertEqual(document["ordenes_compra"], [])
        self.assertEqual(document["productos_orden_compra"], [])
        frappe_mock.db.exists.assert_called_once_with(
            "Purchase Order", {"name": "OC111", "supplier": "SUP-A"})

    def test_oc_de_otro_proveedor_no_se_muestra(self):
        frappe_mock = self._mock_frappe(po_exists=True, po_belongs=False)
        document = self._make_document(nvfac_orde="OC111", nvfac_totp=1000, nvfac_esta="E")
        self._run(document, frappe_mock)

        self.assertEqual(document["ordenes_compra"], [])
        self.assertEqual(document["productos_orden_compra"], [])
        frappe_mock.db.exists.assert_called_once_with(
            "Purchase Order", {"name": "OC111", "supplier": "SUP-A"})

    def test_oc_de_otro_proveedor_no_muestra_recibos_ni_banco(self):
        frappe_mock = self._mock_frappe(
            po_exists=True, po_belongs=False,
            receipts=[
                {"name": "REC1:9001", "supplier_delivery_note": "REC1",
                 "posting_date": "2026-07-16", "total": 1000},
            ],
        )
        document = self._make_document(nvfac_orde="OC111", nvfac_totp=1000, nvfac_esta="E")
        self._run(document, frappe_mock)

        self.assertEqual(document["recepciones"], [])
        self.assertEqual(document["productos_recepcion"], [])
        self.assertEqual(document["banco_recepciones"], [])
        self.assertEqual(document["recepciones_detalle"], [])
        self.assertEqual(document["nvfac_esta"], "E")

    def test_sin_recibos_asociados(self):
        frappe_mock = self._mock_frappe(receipts=[])
        document = self._make_document(nvfac_orde="OC111", nvfac_totp=1000, nvfac_esta="E")
        self._run(document, frappe_mock)

        self.assertEqual(document["recepciones"], [])
        self.assertEqual(document["productos_recepcion"], [])
        self.assertEqual(document["nvfac_esta"], "E")

    def test_sin_nvfac_orde_las_listas_quedan_vacias(self):
        frappe_mock = self._mock_frappe()
        document = self._make_document(nvfac_orde=None, nvfac_totp=1000, nvfac_esta="E")
        self._run(document, frappe_mock)

        frappe_mock.db.exists.assert_not_called()
        self.assertEqual(document["ordenes_compra"], [])
        self.assertEqual(document["recepciones"], [])
        self.assertEqual(document["productos_orden_compra"], [])
        self.assertEqual(document["productos_recepcion"], [])

    def test_se_define_lista_para_registro_cuando_total_recibos_igual_a_factura(self):
        frappe_mock = self._mock_frappe(
            po_items=[],
            receipts=[
                {"name": "REC1:9001", "supplier_delivery_note": "REC1",
                 "posting_date": "2026-07-16", "total": 600},
                {"name": "REC2:9001", "supplier_delivery_note": "REC2",
                 "posting_date": "2026-07-17", "total": 400},
            ],
        )
        document = self._make_document(nvfac_orde="OC111", nvfac_totp=1000, nvfac_esta="E")
        self._run(document, frappe_mock)

        self.assertEqual(document["nvfac_esta"], "V")
        frappe_mock.db.set_value.assert_called_once_with(
            "qp_SP_DocumentDetail", "DOC1", "nvfac_esta", "V"
        )

    @patch("qp_supplier_front.services.enrich_document_detail._enqueue_auto_approve")
    def test_promocion_encola_auto_aprobacion(self, enqueue_mock):
        frappe_mock = self._mock_frappe(
            po_items=[],
            receipts=[
                {"name": "REC1:9001", "supplier_delivery_note": "REC1",
                 "posting_date": "2026-07-16", "total": 600},
                {"name": "REC2:9001", "supplier_delivery_note": "REC2",
                 "posting_date": "2026-07-17", "total": 400},
            ],
        )
        document = self._make_document(nvfac_orde="OC111", nvfac_totp=1000, nvfac_esta="E")
        self._run(document, frappe_mock)

        enqueue_mock.assert_called_once_with("DOC1")

    @patch("qp_supplier_front.services.enrich_document_detail._enqueue_auto_approve")
    def test_sin_promocion_no_encola_auto_aprobacion(self, enqueue_mock):
        frappe_mock = self._mock_frappe(
            po_items=[],
            receipts=[
                {"name": "REC1:9001", "supplier_delivery_note": "REC1",
                 "posting_date": "2026-07-16", "total": 400},
            ],
        )
        document = self._make_document(nvfac_orde="OC111", nvfac_totp=1000, nvfac_esta="E")
        self._run(document, frappe_mock)

        enqueue_mock.assert_not_called()

    def test_no_cambia_estado_cuando_total_recibos_no_cubre_total(self):
        frappe_mock = self._mock_frappe(
            po_items=[],
            receipts=[
                {"name": "REC1:9001", "supplier_delivery_note": "REC1",
                 "posting_date": "2026-07-16", "total": 400},
            ],
        )
        document = self._make_document(nvfac_orde="OC111", nvfac_totp=1000, nvfac_esta="E")
        self._run(document, frappe_mock)

        self.assertEqual(document["nvfac_esta"], "E")
        frappe_mock.db.set_value.assert_not_called()

    def test_no_registra_cuando_total_recibos_supera_factura(self):
        frappe_mock = self._mock_frappe(
            po_items=[],
            receipts=[
                {"name": "REC1:9001", "supplier_delivery_note": "REC1",
                 "posting_date": "2026-07-16", "total": 1200},
            ],
        )
        document = self._make_document(nvfac_orde="OC111", nvfac_totp=1000, nvfac_esta="E")
        self._run(document, frappe_mock)

        self.assertEqual(document["nvfac_esta"], "E")
        frappe_mock.db.set_value.assert_not_called()

    def test_no_reescribe_estado_registrado(self):
        frappe_mock = self._mock_frappe(
            po_items=[],
            receipts=[
                {"name": "REC1:9001", "supplier_delivery_note": "REC1",
                 "posting_date": "2026-07-16", "total": 1000},
            ],
        )
        document = self._make_document(nvfac_orde="OC111", nvfac_totp=1000, nvfac_esta="A")
        self._run(document, frappe_mock)

        self.assertEqual(document["nvfac_esta"], "A")
        frappe_mock.db.set_value.assert_not_called()


class TestEnqueueAutoApprove(unittest.TestCase):

    def _run(self, enabled, cache_value=None):
        frappe_mock = MagicMock()
        frappe_mock.cache.return_value.get_value.return_value = cache_value
        auto_approve_mock = MagicMock()
        auto_approve_mock.is_auto_approve_enabled.return_value = enabled
        with patch.dict(sys.modules, {
            "frappe": frappe_mock,
            "qp_supplier_front.resources.documenteme.auto_approve": auto_approve_mock,
        }):
            _enqueue_auto_approve("DOC1")
        return frappe_mock

    def test_encola_auto_aprobacion(self):
        frappe_mock = self._run(True)

        frappe_mock.enqueue.assert_called_once()
        args, kwargs = frappe_mock.enqueue.call_args
        self.assertEqual(
            args[0],
            "qp_supplier_front.resources.documenteme.auto_approve.auto_approve_now",
        )
        self.assertEqual(kwargs["doc_names"], ["DOC1"])
        self.assertTrue(kwargs["enqueue_after_commit"])
        frappe_mock.cache.return_value.set_value.assert_called_once()

    def test_no_encola_si_auto_approve_esta_deshabilitado(self):
        frappe_mock = self._run(False)

        frappe_mock.enqueue.assert_not_called()

    def test_no_encola_si_ya_fue_encolado(self):
        frappe_mock = self._run(True, cache_value=1)

        frappe_mock.enqueue.assert_not_called()


class _DetailFakeRefs(object):
    """Referencias fake para probar recepciones_detalle agrupado por recibo."""

    def __init__(self):
        self.claims = {}
        self.rows = [
            {"name": "REC1", "supplier_delivery_note": "RECIBO 1",
             "posting_date": "2026-07-16", "total": 600},
            {"name": "REC2", "supplier_delivery_note": "RECIBO 2",
             "posting_date": "2026-07-17", "total": 400},
        ]
        self.items = [
            {"parent": "REC1", "item_code": "SH00086", "uom": "UN",
             "qty": 1, "rate": 600, "amount": 600},
            {"parent": "REC1", "item_code": "SH00087", "uom": "CAJA",
             "qty": 2, "rate": 300, "amount": 600},
            {"parent": "REC2", "item_code": "SH00088", "uom": "UN",
             "qty": 4, "rate": 100, "amount": 400},
        ]

    def po_exists(self, purchase_order):
        return True

    def po_items(self, purchase_order):
        return []

    def receipts_for(self, purchase_order, qp_invoice=None):
        if qp_invoice is not None:
            return [
                r for r in self.rows
                if self.claims.get(r["name"]) == qp_invoice
            ]
        return self.rows

    def receipt_bank_for(self, purchase_order):
        return [
            {"name": r["name"], "amount": r["total"], "date": r["posting_date"],
             "qp_invoice": None}
            for r in self.rows
        ]

    def bank_for_invoice(self, purchase_order, invoice_number):
        return [
            {"name": r["name"], "amount": r["total"], "date": r["posting_date"],
             "qp_invoice": None, "claimed_by_me": False, "selectable": True}
            for r in self.rows
            if self.claims.get(r["name"]) in (None, invoice_number)
        ]

    def has_claimed_receipts(self, invoice_number):
        return bool(self.claims) if invoice_number else False

    def receipt_items_for(self, receipt_names):
        return [i for i in self.items if i["parent"] in receipt_names]


class TestRecepcionesDetalle(unittest.TestCase):

    def _run(self, document, refs):
        frappe_mock = MagicMock()
        frappe_mock.get_all.return_value = []
        with patch.dict(sys.modules, {"frappe": frappe_mock}):
            enrich_document_detail(document, references=refs)
        return document

    def test_agrupa_productos_por_recibo(self):
        refs = _DetailFakeRefs()
        document = {
            "name": "DOC1",
            "nvfac_nume": "FAC1",
            "nvfac_orde": "OC111",
            "nvfac_totp": 1190,
            "nvfac_stot": 1000,
            "nvfac_esta": "E",
        }
        self._run(document, refs)

        detalle = document["recepciones_detalle"]
        self.assertEqual(len(detalle), 2)

        rec1 = detalle[0]
        self.assertEqual(rec1["name"], "REC1")
        self.assertEqual(rec1["etiqueta"], "RECIBO 1")
        self.assertEqual(rec1["monto"], 600)
        self.assertTrue(rec1["selectable"])
        self.assertEqual(
            [p["codigo"] for p in rec1["productos"]], ["SH00086", "SH00087"])

        rec2 = detalle[1]
        self.assertEqual(rec2["name"], "REC2")
        self.assertEqual(rec2["etiqueta"], "RECIBO 2")
        self.assertEqual(
            [p["codigo"] for p in rec2["productos"]], ["SH00088"])

    def test_sin_recibos_detalle_vacio(self):
        refs = _DetailFakeRefs()
        refs.rows = []
        document = {
            "name": "DOC1",
            "nvfac_nume": "FAC1",
            "nvfac_orde": "OC111",
            "nvfac_totp": 1000,
            "nvfac_stot": 1000,
            "nvfac_esta": "E",
        }
        self._run(document, refs)
        self.assertEqual(document["recepciones_detalle"], [])

    def test_estado_definitivo_solo_recibos_vinculados(self):
        refs = _DetailFakeRefs()
        refs.claims["REC1"] = "FAC1"
        document = {
            "name": "DOC1",
            "nvfac_nume": "FAC1",
            "nvfac_orde": "OC111",
            "nvfac_totp": 1190,
            "nvfac_stot": 1000,
            "nvfac_esta": "BCC",
        }
        self._run(document, refs)

        self.assertTrue(document["hide_unselected_recibos"])
        detalle = document["recepciones_detalle"]
        self.assertEqual(len(detalle), 1)
        self.assertEqual(detalle[0]["name"], "REC1")
        self.assertTrue(detalle[0]["claimed_by_me"])
        self.assertFalse(detalle[0]["selectable"])
        self.assertEqual(
            [p["codigo"] for p in detalle[0]["productos"]], ["SH00086", "SH00087"])


class TestMarkPriceMismatches(unittest.TestCase):

    def _po_products(self):
        return [
            {"codigo": "ITEM-A", "valor_unitario": 1000},
            {"codigo": "ITEM-B", "valor_unitario": 500},
        ]

    def test_marca_cuando_el_precio_difiere(self):
        detail_lines = [{"nvpro_codi": "SUP-1", "nvdet_valo": 1200}]
        po_products = self._po_products()
        mismatched = mark_price_mismatches(
            detail_lines, po_products, {"SUP-1": "ITEM-A"})

        self.assertEqual(mismatched, {"ITEM-A"})
        self.assertTrue(detail_lines[0]["precio_difiere"])
        self.assertTrue(po_products[0]["precio_difiere"])
        self.assertFalse(po_products[1]["precio_difiere"])

    def test_no_marca_cuando_el_precio_es_igual(self):
        detail_lines = [{"nvpro_codi": "SUP-1", "nvdet_valo": 1000}]
        po_products = self._po_products()
        mismatched = mark_price_mismatches(
            detail_lines, po_products, {"SUP-1": "ITEM-A"})

        self.assertEqual(mismatched, set())
        self.assertFalse(detail_lines[0]["precio_difiere"])
        self.assertFalse(po_products[0]["precio_difiere"])

    def test_tolerancia_de_un_centavo(self):
        detail_lines = [{"nvpro_codi": "SUP-1", "nvdet_valo": 1000.009}]
        po_products = self._po_products()
        mark_price_mismatches(detail_lines, po_products, {"SUP-1": "ITEM-A"})
        self.assertFalse(detail_lines[0]["precio_difiere"])

    def test_sin_homologacion_no_compara(self):
        detail_lines = [{"nvpro_codi": "SUP-X", "nvdet_valo": 9999}]
        po_products = self._po_products()
        mark_price_mismatches(detail_lines, po_products, {"SUP-1": "ITEM-A"})
        self.assertFalse(detail_lines[0]["precio_difiere"])
        self.assertFalse(any(p["precio_difiere"] for p in po_products))

    def test_producto_homologado_ausente_en_oc_no_compara(self):
        detail_lines = [{"nvpro_codi": "SUP-1", "nvdet_valo": 9999}]
        po_products = self._po_products()
        mismatched = mark_price_mismatches(
            detail_lines, po_products, {"SUP-1": "ITEM-Z"})
        self.assertEqual(mismatched, set())
        self.assertFalse(detail_lines[0]["precio_difiere"])

    def test_articulo_repetido_marca_solo_el_que_difiere(self):
        detail_lines = [
            {"nvpro_codi": "SUP-1", "nvdet_valo": 1000},
            {"nvpro_codi": "SUP-1", "nvdet_valo": 1200},
        ]
        po_products = [
            {"codigo": "ITEM-A", "valor_unitario": 1000},
            {"codigo": "ITEM-A", "valor_unitario": 1000},
        ]
        mismatched = mark_price_mismatches(
            detail_lines, po_products, {"SUP-1": "ITEM-A"})

        self.assertEqual(mismatched, {"ITEM-A"})
        self.assertFalse(detail_lines[0]["precio_difiere"])
        self.assertTrue(detail_lines[1]["precio_difiere"])
        self.assertFalse(po_products[0]["precio_difiere"])
        self.assertTrue(po_products[1]["precio_difiere"])
        self.assertEqual(
            detail_lines[1]["precio_grupo"], po_products[1]["precio_grupo"])
        self.assertIsNotNone(detail_lines[1]["precio_grupo"])

    def test_articulo_repetido_todos_iguales_no_marca(self):
        detail_lines = [
            {"nvpro_codi": "SUP-1", "nvdet_valo": 1000},
            {"nvpro_codi": "SUP-1", "nvdet_valo": 1000},
        ]
        po_products = [
            {"codigo": "ITEM-A", "valor_unitario": 1000},
            {"codigo": "ITEM-A", "valor_unitario": 1000},
        ]
        mismatched = mark_price_mismatches(
            detail_lines, po_products, {"SUP-1": "ITEM-A"})

        self.assertEqual(mismatched, set())
        self.assertFalse(any(l["precio_difiere"] for l in detail_lines))
        self.assertFalse(any(p["precio_difiere"] for p in po_products))

    def test_articulo_repetido_ocurrencias_sin_par_no_comparan(self):
        detail_lines = [
            {"nvpro_codi": "SUP-1", "nvdet_valo": 1000},
            {"nvpro_codi": "SUP-1", "nvdet_valo": 1000},
            {"nvpro_codi": "SUP-1", "nvdet_valo": 9999},
        ]
        po_products = [
            {"codigo": "ITEM-A", "valor_unitario": 1000},
            {"codigo": "ITEM-A", "valor_unitario": 1000},
        ]
        mismatched = mark_price_mismatches(
            detail_lines, po_products, {"SUP-1": "ITEM-A"})

        self.assertEqual(mismatched, set())
        self.assertFalse(detail_lines[2]["precio_difiere"])


class _PriceFakeRefs(_DetailFakeRefs):

    def __init__(self):
        _DetailFakeRefs.__init__(self)
        self.supplier = "SUPPLIER-A"
        self.map = {"SUP-1": "ITEM-A"}

    def po_items(self, purchase_order):
        return [
            {"item_code": "ITEM-A", "uom": "UN", "qty": 1,
             "qp_unit_cost": 1000, "qp_extd_cost": 1000},
        ]

    def supplier_by_tax_id(self, tax_id):
        return self.supplier

    def homologation_map(self, supplier):
        return self.map


class TestEnrichPriceMismatch(unittest.TestCase):

    def _run(self, document, refs):
        frappe_mock = MagicMock()
        frappe_mock.db.exists.return_value = True
        frappe_mock.get_all.return_value = []
        with patch.dict(sys.modules, {"frappe": frappe_mock}):
            enrich_document_detail(document, references=refs)
        return document

    def test_marca_codigos_cuando_precio_difiere(self):
        refs = _PriceFakeRefs()
        document = {
            "name": "DOC1",
            "nvpro_ndoc": "9001",
            "nvfac_orde": "OC111",
            "nvfac_esta": "A",
            "detail_lines": [{"nvpro_codi": "SUP-1", "nvdet_valo": 1200}],
        }
        self._run(document, refs)

        self.assertTrue(document["detail_lines"][0]["precio_difiere"])
        self.assertTrue(
            document["productos_orden_compra"][0]["precio_difiere"])

    def test_no_marca_cuando_precio_igual(self):
        refs = _PriceFakeRefs()
        document = {
            "name": "DOC1",
            "nvpro_ndoc": "9001",
            "nvfac_orde": "OC111",
            "nvfac_esta": "E",
            "detail_lines": [{"nvpro_codi": "SUP-1", "nvdet_valo": 1000}],
        }
        self._run(document, refs)

        self.assertFalse(document["detail_lines"][0]["precio_difiere"])
        self.assertFalse(
            document["productos_orden_compra"][0]["precio_difiere"])

    def test_marca_precio_aunque_el_codigo_cambie_de_mayusculas(self):
        # La factura trae el codigo en minusculas y la homologacion en
        # mayusculas: el emparejamiento debe seguir funcionando.
        refs = _PriceFakeRefs()
        document = {
            "name": "DOC1",
            "nvpro_ndoc": "9001",
            "nvfac_orde": "OC111",
            "nvfac_esta": "A",
            "detail_lines": [{"nvpro_codi": "sup-1", "nvdet_valo": 1200}],
        }
        self._run(document, refs)

        self.assertTrue(document["detail_lines"][0]["precio_difiere"])
        self.assertTrue(
            document["productos_orden_compra"][0]["precio_difiere"])

    def test_refs_sin_soporte_de_homologacion_no_falla(self):
        refs = _DetailFakeRefs()
        document = {
            "name": "DOC1",
            "nvpro_ndoc": "9001",
            "nvfac_orde": "OC111",
            "nvfac_esta": "E",
            "detail_lines": [{"nvpro_codi": "SUP-1", "nvdet_valo": 1200}],
        }
        self._run(document, refs)
        self.assertFalse(document["detail_lines"][0].get("precio_difiere"))


class _ProductBankFakeRefs(object):
    """Referencias fake para la vista definitiva del banco por producto."""

    def __init__(self):
        self.rows = [
            {"name": "REC1", "supplier_delivery_note": "RECIBO 1",
             "posting_date": "2026-07-16", "total": 1000},
            {"name": "REC2", "supplier_delivery_note": "RECIBO 2",
             "posting_date": "2026-07-17", "total": 1000},
        ]
        self.items = [
            {"name": "R1-X", "parent": "REC1", "item_code": "X", "uom": "UN",
             "qty": 100, "rate": 10, "amount": 1000},
            {"name": "R2-X", "parent": "REC2", "item_code": "X", "uom": "UN",
             "qty": 100, "rate": 10, "amount": 1000},
        ]

    def po_exists(self, purchase_order):
        return True

    def po_items(self, purchase_order):
        return []

    def receipts_for(self, purchase_order, qp_invoice=None):
        return list(self.rows)

    def receipt_bank_for(self, purchase_order):
        return [dict(row, qp_invoice=None) for row in self.rows]

    def bank_for_invoice(self, purchase_order, invoice_number):
        return [
            {"name": row["name"], "amount": row["total"],
             "date": row["posting_date"], "qp_invoice": None,
             "claimed_by_me": False, "selectable": True}
            for row in self.rows
        ]

    def has_claimed_receipts(self, invoice_number):
        return False

    def receipt_items_for(self, receipt_names):
        return [item for item in self.items if item["parent"] in receipt_names]


def _product_consumptions():
    """Un producto (X) tomado de 2 recibos, con una linea compartida (FAC9)."""
    return [
        {"purchase_receipt": "REC1", "receipt_item": "R1-X", "item_code": "X",
         "qty": 60, "unit_price": 10, "invoice_doc": "DOC1",
         "invoice_number": "FAC1", "status": "Consumido"},
        {"purchase_receipt": "REC2", "receipt_item": "R2-X", "item_code": "X",
         "qty": 40, "unit_price": 10, "invoice_doc": "DOC1",
         "invoice_number": "FAC1", "status": "Consumido"},
        {"purchase_receipt": "REC1", "receipt_item": "R1-X", "item_code": "X",
         "qty": 30, "unit_price": 10, "invoice_doc": "DOC9",
         "invoice_number": "FAC9", "status": "Consumido"},
    ]


class TestProductBankView(unittest.TestCase):
    """Vista por producto: el vinculo vive en los consumos por linea."""

    def _run(self, document, refs, consumptions):
        frappe_mock = MagicMock()
        frappe_mock.get_all.return_value = []

        def fake_get_consumptions(receipt_items=None, invoice_doc=None,
                                  frappe_module=None):
            rows = list(consumptions)
            if invoice_doc is not None:
                rows = [r for r in rows if r.get("invoice_doc") == invoice_doc]
            if receipt_items is not None:
                rows = [
                    r for r in rows if r.get("receipt_item") in receipt_items
                ]
            return rows

        with patch(
            "qp_supplier_front.services.enrich_document_detail."
            "_product_bank_enabled", return_value=True
        ):
            with patch.object(
                receipt_consumption_adapter, "get_consumptions",
                side_effect=fake_get_consumptions,
            ):
                with patch.dict(sys.modules, {"frappe": frappe_mock}):
                    enrich_document_detail(document, references=refs)
        return document

    def _document(self, state):
        return {
            "name": "DOC1",
            "nvfac_nume": "FAC1",
            "nvfac_orde": "OC111",
            "nvfac_totp": 1000,
            "nvfac_stot": 1000,
            "nvfac_esta": state,
            "nvpro_ndoc": "9001",
        }

    def test_definitivo_muestra_un_producto_en_varios_recibos(self):
        document = self._run(
            self._document("A"), _ProductBankFakeRefs(), _product_consumptions())

        self.assertEqual(document["bank_mode"], "product")
        self.assertTrue(document["hide_unselected_recibos"])
        self.assertEqual(document["recepciones"], ["RECIBO 1", "RECIBO 2"])

        detalle = {row["name"]: row for row in document["recepciones_detalle"]}
        self.assertEqual(set(detalle), {"REC1", "REC2"})
        self.assertEqual(detalle["REC1"]["monto"], 600)
        self.assertEqual(detalle["REC2"]["monto"], 400)
        self.assertEqual(document["receipts_claimed_total"], 1000)

        rec1 = detalle["REC1"]["productos"][0]
        self.assertEqual(rec1["codigo"], "X")
        self.assertEqual(rec1["claimed_by_me_qty"], 60)
        self.assertEqual(rec1["claimed_qty"], 90)  # incluye FAC9
        self.assertFalse(rec1["selectable"])
        self.assertEqual(rec1["max_qty"], 60)

        rec2 = detalle["REC2"]["productos"][0]
        self.assertEqual(rec2["claimed_by_me_qty"], 40)
        self.assertFalse(rec2["selectable"])

    def test_no_definitivo_prellena_lo_de_esta_factura(self):
        document = self._run(
            self._document("E"), _ProductBankFakeRefs(), _product_consumptions())

        detalle = {row["name"]: row for row in document["recepciones_detalle"]}
        rec1 = detalle["REC1"]["productos"][0]
        self.assertEqual(rec1["claimed_by_me_qty"], 60)
        self.assertEqual(rec1["claimed_qty"], 90)
        self.assertEqual(rec1["available_qty"], 10)
        self.assertEqual(rec1["max_qty"], 70)
        self.assertTrue(rec1["selectable"])

        rec2 = detalle["REC2"]["productos"][0]
        self.assertEqual(rec2["claimed_by_me_qty"], 40)
        self.assertEqual(rec2["available_qty"], 60)

    def test_modo_producto_no_promueve_por_monto(self):
        refs = _ProductBankFakeRefs()

        def boom(*args, **kwargs):
            raise AssertionError(
                "modo producto no debe consultar el banco por monto")

        refs.receipt_bank_for = boom
        document = self._run(self._document("E"), refs, [])
        self.assertEqual(document["nvfac_esta"], "E")


if __name__ == "__main__":
    unittest.main()
