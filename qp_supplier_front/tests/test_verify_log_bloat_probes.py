# -*- coding: utf-8 -*-
"""Independent verification probes for documenteme log bloat (S1-S8)."""
import json
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from qp_supplier_front.simulation.store import MemoryStore


def _doc_data(**overrides):
    data = {
        "Nvfac_cont": 1, "Nvtip_docu": "I", "Nvfac_nume": "F1",
        "Nvfac_cufe": "CUFE", "Nvpro_nomb": "PROV", "Nvpro_ndoc": "900",
        "Nvfac_fech": "2026-08-25 10:00:00", "Nvmon_codi": "COP",
        "Nvfac_totp": 1000.0, "Nvfac_esta": "E", "Nvfac_rfec": None,
        "Nvfac_orde": "PO-1", "Nvfac_rece": "", "Nvfac_refe": "",
        "Nvsuc_codi": "1", "Nvfac_venc": None, "Nvfac_viva": 0.0,
        "Nvpro_ufac": None, "Nvfac_vinc": 0.0, "Nvfac_vicb": 0.0,
        "Nvfac_ueve": "", "Nvfac_stot": 1000.0, "Nvfac_vicl": 0.0,
        "Nvfac_vinp": 0.0, "Nvfac_vibu": 0.0, "Nvfac_vicu": 0.0,
        "Nvfac_vadv": 0.0,
    }
    data.update(overrides)
    return data


class _FakeLine(object):
    def __init__(self, name, values):
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "values", dict(values))
        object.__setattr__(self, "saved", [])

    def get(self, field, default=None):
        return self.values.get(field, default)

    def __getattr__(self, field):
        values = object.__getattribute__(self, "values")
        if field in values:
            return values[field]
        raise AttributeError(field)

    def __setattr__(self, field, value):
        if field in ("name", "saved"):
            object.__setattr__(self, field, value)
        else:
            self.values[field] = value

    def save(self, **kwargs):
        self.saved.append(kwargs)


def _line_values_from_doc_data(doc_data, log_name="LOG-OLD"):
    from qp_supplier_front.services import document_sync as ds
    values = {"document_sync_log": log_name, "is_completed": 0}
    for field in ds._SYNC_LINE_VALUE_FIELDS:
        values[field] = doc_data.get(field[0].upper() + field[1:])
    return values


def _event_doc():
    class Row(object):
        pass

    class Doc(object):
        def __init__(self):
            self.event_logs = []

        def get(self, field, default=None):
            return getattr(self, field, default)

        def append(self, field):
            row = Row()
            getattr(self, field).append(row)
            return row

    return Doc()


def _failure_response(message):
    return {"Result": 1, "Description": message}


class TestS1Summary(unittest.TestCase):

    def test_success_summary_is_bounded_and_omits_base64(self):
        from qp_supplier_front.uses_cases.documents.sync_logs import summarize_response
        response = {
            "Result": 0, "Description": "ok",
            "Document": {"Detalle": [{"Nvdet_cont": 1}, {"Nvdet_cont": 2}]},
            "lAttached": [
                {"Nvdoc_nomb": "f.pdf", "Nvdoc_tipo": "PDF",
                 "Nvdoc_file": "JVBERi0xLjQK" + "A" * 100000},
                {"Nvdoc_nomb": "f.xml", "Nvdoc_tipo": "XML",
                 "Nvdoc_file": "PD94bWwg" + "B" * 100000},
            ],
        }
        summary = summarize_response(response)
        self.assertLessEqual(len(summary), 2000)
        self.assertNotIn("AAAA", summary)
        self.assertNotIn("Nvdoc_file", summary)
        self.assertIn("f.pdf", summary)
        self.assertIn("f.xml", summary)
        self.assertIn("detail_lines", summary)
        self.assertIn("Result", summary)

    def test_error_summary_truncated_to_2000(self):
        from qp_supplier_front.uses_cases.documents.sync_logs import summarize_response
        self.assertLessEqual(len(summarize_response("E" * 10000)), 2000)
        self.assertLessEqual(len(summarize_response(
            {"Result": 1, "Description": "D" * 10000})), 2000)

    def test_s1_error_message_truncated_real_writer(self):
        from qp_supplier_front.services import document_sync as ds
        frappe_mock = MagicMock()
        frappe_mock.db.sql.return_value = []
        with patch.dict(sys.modules, {"frappe": frappe_mock}):
            ds.log_sync_attempt("900:F1", "Error", "E" * 10000,
                                _failure_response("E" * 10000))
        inserts = [c for c in frappe_mock.db.sql.call_args_list
                   if "INSERT INTO `tabqp_SP_DetailSyncAttempt`" in c[0][0]]
        self.assertEqual(len(inserts), 1)
        params = inserts[0][0][1]
        self.assertLessEqual(len(params[9]), 2000, "error_message sin tope")
        self.assertLessEqual(len(params[10]), 2000, "response sin tope")


