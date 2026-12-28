# -*- coding: utf-8 -*-
"""
test_compact_documenteme_logs.py
================================
Prueba de la limpieza por etapas `compact_documenteme_logs` con un frappe
falso en memoria: compacta attempts/sync logs/event logs, borra Version por
PK en tandas, respeta etapas y es idempotente. Sin base de datos real.

Ejecutar con: python -m pytest qp_supplier_front/tests/test_compact_documenteme_logs.py -q
"""
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.modules["frappe"] = MagicMock()

from qp_supplier_front.patches import compact_documenteme_logs as patchmod  # noqa: E402


class _FakeDB(object):
    def __init__(self, tables):
        self.tables = tables
        self.commits = 0

    def table_exists(self, doctype):
        table = doctype if doctype.startswith("tab") else "tab" + doctype
        return table in self.tables

    def has_column(self, doctype, column):
        return True

    def commit(self):
        self.commits += 1


class _FakeFrappe(object):
    def __init__(self, tables):
        self.db = _FakeDB(tables)
        self.db.sql = self.sql
        self.version_delete_batches = []

    def sql(self, query, params=None, as_dict=False, as_list=False):
        q = " ".join(query.split())
        db = self.db
        if q.startswith("SELECT DISTINCT parent FROM"):
            table = q.split("FROM `")[1].split("`")[0]
            parents = sorted({
                r.get("parent") for r in db.tables.get(table, [])
                if r.get("parent")
            })
            return [[p] for p in parents]
        if q.startswith("SELECT name, parent, idx") and "tabqp_SP_DetailSyncAttempt" in q:
            wanted = set(params[0])
            rows = [dict(r) for r in db.tables["tabqp_SP_DetailSyncAttempt"]
                    if r.get("parent") in wanted]
            rows.sort(key=lambda r: (r.get("parent") or "", r.get("idx") or 0,
                                     r.get("creation") or ""))
            return rows
        if q.startswith("UPDATE `tabqp_SP_DetailSyncAttempt`"):
            response, fingerprint, first, attempt_date, count, name = params
            self._update("tabqp_SP_DetailSyncAttempt", name, {
                "response": response, "fingerprint": fingerprint,
                "first_attempt_date": first, "attempt_date": attempt_date,
                "attempt_count": count,
            })
            return ()
        if q.startswith("DELETE FROM `tabqp_SP_DetailSyncAttempt`"):
            self._delete("tabqp_SP_DetailSyncAttempt", params[0])
            return ()
        if q.startswith("SELECT name, response FROM `tabqp_SP_DocumentSyncLog`"):
            last_name, limit = params
            rows = [dict(r) for r in db.tables["tabqp_SP_DocumentSyncLog"]
                    if (r.get("name") or "") > last_name]
            rows.sort(key=lambda r: r.get("name") or "")
            return rows[:limit]
        if q.startswith("UPDATE `tabqp_SP_DocumentSyncLog`"):
            response, name = params
            self._update("tabqp_SP_DocumentSyncLog", name, {"response": response})
            return ()
        if q.startswith("SELECT name, parent, idx, event_code") and "tabqp_SP_EventLog" in q:
            wanted = set(params[0])
            rows = [dict(r) for r in db.tables["tabqp_SP_EventLog"]
                    if r.get("parent") in wanted]
            rows.sort(key=lambda r: (r.get("parent") or "", r.get("idx") or 0,
                                     r.get("creation") or ""))
            return rows
        if q.startswith("UPDATE `tabqp_SP_EventLog`"):
            attempt_date, first_date, count, name = params
            self._update("tabqp_SP_EventLog", name, {
                "attempt_date": attempt_date,
                "first_attempt_date": first_date,
                "attempt_count": count,
            })
            return ()
        if q.startswith("DELETE FROM `tabqp_SP_EventLog`"):
            self._delete("tabqp_SP_EventLog", params[0])
            return ()
        if q.startswith("SELECT name FROM `tabVersion`"):
            wanted = set(params[0])
            limit = int(params[1])
            rows = [r["name"] for r in db.tables["tabVersion"]
                    if r.get("ref_doctype") in wanted]
            return [[name] for name in rows[:limit]]
        if q.startswith("DELETE FROM `tabVersion` WHERE name IN"):
            wanted = set(params[0])
            self.version_delete_batches.append(len(wanted))
            self._delete("tabVersion", wanted)
            return ()
        raise AssertionError("SQL no soportado en fake: " + q)

    def _update(self, table, name, values):
        for row in self.db.tables[table]:
            if row.get("name") == name:
                row.update(values)
                return
        raise AssertionError("fila inexistente: " + str(name))

    def _delete(self, table, names):
        wanted = set(names)
        self.db.tables[table] = [
            r for r in self.db.tables[table] if r.get("name") not in wanted
        ]


