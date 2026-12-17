# -*- coding: utf-8 -*-
"""
documents_sync_state.py
=======================
Estado transitorio (cache) del job de sincronizacion documenteme que se
encola para no bloquear el request HTTP (boton Actualizar y carga por rango).

El front consulta `get_documents_sync_job_status` hasta que el job termina;
mientras `pending` sea True mantiene la vista bloqueada. El estado es solo
una senal de UI: la fuente de verdad del avance sigue siendo el lock global
`documents` (services/sync_lock.py) y `qp_SP_DocumentSyncLog`.

Se lee con `expires=True` para no guardar un `None` en la cache local del
proceso cuando todavia no existe el estado (taparia el valor escrito por el
otro proceso en la misma sesion).
"""

import json
import time

STATUS_KEY = "documenteme_documents_sync_status"
STATUS_TTL = 2 * 60 * 60
QUEUE_TIMEOUT = 2 * 60
STALE_AFTER = 15 * 60
GUARD_KEY = "documenteme_documents_sync_guard"
GUARD_TTL = STATUS_TTL
GUARD_GRACE = 2 * 60


def _cache():
    import frappe
    return frappe.cache()


def get_status():
    try:
        status = _cache().get_value(STATUS_KEY, expires=True)
        return status if isinstance(status, dict) else {}
    except Exception:
        return {}


def _write(job_id=None, force=False, **values):
    """Guarda/actualiza el estado del job (merge, con guarda por job_id).

    `force=True` arranca un estado nuevo (al encolar). Sin `force`, un job
    viejo no puede pisar el estado de uno mas nuevo: si el estado vigente
    pertenece a otro job, la escritura se ignora.
    """
    try:
        cache = _cache()
        current = cache.get_value(STATUS_KEY, expires=True)
        current = current if isinstance(current, dict) else {}
        if job_id is not None and not force:
            owner = current.get("job_id")
            if owner not in (None, job_id):
                return
        payload = {} if force else dict(current)
        payload.update(values)
        if job_id is not None:
            payload["job_id"] = job_id
        payload["updated_at"] = time.time()
        cache.set_value(STATUS_KEY, payload, expires_in_sec=STATUS_TTL)
    except Exception:
        pass


def mark_queued(job_id):
    """Estado inicial: job encolado, todavia sin worker."""
    _write(
        job_id=job_id, force=True, queued=True, running=False,
        queued_at=time.time(), success=None, error=None, created_count=0,
        fetch_blocked=False, skipped_locked=False,
    )


def mark_running(job_id):
    """El worker tomo el job y empezo a sincronizar."""
    _write(job_id=job_id, queued=False, running=True, started_at=time.time())


def touch(job_id):
    """Heartbeat del job (se llama durante el sync para detectar workers muertos)."""
    _write(job_id=job_id)


def mark_finished(job_id, success=True, **values):
    """Cierra el estado; el front lo lee y libera la vista."""
    payload = {
        "queued": False,
        "running": False,
        "finished_at": time.time(),
        "success": bool(success),
    }
    payload.update(values)
    _write(job_id=job_id, **payload)


def clear():
    """Limpia el estado y el guard de encolado (desbloqueo manual)."""
    try:
        cache = _cache()
        cache.delete_value(STATUS_KEY)
        cache.delete(_guard_key())
    except Exception:
        pass


def _guard_key():
    try:
        return _cache().make_key(GUARD_KEY)
    except Exception:
        return GUARD_KEY


def _read_guard():
    try:
        raw = _cache().get(_guard_key())
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8")
        if not raw:
            return {}
        if raw.startswith("{"):
            payload = json.loads(raw)
            return payload if isinstance(payload, dict) else {}
        return {"job_id": raw, "claimed_at": 0}
    except Exception:
        return {}


def guard_grace_active():
    """True si el guard es reciente (job entre claim y mark_queued)."""
    guard = _read_guard()
    claimed_at = guard.get("claimed_at") or 0
    return bool(guard.get("job_id")) and (time.time() - claimed_at) <= GUARD_GRACE


def claim(job_id):
    """Toma el derecho exclusivo de encolar un job (single-flight atomico).

    SET NX sobre una clave aparte del estado: dos requests simultaneos no
    encolan dos jobs. Un guard reciente sin estado es un claim en curso, no
    un huerfano; solo se roba pasado `GUARD_GRACE` sin estado activo.
    """
    try:
        cache = _cache()
        key = _guard_key()
        payload = json.dumps({"job_id": job_id, "claimed_at": time.time()})
        if cache.set(key, payload, nx=True, ex=GUARD_TTL):
            return True

        guard = _read_guard()
        age = time.time() - (guard.get("claimed_at") or 0)
        current = get_status()
        if bool(current.get("queued") or current.get("running")):
            return False
        if age <= GUARD_GRACE:
            return False
        cache.delete(key)
        return bool(cache.set(key, payload, nx=True, ex=GUARD_TTL))
    except Exception:
        return True


def release_guard(job_id):
    """Libera el guard solo si pertenece al job indicado."""
    try:
        cache = _cache()
        key = _guard_key()
        if _read_guard().get("job_id") != job_id:
            return
        cache.delete(key)
    except Exception:
        pass


def compute(status=None):
    """Estado publico para el polling del front (sin job_id ni marcas).

    - `pending`: hay que seguir esperando (encolado o corriendo).
    - `waiting_worker`: encolado sin worker pasado `QUEUE_TIMEOUT`.
    - `stale`: corriendo sin heartbeat pasado `STALE_AFTER` (worker muerto).
    """
    explicit = isinstance(status, dict)
    status = status if explicit else get_status()
    running = bool(status.get("running"))
    queued = bool(status.get("queued"))
    now = time.time()
    queued_age = now - (status.get("queued_at") or 0)
    waiting_worker = queued and not running and queued_age > QUEUE_TIMEOUT
    updated = status.get("updated_at") or status.get("started_at") or 0
    stale = running and updated and (now - updated) > STALE_AFTER
    in_grace = (not explicit) and (not status) and guard_grace_active()
    pending = bool(
        (running and not stale)
        or (queued and not waiting_worker)
        or in_grace
    )
    return {
        "pending": pending,
        "waiting_worker": bool(waiting_worker),
        "stale": bool(stale),
        "success": status.get("success"),
        "error": status.get("error"),
        "created_count": status.get("created_count", 0),
        "fetch_blocked": bool(status.get("fetch_blocked")),
        "skipped_locked": bool(status.get("skipped_locked")),
    }


def is_pending(status=None):
    return bool(compute(status)["pending"])