class TestS2AttemptReal(unittest.TestCase):

    def test_s2_repeated_updates_in_place_with_counter(self):
        from qp_supplier_front.services import document_sync as ds
        from qp_supplier_front.uses_cases.documents.sync_logs import (
            attempt_fingerprint, summarize_response,
        )
        response = _failure_response("No se encuentran documentos")
        fp = attempt_fingerprint("Error", "No se encuentran", summarize_response(response))
        frappe_mock = MagicMock()
        frappe_mock.db.sql.return_value = [{
            "name": "ROW-OLD", "fingerprint": fp, "attempt_count": 2, "idx": 1}]
        with patch.dict(sys.modules, {"frappe": frappe_mock}):
            ds.log_sync_attempt("900:F1", "Error", "No se encuentran", response)
        inserts = [c for c in frappe_mock.db.sql.call_args_list
                   if "INSERT INTO `tabqp_SP_DetailSyncAttempt`" in c[0][0]]
        updates = [c for c in frappe_mock.db.sql.call_args_list
                   if "UPDATE `tabqp_SP_DetailSyncAttempt`" in c[0][0]]
        self.assertEqual(inserts, [])
        self.assertEqual(len(updates), 1)
        self.assertIn("ROW-OLD", updates[0][0][1])
        self.assertIn(3, updates[0][0][1])
        frappe_mock.get_doc.assert_not_called()

    def test_s2_distinct_response_inserts_new_row(self):
        from qp_supplier_front.services import document_sync as ds
        frappe_mock = MagicMock()
        frappe_mock.generate_hash.return_value = "NEW1"
        frappe_mock.db.sql.return_value = [{
            "name": "ROW-OLD", "fingerprint": "other", "attempt_count": 2, "idx": 1}]
        with patch.dict(sys.modules, {"frappe": frappe_mock}):
            ds.log_sync_attempt("900:F1", "Error", "otro",
                                _failure_response("otro"))
        inserts = [c for c in frappe_mock.db.sql.call_args_list
                   if "INSERT INTO `tabqp_SP_DetailSyncAttempt`" in c[0][0]]
        self.assertEqual(len(inserts), 1)
        params = inserts[0][0][1]
        self.assertIn("900:F1", params)
        self.assertEqual(params[7], 1)


class TestS3SyncLog(unittest.TestCase):

    def test_s3_summary_omits_listing_and_keeps_payload(self):
        from qp_supplier_front.services import document_sync as ds
        frappe_mock = MagicMock()
        frappe_mock.db.exists.return_value = True
        log_doc = MagicMock()
        frappe_mock.new_doc.return_value = log_doc
        response = {"Result": 0, "Description": "",
                    "LDocuments": [{"Nvfac_nume": "SECRET-1"},
                                   {"Nvfac_nume": "SECRET-2"}]}
        with patch.dict(sys.modules, {"frappe": frappe_mock}):
            ds.create_sync_log("SUP", "900", "ep", "payload-x", response, 200)
        self.assertEqual(log_doc.payload, "payload-x")
        self.assertNotIn("SECRET", log_doc.response)
        parsed = json.loads(log_doc.response)
        self.assertEqual(parsed["documents"], 2)
        self.assertLessEqual(len(log_doc.response), 2000)

    def test_s3_error_summary_bounded_and_keeps_message(self):
        from qp_supplier_front.services import document_sync as ds
        frappe_mock = MagicMock()
        frappe_mock.db.exists.return_value = True
        log_doc = MagicMock()
        frappe_mock.new_doc.return_value = log_doc
        response = {"Result": 1, "Description": "D" * 10000,
                    "LDocuments": [{"Nvfac_nume": "SECRET"}]}
        with patch.dict(sys.modules, {"frappe": frappe_mock}):
            ds.create_sync_log("SUP", "900", "ep", "p", response, 500)
        self.assertEqual(log_doc.status, "Error")
        self.assertNotIn("SECRET", log_doc.response)
        self.assertLessEqual(len(log_doc.response), 2000)
        self.assertIn("DDDD", log_doc.error_message)


