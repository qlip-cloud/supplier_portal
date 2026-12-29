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

    def test_resumen_listado_es_idempotente(self):
        original = {"Result": 0, "LDocuments": [{"Nvfac_nume": "F1"}]}
        once = summarize_documents_response(original)
        twice = summarize_documents_response(once)
        self.assertEqual(once, twice)
        self.assertIn('"documents": 1', twice)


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


class TestPlanAttemptCompaction(unittest.TestCase):

    def test_compacta_respuesta_y_deduplica_por_firma(self):
        from qp_supplier_front.uses_cases.documents.sync_logs import (
            plan_attempt_compaction,
        )
        rows = [
            {"name": "A1", "idx": 1, "status": "Error",
             "error_message": "No se encuentran", "response": "No se encuentran",
             "attempt_date": "2026-11-24 10:00:00",
             "creation": "2026-11-24 10:00:00"},
            {"name": "A2", "idx": 2, "status": "Error",
             "error_message": "No se encuentran", "response": "No se encuentran",
             "attempt_date": "2026-11-25 10:00:00",
             "creation": "2026-11-25 10:00:00"},
            {"name": "A3", "idx": 3, "status": "Success", "error_message": None,
             "response": {"Result": 0, "Document": {"Detalle": []},
                          "lAttached": [{"Nvdoc_nomb": "f.pdf",
                                         "Nvdoc_file": "A" * 5000}]},
             "attempt_date": "2026-11-26 10:00:00",
             "creation": "2026-11-26 10:00:00"},
        ]
        updates, deletes = plan_attempt_compaction(rows)
        self.assertEqual(deletes, ["A2"])
        by_name = {u["name"]: u for u in updates}
        self.assertEqual(set(by_name), {"A1", "A3"})
        self.assertEqual(by_name["A1"]["attempt_count"], 2)
        self.assertEqual(by_name["A1"]["attempt_date"], "2026-11-25 10:00:00")
        self.assertEqual(by_name["A1"]["first_attempt_date"],
                         "2026-11-24 10:00:00")
        self.assertTrue(by_name["A1"]["changed"])
        self.assertTrue(by_name["A3"]["changed"])
        self.assertNotIn("AAAA", by_name["A3"]["response"])
        self.assertTrue(by_name["A3"]["fingerprint"])

    def test_fila_ya_compacta_no_cambia(self):
        from qp_supplier_front.uses_cases.documents.sync_logs import (
            plan_attempt_compaction,
        )
        summary = '{"Result": 0, "messages": ""}'
        fp = attempt_fingerprint("Success", None, summarize_response({"Result": 0}))
        # Se usa el resumen real que produce summarize_response
        real_summary = summarize_response({"Result": 0})
        rows = [{
            "name": "A1", "idx": 1, "status": "Success",
            "error_message": None, "response": real_summary,
            "fingerprint": attempt_fingerprint("Success", None, real_summary),
            "first_attempt_date": "2026-11-24 10:00:00",
            "attempt_date": "2026-11-24 10:00:00", "attempt_count": 1,
            "creation": "2026-11-24 10:00:00",
        }]
        updates, deletes = plan_attempt_compaction(rows)
        self.assertEqual(deletes, [])
        self.assertFalse(updates[0]["changed"])


class TestPlanEventCompaction(unittest.TestCase):

    def test_fallos_identicos_colapsan_con_contador(self):
        from qp_supplier_front.uses_cases.documents.sync_logs import (
            plan_event_compaction,
        )
        response = '{"Result": 1, "Description": "boom"}'
        rows = [
            {"name": "E1", "idx": 1, "event_code": "033", "status": 500,
             "error_message": "boom", "response": response,
             "attempt_date": "2026-09-01 10:00:00",
             "creation": "2026-09-01 10:00:00"},
            {"name": "E2", "idx": 2, "event_code": "033", "status": 500,
             "error_message": "boom", "response": response,
             "attempt_date": "2026-09-01 10:05:00",
             "creation": "2026-09-01 10:05:00"},
            {"name": "E3", "idx": 3, "event_code": "033", "status": 500,
             "error_message": "otro", "response": '{"Message": "otro"}',
             "attempt_date": "2026-09-01 10:10:00",
             "creation": "2026-09-01 10:10:00"},
        ]
        updates, deletes = plan_event_compaction(rows)
        self.assertEqual(deletes, ["E2"])
        by_name = {u["name"]: u for u in updates}
        self.assertEqual(set(by_name), {"E1", "E3"})
        self.assertEqual(by_name["E1"]["attempt_count"], 2)
        self.assertEqual(by_name["E1"]["attempt_date"], "2026-09-01 10:05:00")
        self.assertEqual(by_name["E1"]["first_attempt_date"],
                         "2026-09-01 10:00:00")
