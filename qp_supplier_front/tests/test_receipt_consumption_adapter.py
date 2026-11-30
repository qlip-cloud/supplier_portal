# -*- coding: utf-8 -*-
"""
test_receipt_consumption_adapter.py
===================================
Pruebas del adaptador de consumo por linea con un frappe falso (sin DB).

Ejecutar con: /workspace/development/mentum_localhost/env/bin/pytest \
    qp_supplier_front/tests/test_receipt_consumption_adapter.py -v
"""
import unittest

from qp_supplier_front.infrastructure.adapters import (
    receipt_consumption_adapter as adapter,
)


class _FakeDoc(object):
    def __init__(self, frappe, values):
        self._frappe = frappe
        self._values = values

    def insert(self, ignore_permissions=False):
        self._frappe.inserted.append(dict(self._values))


class _FakeDB(object):
    def __init__(self):
        self.locks = []

    def sql(self, query, params=None):
        self.locks.append((query, params))
        return []


class _FakeFrappe(object):
    def __init__(self, receipts, items, consumptions=None):
        self.receipts = receipts
        self.items = items
        self.consumptions = consumptions or []
        self.inserted = []
        self.db = _FakeDB()

    def get_all(self, doctype, filters=None, fields=None, order_by=None):
        filters = filters or {}
        if doctype == "Purchase Receipt":
            return list(self.receipts)
        if doctype == "Purchase Receipt Item":
            return list(self.items)
        if doctype == adapter.CONSUMPTION_DOCTYPE:
            return self._filter_consumptions(filters)
        return []

    def _filter_consumptions(self, filters):
        rows = list(self.consumptions)
        statuses = filters.get("status")
        if isinstance(statuses, list) and len(statuses) == 2:
            rows = [row for row in rows
                    if row.get("status") in statuses[1]]
        receipt_items = filters.get("receipt_item")
        if isinstance(receipt_items, list) and len(receipt_items) == 2:
            wanted = set(receipt_items[1])
            rows = [row for row in rows
                    if row.get("receipt_item") in wanted]
        invoice_doc = filters.get("invoice_doc")
        if invoice_doc is not None:
            rows = [row for row in rows
                    if row.get("invoice_doc") == invoice_doc]
        return rows

    def get_doc(self, values):
        return _FakeDoc(self, values)


def _frappe(consumptions=None):
    return _FakeFrappe(
        receipts=[{"name": "REC-1", "qp_supplier_oc": "OC1",
                   "posting_date": "2026-01-01"}],
        items=[{"name": "R1", "parent": "REC-1", "item_code": "ITEM-A",
                "qty": 100, "rate": 10, "idx": 1, "uom": "UN"}],
        consumptions=consumptions,
    )


DOC = {"name": "DOC-1", "nvfac_nume": "F001", "nvfac_orde": "OC1"}


class AvailableLinesTest(unittest.TestCase):

    def test_sin_consumos_disponible_completo(self):
        lines = adapter.available_lines("OC1", frappe_module=_frappe())
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["available_qty"], 100.0)

    def test_descuenta_consumo_activo(self):
        frappe = _frappe(consumptions=[
            {"receipt_item": "R1", "qty": 30, "status": "Reservado"},
        ])
        lines = adapter.available_lines("OC1", frappe_module=frappe)
        self.assertEqual(lines[0]["available_qty"], 70.0)

    def test_ignora_cancelado(self):
        frappe = _frappe(consumptions=[
            {"receipt_item": "R1", "qty": 30, "status": "Cancelado"},
        ])
        lines = adapter.available_lines("OC1", frappe_module=frappe)
        self.assertEqual(lines[0]["available_qty"], 100.0)


class ReserveLinesTest(unittest.TestCase):

    def test_reserva_exitosa(self):
        frappe = _frappe()
        result = adapter.reserve_lines(
            DOC, [{"receipt_item": "R1", "qty": 60}], frappe_module=frappe)
        self.assertTrue(result["ok"])
        self.assertEqual(len(frappe.inserted), 1)
        row = frappe.inserted[0]
        self.assertEqual(row["receipt_item"], "R1")
        self.assertEqual(row["qty"], 60)
        self.assertEqual(row["invoice_doc"], "DOC-1")
        self.assertEqual(row["status"], "Reservado")
        self.assertTrue(frappe.db.locks)

    def test_shortfall_no_inserta(self):
        frappe = _frappe()
        result = adapter.reserve_lines(
            DOC, [{"receipt_item": "R1", "qty": 150}], frappe_module=frappe)
        self.assertFalse(result["ok"])
        self.assertEqual(result["failed"], ["R1"])
        self.assertEqual(frappe.inserted, [])

    def test_vacio_no_inserta(self):
        frappe = _frappe()
        result = adapter.reserve_lines(DOC, [], frappe_module=frappe)
        self.assertFalse(result["ok"])
        self.assertEqual(frappe.inserted, [])


class AllocationForInvoiceTest(unittest.TestCase):

    def test_tramos_desde_reservas(self):
        frappe = _frappe(consumptions=[
            {"receipt_item": "R1", "qty": 40, "unit_price": 10,
             "status": "Reservado", "invoice_doc": "DOC-1",
             "item_code": "ITEM-A", "purchase_receipt": "REC-1"},
        ])
        rows = adapter.allocation_for_invoice(DOC, frappe_module=frappe)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["receipt"], "REC-1")
        self.assertEqual(rows[0]["oc"], "OC1")
        self.assertEqual(rows[0]["qty"], 40)
        self.assertEqual(rows[0]["rate"], 10)
        self.assertEqual(rows[0]["amount"], 400)
        self.assertEqual(rows[0]["idx"], 1)

    def test_sin_reservas_vacio(self):
        self.assertEqual(
            adapter.allocation_for_invoice(DOC, frappe_module=_frappe()), [])


if __name__ == "__main__":
    unittest.main()