class TestS4SyncLine(unittest.TestCase):

    def _run_create(self, existing, doc_data):
        from qp_supplier_front.services import document_sync as ds
        frappe_mock = MagicMock()
        frappe_mock.db.exists.return_value = True
        frappe_mock.get_doc.return_value = existing
        with patch.dict(sys.modules, {"frappe": frappe_mock}):
            line = ds.create_sync_line("LOG-NEW", doc_data)
        return line, frappe_mock

    def test_s4_only_link_change_does_not_save(self):
        data = _doc_data()
        existing = _FakeLine("900:F1", _line_values_from_doc_data(data))
        line, frappe_mock = self._run_create(existing, data)
        self.assertEqual(existing.saved, [])
        frappe_mock.db.set_value.assert_called_once_with(
            "qp_SP_DocumentSyncLine", "900:F1", "document_sync_log", "LOG-NEW")
        self.assertEqual(line.get("document_sync_log"), "LOG-NEW")

    def test_s4_business_change_saves_with_version(self):
        data = _doc_data(Nvfac_esta="V")
        existing = _FakeLine("900:F1", _line_values_from_doc_data(
            _doc_data(Nvfac_esta="E")))
        _line, frappe_mock = self._run_create(existing, data)
        self.assertEqual(existing.saved, [{"ignore_permissions": True}])
        frappe_mock.db.set_value.assert_not_called()

    def test_s4_mark_completed_and_arrived_final_use_set_value(self):
        from qp_supplier_front.services import document_sync as ds
        frappe_mock = MagicMock()
        with patch.dict(sys.modules, {"frappe": frappe_mock}):
            ds.mark_line_completed("900:F1")
            ds.mark_arrived_final("900:F1")
        frappe_mock.get_doc.assert_not_called()
        self.assertEqual(frappe_mock.db.set_value.call_count, 3)


class TestS5EventNotifierReal(unittest.TestCase):

    def test_s5_repeated_failure_updates_counter_and_dates(self):
        from qp_supplier_front.uses_cases.documenteme.event_notifier import _append_log
        doc = _event_doc()
        response = _failure_response("Error simulado")
        times = iter(["2026-09-01 10:00:00", "2026-09-01 10:05:00"])
        _append_log(doc, "033", {"Nveve_dian": "033"}, response, 500,
                    lambda: next(times))
        _append_log(doc, "033", {"Nveve_dian": "033"}, response, 500,
                    lambda: next(times))
        self.assertEqual(len(doc.event_logs), 1)
        row = doc.event_logs[0]
        self.assertEqual(row.attempt_count, 2)
        self.assertEqual(row.first_attempt_date, "2026-09-01 10:00:00")
        self.assertEqual(row.attempt_date, "2026-09-01 10:05:00")

    def test_s5_different_failure_and_success_after_failure_append(self):
        from qp_supplier_front.uses_cases.documenteme.event_notifier import _append_log
        doc = _event_doc()
        _append_log(doc, "033", {"Nveve_dian": "033"},
                    _failure_response("A"), 500, lambda: "2026-09-01 10:00:00")
        _append_log(doc, "033", {"Nveve_dian": "033"},
                    _failure_response("B"), 500, lambda: "2026-09-01 10:05:00")
        self.assertEqual(len(doc.event_logs), 2)
        _append_log(doc, "033", {"Nveve_dian": "033"},
                    {"Result": 0}, 200, lambda: "2026-09-01 10:10:00")
        self.assertEqual(len(doc.event_logs), 3)

    def test_s5_success_resend_updates_in_place_and_counts(self):
        from qp_supplier_front.uses_cases.documenteme.event_notifier import _append_log
        doc = _event_doc()
        times = iter(["2026-09-01 10:00:00", "2026-09-01 10:05:00"])
        _append_log(doc, "030", {"Nveve_dian": "030"}, {"Result": 0}, 200,
                    lambda: next(times))
        _append_log(doc, "030", {"Nveve_dian": "030"}, {"Result": 0}, 200,
                    lambda: next(times))
        self.assertEqual(len(doc.event_logs), 1)
        row = doc.event_logs[0]
        self.assertEqual(row.attempt_count, 2)
        self.assertEqual(row.first_attempt_date, "2026-09-01 10:00:00")
        self.assertEqual(row.attempt_date, "2026-09-01 10:05:00")


