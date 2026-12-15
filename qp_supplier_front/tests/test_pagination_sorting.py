# -*- coding: utf-8 -*-
"""Paginacion con clausula de ordenamiento en el facade de memoria."""

import unittest

from qp_supplier_front.infrastructure.adapters.data_facade import DataFacade
from qp_supplier_front.services.pagination import get_paginated_filtered
from qp_supplier_front.services.table_sorting import resolve_order_by
from qp_supplier_front.simulation.store import MemoryStore


class TestPaginatedOrderByClause(unittest.TestCase):

    def setUp(self):
        self.store = MemoryStore()
        for number in range(1, 17):
            name = "DOC-{:02d}".format(number)
            self.store.insert("qp_SP_DocumentDetail", {
                "name": name,
                "nvfac_nume": "FAC-{:02d}".format(number),
                "nvpro_nomb": "Proveedor {:02d}".format(number),
                "creation": "2026-01-{:02d} 10:00:00".format(number),
            })
        self.data = DataFacade(store=self.store)

    def test_asc_ordena_todas_las_paginas(self):
        clause = resolve_order_by(
            "qp_SP_DocumentDetail", "nvfac_nume", "asc")
        first = get_paginated_filtered(
            0, "qp_SP_DocumentDetail", "creation", {}, data=self.data,
            order_by_clause=clause)
        second = get_paginated_filtered(
            1, "qp_SP_DocumentDetail", "creation", {}, data=self.data,
            order_by_clause=clause)

        self.assertEqual(first[0]["nvfac_nume"], "FAC-01")
        self.assertEqual(first[-1]["nvfac_nume"], "FAC-15")
        self.assertEqual(second[0]["nvfac_nume"], "FAC-16")

    def test_desc_ordena_todas_las_paginas(self):
        clause = resolve_order_by(
            "qp_SP_DocumentDetail", "nvfac_nume", "desc")
        first = get_paginated_filtered(
            0, "qp_SP_DocumentDetail", "creation", {}, data=self.data,
            order_by_clause=clause)
        second = get_paginated_filtered(
            1, "qp_SP_DocumentDetail", "creation", {}, data=self.data,
            order_by_clause=clause)

        self.assertEqual(first[0]["nvfac_nume"], "FAC-16")
        self.assertEqual(first[-1]["nvfac_nume"], "FAC-02")
        self.assertEqual(second[0]["nvfac_nume"], "FAC-01")

    def test_sin_clausula_conserva_orden_historico(self):
        first = get_paginated_filtered(
            0, "qp_SP_DocumentDetail", "creation", {}, data=self.data)
        self.assertEqual(first[0]["nvfac_nume"], "FAC-16")

    def test_campo_invalido_resuelve_al_orden_por_defecto(self):
        clause = resolve_order_by(
            "qp_SP_DocumentDetail", "no_existe", "asc")
        first = get_paginated_filtered(
            0, "qp_SP_DocumentDetail", "creation", {}, data=self.data,
            order_by_clause=clause)
        self.assertEqual(first[0]["nvfac_nume"], "FAC-16")


if __name__ == "__main__":
    unittest.main()
