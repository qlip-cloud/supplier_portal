# -*- coding: utf-8 -*-
"""
test_receipt_products_availability.py
=====================================
Pruebas de `build_receipt_products` con consumos por linea (modo producto).

Ejecutar con: /workspace/development/mentum_localhost/env/bin/pytest \
    qp_supplier_front/tests/test_receipt_products_availability.py -v
"""
import unittest

from qp_supplier_front.services.enrich_document_detail import (
    build_receipt_products,
)


def _item(name="R1", item_code="A", qty=100, rate=10):
    return {
        "name": name,
        "parent": "REC-1",
        "item_code": item_code,
        "uom": "UN",
        "qty": qty,
        "rate": rate,
        "amount": qty * rate,
    }


class BuildReceiptProductsTest(unittest.TestCase):

    def test_sin_consumos_conserva_forma_base(self):
        products = build_receipt_products([_item()])
        self.assertEqual(products[0]["codigo"], "A")
        self.assertNotIn("available_qty", products[0])

    def test_con_consumos_calcula_disponibilidad(self):
        consumptions = [
            {"receipt_item": "R1", "qty": 30, "status": "Reservado",
             "invoice_number": "F1"},
            {"receipt_item": "R1", "qty": 20, "status": "Consumido",
             "invoice_number": "F2"},
            {"receipt_item": "R1", "qty": 50, "status": "Cancelado",
             "invoice_number": "F3"},
        ]
        products = build_receipt_products(
            [_item()], consumptions=consumptions, invoice_number="F1")
        row = products[0]
        self.assertEqual(row["receipt_item"], "R1")
        self.assertEqual(row["claimed_qty"], 50.0)
        self.assertEqual(row["claimed_by_me_qty"], 30.0)
        self.assertTrue(row["claimed_by_me"])
        self.assertEqual(row["available_qty"], 50.0)
        self.assertEqual(row["max_qty"], 80.0)
        self.assertTrue(row["selectable"])

    def test_consumido_por_otra_no_es_mio(self):
        consumptions = [
            {"receipt_item": "R1", "qty": 100, "status": "Consumido",
             "invoice_number": "F2"},
        ]
        products = build_receipt_products(
            [_item()], consumptions=consumptions, invoice_number="F1")
        row = products[0]
        self.assertFalse(row["claimed_by_me"])
        self.assertEqual(row["available_qty"], 0.0)
        self.assertFalse(row["selectable"])


if __name__ == "__main__":
    unittest.main()
