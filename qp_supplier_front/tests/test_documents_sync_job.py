# -*- coding: utf-8 -*-
"""
test_documents_sync_job.py
==========================
Sync de documenteme en segundo plano (cola long) conservando el bloqueo de la
vista hasta que el job termina.

Cubre:
  - estado del job (queued/running/finished, waiting_worker, stale, job_id guard)
  - refresh_documents(enqueue=1) encola y no ejecuta inline
  - fallback inline en simulacion (MemoryStore no cruza workers)
  - sync_by_date_range reenvia enqueue
  - run_documents_sync_job: lock global, cierre de estado y errores

Ejecutar con:
python -m unittest qp_supplier_front.tests.test_documents_sync_job -v
"""
import time
import unittest
from unittest.mock import MagicMock, patch

import qp_supplier_front.services.documents_sync_state as state
import qp_supplier_front.uses_cases.documents.sync_all_whitelist as saw


class FakeCache(object):
    def __init__(self):
        self.data = {}
        self.raw = {}

    def make_key(self, key, user=None, shared=False):
        return key

    def get_value(self, key, expires=False, **kwargs):
        return self.data.get(key)

    def set_value(self, key, value, expires_in_sec=None, **kwargs):
        self.data[key] = value

    def delete_value(self, key, **kwargs):
        if isinstance(key, (list, tuple)):
            for item in key:
                self.data.pop(item, None)
            return
        self.data.pop(key, None)

    def set(self, key, value, nx=False, ex=None, **kwargs):
        if nx and key in self.raw:
            return None
        self.raw[key] = value
        return True

    def get(self, key, **kwargs):
        return self.raw.get(key)

    def delete(self, key, **kwargs):
        self.raw.pop(key, None)


class FrozenStatusCache(FakeCache):
    """Devuelve un estado congelado para forzar la carrera de dos requests."""

    def __init__(self):
        FakeCache.__init__(self)
        self.frozen = None

    def get_value(self, key, expires=False, **kwargs):
        if self.frozen is not None:
            return self.frozen
        return FakeCache.get_value(self, key, expires=expires, **kwargs)


class TestDocumentsSyncState(unittest.TestCase):

    def setUp(self):
        self.cache = FakeCache()
        self.patch_cache = patch.object(
            state, "_cache", side_effect=lambda: self.cache)
        self.patch_cache.start()
        self.addCleanup(self.patch_cache.stop)

    def test_estado_vacio_no_pendiente(self):
        status = state.compute()
        self.assertFalse(status["pending"])
        self.assertFalse(status["waiting_worker"])
        self.assertIsNone(status["success"])

    def test_encolado_queda_pendiente(self):
        state.mark_queued("job-1")
        status = state.compute()
        self.assertTrue(status["pending"])
        self.assertFalse(status["waiting_worker"])

    def test_encolado_sin_worker_pasa_a_waiting_worker(self):
        state.mark_queued("job-1")
        stored = self.cache.data[state.STATUS_KEY]
        stored["queued_at"] = time.time() - state.QUEUE_TIMEOUT - 1

        status = state.compute()

        self.assertFalse(status["pending"])
        self.assertTrue(status["waiting_worker"])

    def test_corriendo_queda_pendiente(self):
        state.mark_queued("job-1")
        state.mark_running("job-1")

        status = state.compute()

        self.assertTrue(status["pending"])
        self.assertFalse(status["waiting_worker"])

    def test_corriendo_sin_heartbeat_es_stale(self):
        state.mark_queued("job-1")
        state.mark_running("job-1")
        stored = self.cache.data[state.STATUS_KEY]
        old = time.time() - state.STALE_AFTER - 1
        stored["started_at"] = old
        stored["updated_at"] = old

        status = state.compute()

        self.assertTrue(status["stale"])
        self.assertFalse(status["pending"])

    def test_terminado_no_queda_pendiente_y_expone_resultado(self):
        state.mark_queued("job-1")
        state.mark_running("job-1")
        state.mark_finished("job-1", created_count=3, fetch_blocked=True)

        status = state.compute()

        self.assertFalse(status["pending"])
        self.assertTrue(status["success"])
        self.assertEqual(status["created_count"], 3)
        self.assertTrue(status["fetch_blocked"])

    def test_job_viejo_no_pisa_el_estado_del_nuevo(self):
        state.mark_queued("job-nuevo")
        state.mark_finished("job-viejo", success=False, error="viejo")

        stored = self.cache.data[state.STATUS_KEY]
        self.assertEqual(stored["job_id"], "job-nuevo")
        self.assertTrue(stored["queued"])


