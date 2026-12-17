# -*- coding: utf-8 -*-
"""Tests puros de la allowlist y clausula de ordenamiento."""

import unittest

from qp_supplier_front.services.table_sorting import (
    DEFAULT_ORDER_BY,
    SORTABLE_FIELDS,
    resolve_order_by,
)


class TestResolveOrderBy(unittest.TestCase):

    def test_default_documenteme(self):
        self.assertEqual(
            resolve_order_by("qp_SP_DocumentDetail"),
            "creation desc, name desc",
        )

    def test_default_collection(self):
        self.assertEqual(
            resolve_order_by("qp_SP_PurchaseInvoice"),
            "registration_date desc, name desc",
        )

    def test_campo_valido_ascendente(self):
        self.assertEqual(
            resolve_order_by("qp_SP_DocumentDetail", "nvpro_ndoc", "asc"),
            "nvpro_ndoc asc, name asc",
        )

    def test_campo_valido_descendente(self):
        self.assertEqual(
            resolve_order_by("qp_SP_DocumentDetail", "nvfac_totp", "desc"),
            "nvfac_totp desc, name desc",
        )

    def test_campo_invalido_vuelve_al_default(self):
        self.assertEqual(
            resolve_order_by("qp_SP_DocumentDetail", "drop; table", "asc"),
            "creation desc, name desc",
        )
        self.assertEqual(
            resolve_order_by("qp_SP_PurchaseInvoice", "nvfac_orde", "asc"),
            "registration_date desc, name desc",
        )

    def test_direccion_invalida_vuelve_al_default(self):
        self.assertEqual(
            resolve_order_by("qp_SP_DocumentDetail", "nvpro_ndoc", "sideways"),
            "creation desc, name desc",
        )

    def test_sin_parametros_vuelve_al_default(self):
        self.assertEqual(
            resolve_order_by("qp_SP_PurchaseInvoice", None, None),
            "registration_date desc, name desc",
        )

    def test_doctype_desconocido_vuelve_a_creation(self):
        self.assertEqual(
            resolve_order_by("Otro", "nvpro_ndoc", "asc"),
            "creation desc, name desc",
        )

    def test_todos_los_campos_configurados_se_aceptan(self):
        for doctype, fields in SORTABLE_FIELDS.items():
            for field in fields:
                for direction in ("asc", "desc"):
                    clause = resolve_order_by(doctype, field, direction)
                    expected = "{} {}, name {}".format(
                        field, direction, direction)
                    self.assertEqual(clause, expected)

    def test_defaults_configurados(self):
        self.assertEqual(
            DEFAULT_ORDER_BY["qp_SP_DocumentDetail"], "creation")
        self.assertEqual(
            DEFAULT_ORDER_BY["qp_SP_PurchaseInvoice"], "registration_date")


if __name__ == "__main__":
    unittest.main()
