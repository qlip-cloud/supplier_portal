# -*- coding: utf-8 -*-
"""Tests del saneamiento de filtros del listado documenteme (lista y export)."""
import json
import unittest

from qp_supplier_front.uses_cases.documenteme.filter_sanitize import (
    normalize_filters,
    sanitize_filters,
)


class TestSanitizeFilters(unittest.TestCase):

    def test_acepta_campos_y_operadores_validos(self):
        raw = {
            "nvpro_ndoc": ["like", "900%"],
            "nvpro_nomb": ["like", "%proveedor%"],
            "nvfac_nume": ["like", "FAC%"],
            "nvtip_docu": ["like", "F%"],
            "nvfac_esta": ["like", "A%"],
            "nvfac_fech": ["between", ["2026-01-01", "2026-01-31"]],
        }
        self.assertEqual(sanitize_filters(raw), raw)

    def test_normaliza_mayusculas_de_operador(self):
        self.assertEqual(
            sanitize_filters({"nvpro_ndoc": ["LIKE", "900%"]}),
            {"nvpro_ndoc": ["like", "900%"]},
        )

    def test_ignora_campos_no_permitidos(self):
        raw = {
            "document_sync_line": ["like", "L%"],
            "name": ["in", ["A"]],
            "supplier_id": ["like", "1%"],
            "nvpro_ndoc": ["like", "900%"],
        }
        self.assertEqual(
            sanitize_filters(raw), {"nvpro_ndoc": ["like", "900%"]})

    def test_ignora_operadores_no_permitidos(self):
        raw = {
            "nvpro_ndoc": ["=", "900"],
            "nvfac_esta": ["not in", ["A"]],
            "nvfac_fech": ["like", "2026%"],
        }
        self.assertEqual(sanitize_filters(raw), {})

    def test_ignora_valores_invalidos(self):
        raw = {
            "nvpro_ndoc": ["like", ""],
            "nvpro_nomb": ["like", None],
            "nvfac_nume": ["like", 123],
            "nvfac_esta": ["like", "A" * 141],
        }
        self.assertEqual(sanitize_filters(raw), {})

    def test_fechas_validas_e_invalidas(self):
        self.assertEqual(
            sanitize_filters({
                "nvfac_fech": ["between", ["2026-01-01", "2026-01-31"]]}),
            {"nvfac_fech": ["between", ["2026-01-01", "2026-01-31"]]},
        )
        self.assertEqual(
            sanitize_filters({"nvfac_fech": [">=", "2026-01-01"]}),
            {"nvfac_fech": [">=", "2026-01-01"]},
        )
        self.assertEqual(
            sanitize_filters({"nvfac_fech": ["<=", "2026-01-31"]}),
            {"nvfac_fech": ["<=", "2026-01-31"]},
        )
        self.assertEqual(
            sanitize_filters({
                "nvfac_fech": ["between", ["2026-02-01", "2026-01-01"]]}),
            {},
        )
        self.assertEqual(
            sanitize_filters({"nvfac_fech": ["between", ["bad", "2026-01-01"]]}),
            {},
        )
        self.assertEqual(
            sanitize_filters({"nvfac_fech": ["between", ["2026-01-01"]]}),
            {},
        )

    def test_normalize_acepta_json_y_dict(self):
        raw = json.dumps({"nvfac_esta": ["like", "A%"]})
        self.assertEqual(
            normalize_filters(raw), {"nvfac_esta": ["like", "A%"]})
        self.assertEqual(
            normalize_filters({"nvfac_esta": ["like", "A%"]}),
            {"nvfac_esta": ["like", "A%"]},
        )

    def test_normalize_json_invalido_falla(self):
        with self.assertRaises(ValueError):
            normalize_filters("{bad json")
        with self.assertRaises(ValueError):
            normalize_filters('["no", "dict"]')


if __name__ == "__main__":
    unittest.main()