class TestRefreshDocumentsEnqueue(unittest.TestCase):

    def setUp(self):
        self.patch_frappe = patch.object(saw, "frappe", MagicMock())
        self.patch_frappe.start()
        self.addCleanup(self.patch_frappe.stop)

    def test_enqueue_encola_y_no_corre_inline(self):
        with patch.object(saw, "_is_in_memory_runtime", return_value=False), \
                patch.object(saw, "_enqueue_sync",
                             return_value={"success": True,
                                           "sync_enqueued": True}) as enqueue, \
                patch.object(saw, "_run_inline") as inline:
            result = saw.refresh_documents(enqueue=1)

        self.assertTrue(result["sync_enqueued"])
        enqueue.assert_called_once()
        inline.assert_not_called()

    def test_simulacion_corre_inline_aunque_enqueue(self):
        with patch.object(saw, "_is_in_memory_runtime", return_value=True), \
                patch.object(saw, "_enqueue_sync") as enqueue, \
                patch.object(saw, "_run_inline",
                             return_value={"success": True,
                                           "inline": True}) as inline:
            result = saw.refresh_documents(enqueue=1)

        self.assertTrue(result["inline"])
        enqueue.assert_not_called()
        inline.assert_called_once()

    def test_sin_enqueue_corre_inline(self):
        with patch.object(saw, "_is_in_memory_runtime", return_value=False), \
                patch.object(saw, "_enqueue_sync") as enqueue, \
                patch.object(saw, "_run_inline",
                             return_value={"success": True}) as inline:
            saw.refresh_documents()

        enqueue.assert_not_called()
        inline.assert_called_once()

    def test_enqueue_con_job_activo_no_encola_otro(self):
        with patch.object(saw, "frappe") as frappe_mock, \
                patch.object(saw.documents_sync_state, "get_status",
                             return_value={"job_id": "job-1", "queued": True}):
            result = saw._enqueue_sync()

        self.assertTrue(result["already_queued"])
        self.assertEqual(result["job_id"], "job-1")
        frappe_mock.enqueue.assert_not_called()

    def test_enqueue_programa_job_en_cola_long(self):
        with patch.object(saw, "frappe") as frappe_mock, \
                patch.object(saw.documents_sync_state, "get_status",
                             return_value={}), \
                patch.object(saw.documents_sync_state, "claim",
                             return_value=True) as claim, \
                patch.object(saw.documents_sync_state, "mark_queued") as queued:
            result = saw._enqueue_sync(
                nvfac_esta="T", nvfac_fini="01/11/2026",
                nvfac_ffin="30/11/2026", allow_fetch=True)

        self.assertTrue(result["sync_enqueued"])
        claim.assert_called_once()
        queued.assert_called_once()
        args, kwargs = frappe_mock.enqueue.call_args
        self.assertEqual(args[0], saw.SYNC_JOB_METHOD)
        self.assertEqual(kwargs["queue"], "long")
        self.assertEqual(kwargs["timeout"], 14400)
        self.assertEqual(kwargs["nvfac_esta"], "T")
        self.assertEqual(kwargs["nvfac_fini"], "01/11/2026")
        self.assertEqual(kwargs["allow_fetch"], True)

    def test_enqueue_falla_y_cierra_estado(self):
        with patch.object(saw, "frappe") as frappe_mock, \
                patch.object(saw.documents_sync_state, "get_status",
                             return_value={}), \
                patch.object(saw.documents_sync_state, "claim",
                             return_value=True), \
                patch.object(saw.documents_sync_state, "mark_queued"), \
                patch.object(saw.documents_sync_state, "mark_finished") as finished, \
                patch.object(saw.documents_sync_state, "release_guard") as release:
            frappe_mock.enqueue.side_effect = RuntimeError("redis down")
            result = saw._enqueue_sync()

        self.assertFalse(result["success"])
        finished.assert_called_once()
        release.assert_called_once()
        _, kwargs = finished.call_args
        self.assertFalse(kwargs.get("success", True))


class TestEnqueueSingleFlight(unittest.TestCase):
    """Dos requests simultaneos no deben encolar dos jobs (S5)."""

    def setUp(self):
        self.cache = FrozenStatusCache()
        self.patch_cache = patch.object(
            state, "_cache", side_effect=lambda: self.cache)
        self.patch_frappe = patch.object(saw, "frappe", MagicMock())
        self.patch_memory = patch.object(
            saw, "_is_in_memory_runtime", return_value=False)
        self.patch_cache.start()
        self.patch_frappe.start()
        self.patch_memory.start()
        self.addCleanup(self.patch_cache.stop)
        self.addCleanup(self.patch_frappe.stop)
        self.addCleanup(self.patch_memory.stop)

    def test_waiting_worker_sigue_encolado_no_se_reencola(self):
        state.mark_queued("job-a")
        self.cache.data[state.STATUS_KEY]["queued_at"] = (
            time.time() - state.QUEUE_TIMEOUT - 1)
        self.assertTrue(state.compute()["waiting_worker"])

        result = saw._enqueue_sync()

        saw.frappe.enqueue.assert_not_called()
        self.assertTrue(result.get("already_queued"))

    def test_dos_requests_simultaneos_encolan_uno_solo(self):
        self.cache.frozen = {}

        first = saw._enqueue_sync()
        second = saw._enqueue_sync()

        self.assertTrue(first.get("sync_enqueued"))
        self.assertEqual(saw.frappe.enqueue.call_count, 1)
        self.assertTrue(second.get("already_queued"))

    def test_guard_huerfano_se_roba_pasada_la_gracia(self):
        # Guard viejo sin estado activo (proceso muerto antes de mark_queued).
        state._cache().set(
            state._guard_key(),
            '{"job_id": "viejo", "claimed_at": 0}',
            nx=True,
            ex=state.GUARD_TTL,
        )

        result = saw._enqueue_sync()

        self.assertTrue(result.get("sync_enqueued"))
        self.assertEqual(saw.frappe.enqueue.call_count, 1)


