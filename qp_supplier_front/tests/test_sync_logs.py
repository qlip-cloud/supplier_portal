# -*- coding: utf-8 -*-
"""
test_sync_logs.py
=================
Pruebas del nucleo puro de compactacion/dedupe de logs de documenteme
(uses_cases/documents/sync_logs.py). Sin frappe, sin base.

Ejecutar con: python -m pytest qp_supplier_front/tests/test_sync_logs.py -q
"""
import unittest

from qp_supplier_front.uses_cases.documents.sync_logs import (
    MAX_SUMMARY_LENGTH,
    attempt_fingerprint,
    find_repeated_attempt,
    next_attempt_count,
    summarize_documents_response,
    summarize_response,
)


class TestSummarizeResponse(unittest.TestCase):

    def test_exito_detalle_descarta_archivos_base64(self):
        response = {
            "Result": 0,
            "Description": "",
            "Document": {
                "Detalle": [{"Nvdet_cont": 1}, {"Nvdet_cont": 2}],
            },
            "lAttached": [
                {"Nvdoc_nomb": "factura.pdf", "Nvdoc_tipo": "PDF",
                 "Nvdoc_file": "JVBERi0xLjQK" + ("A" * 500000)},
                {"Nvdoc_nomb": "factura.xml", "Nvdoc_tipo": "XML",
                 "Nvdoc_file": "PD94bWwg" + ("B" * 500000)},
            ],
        }
        summary = summarize_response(response)
        self.assertNotIn("AAAA", summary)
        self.assertNotIn("BBBB", summary)
        self.assertNotIn("Nvdoc_file", summary)
        self.assertLessEqual(len(summary), MAX_SUMMARY_LENGTH)
        self.assertIn("factura.pdf", summary)
        self.assertIn("factura.xml", summary)
        self.assertIn('"detail_lines": 2', summary)
        self.assertIn('"Result": 0', summary)

    def test_respuesta_none_vacia(self):
        self.assertEqual(summarize_response(None), "")

    def test_error_simple_se_conserva(self):
        response = {"Result": 1, "Description": "No existe la factura"}
        summary = summarize_response(response)
        self.assertIn("No existe la factura", summary)
        self.assertIn('"Result": 1', summary)

    def test_string_gigante_se_trunca(self):
        summary = summarize_response("x" * 10000)
        self.assertLessEqual(len(summary), MAX_SUMMARY_LENGTH)
        self.assertTrue(summary.startswith("xxxx"))

    def test_dict_generico_omite_claves_binarias_y_acota(self):
        response = {"Message": "boom", "data_file": "Z" * 9000,
                    "extra": "y" * 5000}
        summary = summarize_response(response)
        self.assertLessEqual(len(summary), MAX_SUMMARY_LENGTH)
        self.assertNotIn("ZZZZ", summary)
        self.assertIn("boom", summary)

    def test_fingerprint_es_estable_y_distingue(self):
        summary = summarize_response({"Result": 0})
        fp1 = attempt_fingerprint("Success", None, summary)
        fp2 = attempt_fingerprint("Success", None, summary)
        fp3 = attempt_fingerprint("Error", "No se encuentran", "")
        self.assertEqual(fp1, fp2)
        self.assertNotEqual(fp1, fp3)
        self.assertEqual(len(fp1), 40)


class TestSummarizeDocumentsResponse(unittest.TestCase):

    def test_listado_solo_guardar_conteo(self):
        response = {
            "Result": 0,
            "Description": "",
            "LDocuments": [
                {"Nvfac_nume": "F1", "Detalle": [{"x": "y" * 5000}]},
                {"Nvfac_nume": "F2"},
                {"Nvfac_nume": "F3"},
            ],
        }
        summary = summarize_documents_response(response)
        self.assertLessEqual(len(summary), MAX_SUMMARY_LENGTH)
        self.assertIn('"documents": 3', summary)
        self.assertNotIn("F1", summary)
        self.assertNotIn("yyyy", summary)

    def test_error_listado_conserva_descripcion(self):
        summary = summarize_documents_response(
            {"Result": 1, "Description": "Credenciales invalidas"})
        self.assertIn("Credenciales invalidas", summary)

    def test_listado_string_se_trunca(self):
        summary = summarize_documents_response("z" * 9000)
        self.assertLessEqual(len(summary), MAX_SUMMARY_LENGTH)


class TestFindRepeatedAttempt(unittest.TestCase):

    def test_encuentra_fila_con_misma_firma(self):
        rows = [
            {"name": "A1", "fingerprint": "aaa", "attempt_count": 1},
            {"name": "A2", "fingerprint": "bbb", "attempt_count": 3},
        ]
        match = find_repeated_attempt(rows, "bbb")
        self.assertEqual(match["name"], "A2")

    def test_sin_coincidencia_o_firma_vacia(self):
        rows = [{"name": "A1", "fingerprint": ""}]
        self.assertIsNone(find_repeated_attempt(rows, "bbb"))
        self.assertIsNone(find_repeated_attempt(rows, ""))
        self.assertIsNone(find_repeated_attempt(None, "bbb"))

    def test_next_attempt_count_incrementa(self):
        self.assertEqual(next_attempt_count({"attempt_count": 1}), 2)
        self.assertEqual(next_attempt_count({"attempt_count": 4}), 5)
        self.assertEqual(next_attempt_count({}), 2)
        self.assertEqual(next_attempt_count(None), 2)


if __name__ == "__main__":
    unittest.main()
