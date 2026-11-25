# -*- coding: utf-8 -*-
"""
test_super_approval_product_lines.py
====================================
La superaprobacion calcula la diferencia con las lineas asignadas del banco
por producto (qty x precio). Cada linea de asignacion trae `amount`.

Ejecutar con: /workspace/development/mentum_localhost/env/bin/pytest \
    qp_supplier_front/tests/test_super_approval_product_lines.py -v
"""
import unittest

from qp_supplier_front.uses_cases.documenteme.product_bank import (
    allocate_invoice,
)
from qp_supplier_front.uses_cases.documenteme.super_approval import difference


def _seg(receipt_item, item_code, qty, rate):
    return {
        "receipt": "REC-1",
        "oc": "OC1",
        "receipt_item": receipt_item,
        "item_code": item_code,
        "qty": qty,
        "rate": rate,
        "idx": 1,
        "uom": "UN",
        "available_qty": qty,
    }


class SuperApprovalProductLinesTest(unittest.TestCase):

    def test_difference_usa_monto_de_lineas(self):
        result = allocate_invoice(
            [{"item_code": "A", "qty": 50, "rate": 10}],
            [_seg("R1", "A", 100, 10)],
        )
        self.assertTrue(result["ok"])
        amount, percentage = difference(500, result["allocation"])
        self.assertEqual(amount, 0)
        self.assertEqual(percentage, 0)

    def test_diferencia_cuando_falta_monto(self):
        result = allocate_invoice(
            [{"item_code": "A", "qty": 40, "rate": 10}],
            [_seg("R1", "A", 100, 10)],
        )
        amount, percentage = difference(500, result["allocation"])
        self.assertEqual(amount, 100)
        self.assertEqual(percentage, 20.0)


if __name__ == "__main__":
    unittest.main()