class TestSyncByDateRangeEnqueue(unittest.TestCase):

    def setUp(self):
        self.frappe = MagicMock()
        self.patch_frappe = patch.object(saw, "frappe", self.frappe)
        self.patch_validate = patch.object(
            saw, "validate_date_range",
            return_value={"ok": True, "nvfac_fini": "01/11/2026",
                          "nvfac_ffin": "30/11/2026"})
        self.patch_refresh = patch.object(saw, "refresh_documents")
        self.patch_frappe.start()
        self.patch_validate.start()
        self.refresh = self.patch_refresh.start()
        self.addCleanup(self.patch_frappe.stop)
        self.addCleanup(self.patch_validate.stop)
        self.addCleanup(self.patch_refresh.stop)

    def test_reenvia_enqueue_al_refresh(self):
        self.refresh.return_value = {"success": True, "sync_enqueued": True}

        result = saw.sync_by_date_range("2026-11-01", "2026-11-30", enqueue=1)

        self.refresh.assert_called_once_with(
            nvfac_esta="T",
            nvfac_fini="01/11/2026",
            nvfac_ffin="30/11/2026",
            allow_fetch=True,
            enqueue=True,
        )
        self.assertTrue(result["sync_enqueued"])

    def test_sin_enqueue_no_agrega_kwarg(self):
        self.refresh.return_value = {"success": True}

        saw.sync_by_date_range("2026-11-01", "2026-11-30")

        kwargs = self.refresh.call_args[1]
        self.assertNotIn("enqueue", kwargs)


class TestRunDocumentsSyncJob(unittest.TestCase):

    def setUp(self):
        self.frappe = MagicMock()
        self.patch_frappe = patch.object(saw, "frappe", self.frappe)
        self.patch_frappe.start()
        self.addCleanup(self.patch_frappe.stop)

        self.patches = [
            patch.object(saw.sync_lock, "acquire",
                         return_value={"token": "tok"}),
            patch.object(saw.sync_lock, "heartbeat", return_value=True),
            patch.object(saw.sync_lock, "release"),
            patch.object(saw.documents_sync_state, "mark_running"),
            patch.object(saw.documents_sync_state, "touch"),
            patch.object(saw.documents_sync_state, "mark_finished"),
            patch.object(saw.documents_sync_state, "release_guard"),
        ]
        self.mocks = [p.start() for p in self.patches]
        for p in self.patches:
            self.addCleanup(p.stop)
        (_, _, self.release, self.mark_running, self.touch,
         self.mark_finished, self.release_guard) = self.mocks

    def test_corre_sync_y_cierra_estado_con_resultado(self):
        with patch.object(saw, "_run_sync_body", return_value={
                "success": True, "created_count": 2, "fetch_blocked": False,
                "approved": [], "enqueued": 0, "already_queued": False}):
            result = saw.run_documents_sync_job(job_id="job-1")

        self.assertTrue(result["success"])
        self.mark_running.assert_called_once_with("job-1")
        self.release.assert_called_once()
        self.release_guard.assert_called_once_with("job-1")
        _, kwargs = self.mark_finished.call_args
        self.assertEqual(kwargs["created_count"], 2)
        self.assertTrue(kwargs["success"])

    def test_lock_ocupado_cierra_como_skipped_locked(self):
        with patch.object(saw.sync_lock, "acquire", return_value=None), \
                patch.object(saw, "_run_sync_body") as body:
            result = saw.run_documents_sync_job(job_id="job-1")

        self.assertTrue(result["skipped"])
        body.assert_not_called()
        _, kwargs = self.mark_finished.call_args
        self.assertTrue(kwargs["skipped_locked"])
        self.release.assert_not_called()
        self.release_guard.assert_called_once_with("job-1")

    def test_error_del_sync_cierra_estado_y_hace_rollback(self):
        with patch.object(saw, "_run_sync_body", side_effect=RuntimeError("boom")):
            result = saw.run_documents_sync_job(job_id="job-1")

        self.assertFalse(result["success"])
        self.frappe.db.rollback.assert_called()
        self.frappe.log_error.assert_called()
        self.release_guard.assert_called_once_with("job-1")
        _, kwargs = self.mark_finished.call_args
        self.assertFalse(kwargs["success"])


if __name__ == "__main__":
    unittest.main()