class TestS8MemoryParity(unittest.TestCase):

    def test_memory_attempt_dedupe_and_summary(self):
        from qp_supplier_front.simulation import documents_memory as mem
        store = MemoryStore()
        response = {"Result": 1, "Description": "No se encuentran"}
        mem.memory_log_sync_attempt(store, "900:F1", "Error", "No se encuentran", response)
        mem.memory_log_sync_attempt(store, "900:F1", "Error", "No se encuentran", response)
        rows = store.query("qp_SP_DetailSyncAttempt", filters={"parent": "900:F1"})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["attempt_count"], 2)
        self.assertTrue(rows[0].get("first_attempt_date"))
        mem.memory_log_sync_attempt(store, "900:F1", "Error", "otro", "otro")
        rows = store.query("qp_SP_DetailSyncAttempt", filters={"parent": "900:F1"})
        self.assertEqual(len(rows), 2)

    def test_memory_credit_confirmation_resend_increments_counter(self):
        from qp_supplier_front.simulation import documents_memory as mem
        from qp_supplier_front.resources.documenteme import runtime
        store = MemoryStore()
        store.insert("qp_SP_DocumentDetail", {
            "name": "900:F1", "nvfac_nume": "F1", "nvpro_ndoc": "900",
            "nvfac_cont": "1", "nvfac_esta": "PA", "nvfac_ueve": "",
            "nvfac_conv": "2"})

        def fail_033(payload, url, headers, method):
            if payload.get("Nveve_dian") == "033":
                return _failure_response("boom"), 200
            return {"Result": 0}, 200

        def ok(payload, url, headers, method):
            return {"Result": 0}, 200

        base = {"event_endpoint_fn": lambda: ("http://x", {}, "POST"),
                "company_tax_id_fn": lambda: "900"}
        with patch.object(runtime, "resolve",
                          return_value=dict(base, event_http_fn=fail_033)):
            self.assertFalse(mem.memory_run_credit_confirmation(store, "900:F1"))
        with patch.object(runtime, "resolve",
                          return_value=dict(base, event_http_fn=ok)):
            self.assertTrue(mem.memory_run_credit_confirmation(store, "900:F1"))
        rows = store.query("qp_SP_EventLog", filters={"parent": "900:F1",
                                                      "event_code": "030"})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].get("attempt_count"), 2)
        self.assertTrue(rows[0].get("first_attempt_date"))

    def test_memory_reject_repeated_failure_dedupes_with_counter(self):
        from qp_supplier_front.simulation import reject_memory, seeds
        from qp_supplier_front.resources.documenteme import runtime, simulation
        store = MemoryStore()
        seeds.seed_reject_rule(store, "RULE-NO-PO", "no_po")
        seeds.seed_master_setup(store, auto_approve=1, auto_reject="RULE-NO-PO")
        store.insert("qp_SP_DocumentDetail", {
            "name": "900:F1", "nvfac_nume": "F1", "nvpro_ndoc": "900",
            "nvfac_cont": "12345", "nvfac_esta": "E", "nvfac_ueve": "",
            "nvfac_conv": "2", "nvfac_orde": "PO-X"})

        def always_fail(payload, url, headers, method):
            return _failure_response("Error simulado"), 200

        bundle = {
            "event_http_fn": always_fail,
            "event_endpoint_fn": simulation.get_event_endpoint,
            "company_tax_id_fn": simulation.get_company_tax_id,
        }
        with patch.object(runtime, "resolve", return_value=bundle):
            reject_memory.run_reject(store, doc_names=["900:F1"])
            reject_memory.run_reject(store, doc_names=["900:F1"])
        rows = store.query("qp_SP_EventLog", filters={"parent": "900:F1",
                                                      "event_code": "030"})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].get("attempt_count"), 2)
        self.assertEqual(rows[0].get("error_message"), "Error simulado")
        self.assertTrue(rows[0].get("first_attempt_date"))