def _tables():
    huge_success = {
        "Result": 0, "Description": "",
        "Document": {"Detalle": [{"Nvdet_cont": 1}]},
        "lAttached": [{"Nvdoc_nomb": "f.pdf", "Nvdoc_tipo": "PDF",
                       "Nvdoc_file": "JVBER" + ("A" * 10000)}],
    }
    return {
        "tabqp_SP_DetailSyncAttempt": [
            {"name": "A1", "parent": "P1", "idx": 1, "status": "Error",
             "error_message": "No se encuentran", "response": "No se encuentran",
             "attempt_date": "2026-11-24 10:00:00", "creation": "2026-11-24 10:00:00"},
            {"name": "A2", "parent": "P1", "idx": 2, "status": "Error",
             "error_message": "No se encuentran", "response": "No se encuentran",
             "attempt_date": "2026-11-25 10:00:00", "creation": "2026-11-25 10:00:00"},
            {"name": "A3", "parent": "P1", "idx": 3, "status": "Success",
             "error_message": None, "response": huge_success,
             "attempt_date": "2026-11-26 10:00:00", "creation": "2026-11-26 10:00:00"},
        ],
        "tabqp_SP_DocumentSyncLog": [
            {"name": "LOG1", "response": {
                "Result": 0, "LDocuments": [{"Nvfac_nume": "FV-1"}]}},
        ],
        "tabqp_SP_EventLog": [
            {"name": "E1", "parent": "D1", "idx": 1, "event_code": "033",
             "status": 500, "error_message": "boom", "response": '{"x": 1}',
             "attempt_date": "2026-09-01 10:00:00", "creation": "2026-09-01 10:00:00"},
            {"name": "E2", "parent": "D1", "idx": 2, "event_code": "033",
             "status": 500, "error_message": "boom", "response": '{"x": 1}',
             "attempt_date": "2026-09-01 10:05:00", "creation": "2026-09-01 10:05:00"},
        ],
        "tabVersion": [
            {"name": "V1", "ref_doctype": "qp_SP_DocumentSyncLine"},
            {"name": "V2", "ref_doctype": "qp_SP_DocumentSyncLine"},
            {"name": "V3", "ref_doctype": "qp_SP_DocumentSyncLine"},
            {"name": "V4", "ref_doctype": "Purchase Order"},
        ],
    }


class TestCompactDocumentemeLogsStages(unittest.TestCase):

    def _run(self, tables):
        fake = _FakeFrappe(tables)
        with patch.object(patchmod, "frappe", fake), \
             patch.object(patchmod, "VERSION_DELETE_BATCH", 2):
            patchmod.execute()
        return fake

    def test_compacta_deduplica_y_borra_version(self):
        tables = _tables()
        self._run(tables)
        attempts = {r["name"]: r for r in tables["tabqp_SP_DetailSyncAttempt"]}
        self.assertEqual(set(attempts), {"A1", "A3"})
        self.assertEqual(attempts["A1"]["attempt_count"], 2)
        self.assertEqual(attempts["A1"]["attempt_date"], "2026-11-25 10:00:00")
        self.assertEqual(attempts["A1"]["first_attempt_date"],
                         "2026-11-24 10:00:00")
        self.assertTrue(attempts["A3"]["fingerprint"])
        self.assertNotIn("AAAA", attempts["A3"]["response"])
        self.assertIn("detail_lines", attempts["A3"]["response"])

        log = tables["tabqp_SP_DocumentSyncLog"][0]
        self.assertNotIn("FV-1", log["response"])
        self.assertIn('"documents": 1', log["response"])

        events = tables["tabqp_SP_EventLog"]
        self.assertEqual([r["name"] for r in events], ["E1"])
        self.assertEqual(events[0]["attempt_count"], 2)
        self.assertEqual(events[0]["attempt_date"], "2026-09-01 10:05:00")

        self.assertEqual(
            [r["name"] for r in tables["tabVersion"]], ["V4"])

    def test_es_idempotente(self):
        tables = _tables()
        self._run(tables)
        snapshot = {k: [dict(r) for r in v] for k, v in tables.items()}
        self._run(tables)
        self.assertEqual(
            tables["tabqp_SP_DetailSyncAttempt"],
            snapshot["tabqp_SP_DetailSyncAttempt"])
        self.assertEqual(
            tables["tabqp_SP_DocumentSyncLog"],
            snapshot["tabqp_SP_DocumentSyncLog"])
        self.assertEqual(
            tables["tabqp_SP_EventLog"], snapshot["tabqp_SP_EventLog"])

    def test_version_borra_por_pk_en_tandas(self):
        tables = _tables()
        fake = _FakeFrappe(tables)
        with patch.object(patchmod, "frappe", fake):
            result = patchmod.run(steps="versions", version_batch_size=2)
        self.assertEqual(result["versions"], 3)
        self.assertEqual(fake.version_delete_batches, [2, 1])
        self.assertEqual([r["name"] for r in tables["tabVersion"]], ["V4"])

    def test_run_por_etapas_solo_ejecuta_la_pedida(self):
        tables = _tables()
        fake = _FakeFrappe(tables)
        with patch.object(patchmod, "frappe", fake):
            result = patchmod.run(steps="versions", version_batch_size=2)
        self.assertEqual(set(result), {"versions"})
        self.assertEqual(len(tables["tabqp_SP_DetailSyncAttempt"]), 3)
        self.assertEqual(len(tables["tabqp_SP_EventLog"]), 2)

    def test_step_desconocido_falla(self):
        with self.assertRaises(ValueError):
            patchmod.run(steps="nope")

    def test_no_esta_registrado_en_patches_txt(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        content = open(os.path.join(here, "patches.txt")).read()
        self.assertNotIn("compact_documenteme_logs", content)


if __name__ == "__main__":
    unittest.main()