class _FakePatchDB(object):
    def __init__(self, tables, missing_columns=()):
        self.tables = tables
        self.missing_columns = set(missing_columns)
        self.commits = 0
        self.updates = 0
        self.deletes = 0

    def table_exists(self, doctype):
        table = doctype if doctype.startswith("tab") else "tab" + doctype
        return table in self.tables

    def has_column(self, doctype, column):
        return (doctype, column) not in self.missing_columns

    def commit(self):
        self.commits += 1


class _FakePatchFrappe(object):
    def __init__(self, tables, missing_columns=()):
        self.db = _FakePatchDB(tables, missing_columns)
        self.db.sql = self.sql

    def sql(self, query, params=None, as_dict=False, as_list=False):
        q = " ".join(query.split())
        db = self.db
        if ("tabqp_SP_EventLog" in q and "SELECT" in q
                and "first_attempt_date" in q
                and ("qp_SP_EventLog", "first_attempt_date") in db.missing_columns):
            raise RuntimeError("Unknown column 'first_attempt_date'")
        if q.startswith("SELECT DISTINCT parent FROM"):
            table = q.split("FROM `")[1].split("`")[0]
            return [[p] for p in sorted({r.get("parent") for r in db.tables.get(table, [])
                                         if r.get("parent")})]
        if q.startswith("SELECT name, parent, idx") and "tabqp_SP_DetailSyncAttempt" in q:
            wanted = set(params[0])
            rows = [dict(r) for r in db.tables["tabqp_SP_DetailSyncAttempt"]
                    if r.get("parent") in wanted]
            rows.sort(key=lambda r: (r.get("parent") or "", r.get("idx") or 0,
                                     r.get("creation") or ""))
            return rows
        if q.startswith("UPDATE `tabqp_SP_DetailSyncAttempt`"):
            response, fp, first, attempt_date, count, name = params
            db.updates += 1
            self._update("tabqp_SP_DetailSyncAttempt", name, {
                "response": response, "fingerprint": fp,
                "first_attempt_date": first, "attempt_date": attempt_date,
                "attempt_count": count})
            return ()
        if q.startswith("DELETE FROM `tabqp_SP_DetailSyncAttempt`"):
            db.deletes += 1
            self._delete("tabqp_SP_DetailSyncAttempt", params[0])
            return ()
        if q.startswith("SELECT name, response FROM `tabqp_SP_DocumentSyncLog`"):
            last_name, limit = params
            rows = [dict(r) for r in db.tables.get("tabqp_SP_DocumentSyncLog", [])
                    if (r.get("name") or "") > last_name]
            rows.sort(key=lambda r: r.get("name") or "")
            return rows[:limit]
        if q.startswith("UPDATE `tabqp_SP_DocumentSyncLog`"):
            db.updates += 1
            self._update("tabqp_SP_DocumentSyncLog", params[1],
                         {"response": params[0]})
            return ()
        if q.startswith("SELECT name, parent, idx, event_code") and "tabqp_SP_EventLog" in q:
            wanted = set(params[0])
            rows = [dict(r) for r in db.tables.get("tabqp_SP_EventLog", [])
                    if r.get("parent") in wanted]
            rows.sort(key=lambda r: (r.get("parent") or "", r.get("idx") or 0,
                                     r.get("creation") or ""))
            return rows
        if q.startswith("UPDATE `tabqp_SP_EventLog`"):
            attempt_date, first_date, count, name = params
            db.updates += 1
            self._update("tabqp_SP_EventLog", name, {
                "attempt_date": attempt_date, "first_attempt_date": first_date,
                "attempt_count": count})
            return ()
        if q.startswith("DELETE FROM `tabqp_SP_EventLog`"):
            db.deletes += 1
            self._delete("tabqp_SP_EventLog", params[0])
            return ()
        if q.startswith("SELECT COUNT(*) FROM `tabVersion`"):
            wanted = set(params[0])
            return [[len([r for r in db.tables.get("tabVersion", [])
                          if r.get("ref_doctype") in wanted])]]
        if q.startswith("DELETE FROM `tabVersion`"):
            wanted = set(params[0])
            limit = int(q.split("LIMIT ")[1])
            db.deletes += 1
            kept, deleted = [], 0
            for row in db.tables.get("tabVersion", []):
                if row.get("ref_doctype") in wanted and deleted < limit:
                    deleted += 1
                    continue
                kept.append(row)
            db.tables["tabVersion"] = kept
            return ()
        raise AssertionError("SQL no soportado: " + q)

    def _update(self, table, name, values):
        for row in self.db.tables.get(table, []):
            if row.get("name") == name:
                row.update(values)
                return
        raise AssertionError("missing row " + str(name))

    def _delete(self, table, names):
        wanted = set(names)
        self.db.tables[table] = [r for r in self.db.tables.get(table, [])
                                 if r.get("name") not in wanted]


def _patch_tables():
    huge = {"Result": 0, "Description": "",
            "Document": {"Detalle": [{"Nvdet_cont": 1}]},
            "lAttached": [{"Nvdoc_nomb": "f.pdf", "Nvdoc_tipo": "PDF",
                           "Nvdoc_file": "JVBER" + "A" * 10000}]}
    return {
        "tabqp_SP_DetailSyncAttempt": [
            {"name": "A1", "parent": "P1", "idx": 1, "status": "Error",
             "error_message": "boom", "response": "boom",
             "attempt_date": "2026-11-24 10:00:00", "creation": "2026-11-24 10:00:00"},
            {"name": "A2", "parent": "P1", "idx": 2, "status": "Error",
             "error_message": "boom", "response": "boom",
             "attempt_date": "2026-11-25 10:00:00", "creation": "2026-11-25 10:00:00"},
            {"name": "A3", "parent": "P1", "idx": 3, "status": "Success",
             "error_message": None, "response": huge,
             "attempt_date": "2026-11-26 10:00:00", "creation": "2026-11-26 10:00:00"},
        ],
        "tabqp_SP_DocumentSyncLog": [
            {"name": "LOG1", "response": {"Result": 0, "LDocuments": [
                {"Nvfac_nume": "SECRET-1"}]}},
        ],
        "tabqp_SP_EventLog": [
            {"name": "E1", "parent": "D1", "idx": 1, "event_code": "033",
             "status": 500, "error_message": "boom", "response": '{"R": 1}',
             "attempt_date": "2026-09-01 10:00:00", "creation": "2026-09-01 10:00:00"},
            {"name": "E2", "parent": "D1", "idx": 2, "event_code": "033",
             "status": 500, "error_message": "boom", "response": '{"R": 1}',
             "attempt_date": "2026-09-01 10:05:00", "creation": "2026-09-01 10:05:00"},
        ],
        "tabVersion": [
            {"name": "V1", "ref_doctype": "qp_SP_DocumentSyncLine"},
            {"name": "V2", "ref_doctype": "qp_SP_DocumentSyncLine"},
            {"name": "V3", "ref_doctype": "qp_SP_DetailSyncAttempt"},
            {"name": "V4", "ref_doctype": "qp_SP_DocumentSyncLog"},
            {"name": "V5", "ref_doctype": "qp_SP_EventLog"},
            {"name": "V6", "ref_doctype": "Purchase Order"},
        ],
    }


class TestS6Patch(unittest.TestCase):

    def _import_patch(self):
        sys.modules.pop("qp_supplier_front.patches.compact_documenteme_logs", None)
        with patch.dict(sys.modules, {"frappe": MagicMock()}):
            from qp_supplier_front.patches import compact_documenteme_logs
        return compact_documenteme_logs

    def test_s6_compacts_dedupes_and_purges_version_batched(self):
        mod = self._import_patch()
        tables = _patch_tables()
        fake = _FakePatchFrappe(tables)
        with patch.object(mod, "frappe", fake), \
                patch.object(mod, "VERSION_DELETE_BATCH", 2):
            mod.execute()
            first = json.dumps(tables, sort_keys=True, default=str)
            commits_first = fake.db.commits
            mod.execute()
            second = json.dumps(tables, sort_keys=True, default=str)
        attempts = {r["name"]: r for r in tables["tabqp_SP_DetailSyncAttempt"]}
        self.assertEqual(set(attempts), {"A1", "A3"})
        self.assertEqual(attempts["A1"]["attempt_count"], 2)
        self.assertEqual(attempts["A1"]["first_attempt_date"],
                         "2026-11-24 10:00:00")
        self.assertEqual(attempts["A1"]["attempt_date"],
                         "2026-11-25 10:00:00")
        self.assertNotIn("AAAA", attempts["A3"]["response"])
        log = tables["tabqp_SP_DocumentSyncLog"][0]
        self.assertNotIn("SECRET", log["response"])
        self.assertIn('"documents": 1', log["response"])
        events = tables["tabqp_SP_EventLog"]
        self.assertEqual([r["name"] for r in events], ["E1"])
        self.assertEqual(events[0]["attempt_count"], 2)
        self.assertEqual([r["name"] for r in tables["tabVersion"]], ["V6"])
        self.assertGreaterEqual(commits_first, 3)
        self.assertEqual(first, second)

    def test_s6_tolerates_absent_tables(self):
        mod = self._import_patch()
        fake = _FakePatchFrappe({})
        with patch.object(mod, "frappe", fake):
            mod.execute()

    def test_s6_tolerates_missing_event_first_attempt_date_column(self):
        mod = self._import_patch()
        tables = _patch_tables()
        fake = _FakePatchFrappe(
            tables, missing_columns={("qp_SP_EventLog", "first_attempt_date")})
        with patch.object(mod, "frappe", fake):
            mod.execute()


class TestS7Doctypes(unittest.TestCase):

    def _load(self, relative):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(here, "qp_supplier_front", relative)
        with open(path) as handle:
            return json.load(handle)

    def test_s7_fields_and_tracking(self):
        attempt = self._load("doctype/qp_sp_detailsyncattempt/qp_sp_detailsyncattempt.json")
        sync_log = self._load("doctype/qp_sp_documentsynclog/qp_sp_documentsynclog.json")
        event = self._load("doctype/qp_sp_eventlog/qp_sp_eventlog.json")
        for doc in (attempt, sync_log, event):
            self.assertEqual(doc.get("track_changes"), 0)
        fields = {f["fieldname"]: f for f in attempt["fields"]}
        self.assertEqual(fields["attempt_count"]["fieldtype"], "Int")
        self.assertEqual(str(fields["attempt_count"]["default"]), "1")
        self.assertEqual(fields["first_attempt_date"]["fieldtype"], "Datetime")
        self.assertEqual(fields["fingerprint"]["fieldtype"], "Data")
        fields = {f["fieldname"]: f for f in event["fields"]}
        self.assertEqual(fields["attempt_count"]["fieldtype"], "Int")
        self.assertEqual(str(fields["attempt_count"]["default"]), "1")
        self.assertEqual(fields["first_attempt_date"]["fieldtype"], "Datetime")
        for doc in (attempt, sync_log, event):
            self.assertGreaterEqual(doc["modified"], "2026-12-24 10:30:00")


if __name__ == "__main__":
    unittest.main()
