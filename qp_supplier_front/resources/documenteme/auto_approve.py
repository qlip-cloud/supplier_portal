# -*- coding: utf-8 -*-
"""
auto_approve.py (documenteme) — infraestructura
==============================================
Aprobacion automatica de facturas documenteme.

Replica el patron de auto_reject.py reutilizando el nucleo puro de
aprobacion (uses_cases/documenteme/approve):

1. Fase analisis: las facturas no definitivas que cumplen la regla
   factura - orden - recepcion (y montos) pasan a estado "V".
2. Fase creacion en BC: las facturas en "V" se envian a BC en lote (un solo
   payload con array) y pasan a estado "BCC" (Creada en BC). La aprobacion
   final ("A") se alcanza cuando el servicio de confirmacion (actualizar_
   documento) guarda el confirmation_id y la notificacion 030 -> 032 -> 033
   a documenteme tiene exito.

Los accesos a datos van por el facade de runtime (real o in-memory); no se
decide simulacion aqui. Si el facade es in-memory el job corre inline (el
store no cruza workers).
"""

import json
import time
import uuid

import frappe

from qp_supplier_front.resources.documenteme import runtime
from qp_supplier_front.resources.documenteme._approve_base import (
    approve_documents_core,
    is_service_supplier_doc,
    make_delivery_order_predicate,
    make_product_allocation,
    po_exists,
    po_supplier_match,
    receipt_bank,
    resolve_supplier_rule,
)
from qp_supplier_front.resources.documenteme.auto_reject import (
    resolve_rule as _resolve_rule,
)
from qp_supplier_front.uses_cases.documenteme.approve import (
    ANALYSIS_STATES,
    _allocate_registrables,
)
from qp_supplier_front.uses_cases.documenteme.conversion import is_cash_invoice
from qp_supplier_front.uses_cases.documenteme.notification_state import (
    is_pending_ueve,
)
from qp_supplier_front.uses_cases.documenteme.receipt_bank import DEFAULT_EPSILON
from qp_supplier_front.uses_cases.documenteme.revert_creation import (
    is_manual_only,
)
from qp_supplier_front.uses_cases.documenteme.timeline_origin import (
    automatic_timeline,
    system_job,
)
from qp_supplier_front.services.auto_approve_state import (
    clear_processing,
    mark_processing,
)

AUTO_APPROVE_JOB_METHOD = (
    "qp_supplier_front.resources.documenteme.auto_approve.approve_batch_job"
)
AUTO_APPROVE_STATUS_KEY = "documenteme_auto_approve_status"
AUTO_APPROVE_QUEUE_TIMEOUT = 2 * 60
AUTO_APPROVE_PENDING_KEY = "documenteme_auto_approve_pending"
AUTO_APPROVE_LOCK_KEY = "documenteme_auto_approve_lock"
AUTO_APPROVE_LOCK_TTL = 60 * 60
AUTO_APPROVE_LOCK_STALE = 5 * 60

# CONTADO — aprobacion automatica deshabilitada temporalmente en BC.
# El flujo de aprobacion del contado necesitara cambios; mientras tanto el
# contado NO se promueve a "V" dentro del flujo automatico de aprobacion ni se
# envia a BC automaticamente: se ASIGNA (resources/documenteme/auto_assign.py)
# y espera aprobacion manual. GP conserva el comportamiento anterior (regla de
# rechazo / proveedor de servicio). Al habilitar BC de nuevo, quitar este gate
# y actualizar docs/FLUJO-BC-DOCUMENTEME.md.
CASH_AUTO_APPROVE_BLOCKED_BACKEND = "BC"


def _cash_auto_approve_blocked(backend):
    """True si el contado no debe entrar al flujo automatico para `backend`."""
    return backend == CASH_AUTO_APPROVE_BLOCKED_BACKEND


def _is_blocked_cash(doc, backend):
    """True si `doc` es contado y su aprobacion automatica esta bloqueada."""
    if not _cash_auto_approve_blocked(backend):
        return False
    return is_cash_invoice(doc.get("nvfac_conv"))


def _set_status(job_id=None, force=False, **values):
    """Guarda el progreso del job en cache (efimero, para el polling del front).

    Con `job_id`, un job viejo no puede pisar el estado de uno nuevo: si el
    estado vigente pertenece a otro job, la escritura se ignora. `force=True`
    se usa al encolar (el job nuevo reemplaza el estado anterior).
    """
    try:
        cache = frappe.cache()
        current = cache.get_value(AUTO_APPROVE_STATUS_KEY)
        current = current if isinstance(current, dict) else {}
        if job_id is not None:
            if not force and current.get("job_id") not in (None, job_id):
                return
            values["job_id"] = job_id
        cache.set_value(
            AUTO_APPROVE_STATUS_KEY, values, expires_in_sec=3600)
    except Exception:
        pass


def get_auto_approve_status():
    try:
        status = frappe.cache().get_value(AUTO_APPROVE_STATUS_KEY)
        return status if isinstance(status, dict) else {}
    except Exception:
        return {}


def _add_pending(doc_names):
    """Acumula facturas que llegaron mientras habia un job pendiente."""
    try:
        cache = frappe.cache()
        current = cache.get_value(AUTO_APPROVE_PENDING_KEY)
        merged = set(current if isinstance(current, list) else [])
        merged.update(doc_names or [])
        cache.set_value(
            AUTO_APPROVE_PENDING_KEY, sorted(merged), expires_in_sec=3600)
    except Exception:
        pass


def _pop_pending():
    try:
        cache = frappe.cache()
        pending = cache.get_value(AUTO_APPROVE_PENDING_KEY)
        cache.delete_value(AUTO_APPROVE_PENDING_KEY)
        return list(pending) if isinstance(pending, list) else []
    except Exception:
        return []


def _merge_pending(doc_names):
    names = list(doc_names or [])
    for name in _pop_pending():
        if name not in names:
            names.append(name)
    return names


def _lock_key():
    """Clave del lock con prefijo de sitio (no compartir entre sites del bench)."""
    try:
        return frappe.cache().make_key(AUTO_APPROVE_LOCK_KEY)
    except Exception:
        return AUTO_APPROVE_LOCK_KEY


def _read_job_lock():
    try:
        raw = frappe.cache().get(_lock_key())
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        payload = json.loads(raw) if raw else {}
        return payload if isinstance(payload, dict) else {}
    except Exception:
        return {}


def _is_job_lock_stale(payload):
    """Sin heartbeat por `AUTO_APPROVE_LOCK_STALE` se asume huerfano."""
    updated_at = payload.get("updated_at") or 0
    return (time.time() - updated_at) > AUTO_APPROVE_LOCK_STALE


def _acquire_job_lock(token):
    """Lock del job: solo un approve_batch_job procesa a la vez (fail-open).

    El valor es JSON (token + updated_at) para poder robar un lock huerfano
    cuando el worker murio sin liberarlo (no se espera la hora del TTL).
    """
    try:
        cache = frappe.cache()
        key = _lock_key()
        payload = json.dumps({"token": token, "updated_at": time.time()})
        if cache.set(key, payload, nx=True, ex=AUTO_APPROVE_LOCK_TTL):
            return True
        if not _is_job_lock_stale(_read_job_lock()):
            return False
        cache.delete(key)
        return bool(cache.set(key, payload, nx=True, ex=AUTO_APPROVE_LOCK_TTL))
    except Exception:
        return True


def _touch_job_lock(token):
    """Renueva el lock mientras el job sigue vivo (evita robos por stale)."""
    try:
        cache = frappe.cache()
        key = _lock_key()
        if _read_job_lock().get("token") != token:
            return False
        cache.set(
            key,
            json.dumps({"token": token, "updated_at": time.time()}),
            ex=AUTO_APPROVE_LOCK_TTL,
        )
        return True
    except Exception:
        return True


def _release_job_lock(token):
    try:
        cache = frappe.cache()
        key = _lock_key()
        if _read_job_lock().get("token") != token:
            return
        cache.delete(key)
    except Exception:
        pass


def _filter_registrable(doc_names, backend=None):
    """Deja solo facturas listas para aprobar (V sin evento final).

    En BC excluye el contado: su aprobacion automatica esta deshabilitada
    temporalmente (`_is_blocked_cash`).
    """
    if backend is None:
        backend = _resolve_backend()
    names = [name for name in (doc_names or []) if name]
    if not names:
        return []
    fields = [
        "name", "nvfac_esta", "nvfac_ueve", "nvfac_conv",
        "qp_reverted_manual_only",
    ]
    data = _data()
    if data is None:
        docs = frappe.get_all(
            "qp_SP_DocumentDetail",
            filters={"name": ["in", names]},
            fields=fields,
        )
    else:
        docs = data.get_all(
            "qp_SP_DocumentDetail",
            filters={"name": ["in", names]},
            fields=fields,
        )
    ready = set(
        doc.get("name") for doc in docs or []
        if doc.get("nvfac_esta") == "V"
        and is_pending_ueve(doc.get("nvfac_ueve"))
        and not _is_blocked_cash(doc, backend)
        and not is_manual_only(doc)
    )
    return [name for name in names if name in ready]


def _is_job_pending():
    status = get_auto_approve_status()
    return bool(status.get("running") or status.get("queued"))


@frappe.whitelist()
def retry_auto_approve():
    """Fuerza un nuevo encolado cuando no hay worker (estado queued colgado).

    Solo el Administrator puede reintentar: es una accion operativa y no debe
    exponerse a cualquier usuario del portal.
    """
    if frappe.session.user != "Administrator":
        return {
            "approved": [],
            "errors": [],
            "skipped": True,
            "error": "No tiene permiso para reintentar la aprobación",
        }
    status = get_auto_approve_status()
    if status.get("running"):
        return {
            "approved": [],
            "errors": [],
            "skipped": True,
            "error": "Hay una aprobación en curso",
        }
    return run_auto_approve(enqueue=True, force=True)


def _with_pending(status):
    """Agrega `pending`/`waiting_worker` al estado del job.

    `pending` es True mientras corre o esta en cola dentro del timeout. Si
    sigue encolado pasado el timeout se asume que no hay worker activo y se
    marca `waiting_worker`, para que el front no espere indefinidamente.
    """
    status = dict(status or {})
    running = bool(status.get("running"))
    queued = bool(status.get("queued"))
    age = time.time() - (status.get("queued_at") or 0)
    waiting_worker = queued and not running and age > AUTO_APPROVE_QUEUE_TIMEOUT
    status["waiting_worker"] = bool(waiting_worker)
    status["pending"] = bool(running or (queued and not waiting_worker))
    return status


@frappe.whitelist()
def get_auto_approve_job_status():
    """Estado minimo del ultimo job de auto-aprobacion para el polling.

    No expone job_id, conteos ni marcas de tiempo internas: el front solo
    necesita saber si sigue pendiente y si quedo a la espera de un worker.
    """
    status = _with_pending(get_auto_approve_status())
    return {
        "pending": bool(status.get("pending")),
        "waiting_worker": bool(status.get("waiting_worker")),
    }


def _data():
    """Facade de datos en simulacion (memoria) o None en modo real."""
    return runtime.resolve().get("data")


def _resolve_backend(default="BC"):
    """Backend de creacion de facturas (GP/BC) o el default del MasterSetup.

    Igual que resources/documenteme/approve.resolve_backend, para que la
    aprobacion automatica use el mismo backend que la manual (necesario en
    GP para que los proveedores de servicio se aprueben sin OC/recepcion).
    Lee via el adaptador de config (memoria en simulacion, frappe en real);
    si el campo no puede leerse se asume BC.
    """
    try:
        value = _master_setup_source().documenteme_backend()
    except Exception:
        return default
    if value in ("GP", "BC"):
        return str(value).upper()
    return default


def _claimed_invoice_numbers():
    """Facturas con al menos un recibo reclamado manualmente (seleccion en
    curso). Se excluyen del flujo automatico (manual excluye auto)."""
    components = runtime.resolve()
    fn = components.get("claimed_invoice_numbers_fn")
    if fn is None:
        from qp_supplier_front.infrastructure.adapters.receipt_claim_adapter import (
            claimed_invoice_numbers,
        )
        return claimed_invoice_numbers()
    return fn()


def _callbacks():
    return runtime.resolve().get("approve_callbacks") or {}


def _master_setup_source(master_setup=None):
    """Adaptador de config del setup (memoria o real), inyectable."""
    if master_setup is not None:
        return master_setup
    from qp_supplier_front.infrastructure.adapters.master_setup_source import (
        resolve_master_setup_source,
    )
    return resolve_master_setup_source(data=_data(), frappe_module=frappe)


def is_auto_approve_enabled(master_setup=None):
    source = _master_setup_source(master_setup)
    return bool(source.auto_approve_enabled())


def get_analysis_candidates(doc_names=None):
    filters = {
        "nvfac_esta": ["in", ANALYSIS_STATES],
    }
    if doc_names:
        filters["name"] = ["in", list(doc_names)]

    data = _data()
    claimed = _claimed_invoice_numbers()
    if data is None:
        docs = frappe.get_all(
            "qp_SP_DocumentDetail",
            filters=filters,
            fields=[
                "name",
                "nvfac_nume",
                "nvpro_ndoc",
                "nvfac_orde",
                "nvfac_rece",
                "nvfac_totp",
                "nvfac_stot",
                "nvfac_esta",
                "nvfac_ueve",
                "nvfac_conv",
                "nvtip_docu",
                "qp_reverted_manual_only",
            ],
        )
    else:
        docs = data.get_all(
            "qp_SP_DocumentDetail",
            filters=filters,
            fields=[
                "name",
                "nvfac_nume",
                "nvpro_ndoc",
                "nvfac_orde",
                "nvfac_rece",
                "nvfac_totp",
                "nvfac_stot",
                "nvfac_esta",
                "nvfac_ueve",
                "nvfac_conv",
                "nvtip_docu",
                "qp_reverted_manual_only",
            ],
        )
    pending = [
        doc for doc in (docs or [])
        if is_pending_ueve(doc.get("nvfac_ueve"))
        and not is_manual_only(doc)
    ]
    return [doc for doc in pending if doc.get("nvfac_nume") not in claimed]


@system_job
@automatic_timeline
def promote_eligible_to_v(doc_names=None, backend=None):
    """Fase analisis: promueve a "V" solo facturas con combinacion real.

    Reparte el banco cooperativamente por orden de compra (_allocate_registrables,
    el mismo reparto que usa la aprobacion). Solo las facturas que OBTIENEN una
    combinacion exacta de recepciones no consumidas suben a "V"; las perdedoras
    quedan en "E" y seran asignadas por el flujo de asignacion. Si en un ciclo
    posterior llegan recibos que la completan, vuelve a ser candidata y se
    promueve (independientemente de si ya esta asignada: la asignacion no
    bloquea la auto-aprobacion cuando la factura se completa).

    En backend GP, los proveedores de servicio (qp_is_service_supplier) se
    promueven aunque no tengan OC ni recepciones (salvo que su propia regla de
    auto-rechazo lo bloquee).

    En backend BC las facturas de CONTADO se excluyen: su aprobacion automatica
    esta deshabilitada temporalmente y se resuelven por asignacion
    (`_is_blocked_cash`).
    """
    if backend is None:
        backend = _resolve_backend()
    data = _data()
    cb = _callbacks()
    po_ok = cb.get("po_exists_fn", po_exists)
    bank_fn = cb.get("receipt_bank_fn", receipt_bank)
    resolve_rule = cb.get("resolve_rule_fn", _resolve_rule)
    po_supplier_match_fn = cb.get("po_supplier_match_fn", po_supplier_match)

    is_service_supplier_fn = None
    resolve_supplier_rule_fn = None
    is_home_delivery_fn = None
    if backend == "GP":
        is_service_supplier_fn = cb.get(
            "is_service_supplier_fn", is_service_supplier_doc)
        resolve_supplier_rule_fn = cb.get(
            "resolve_supplier_rule_fn", resolve_supplier_rule)
    else:
        is_home_delivery_fn = make_delivery_order_predicate(data)

    candidates = [
        doc
        for doc in get_analysis_candidates(doc_names)
        if doc.get("nvfac_esta") != "V"
        and not _is_blocked_cash(doc, backend)
    ]
    from qp_supplier_front.infrastructure.adapters.approval_margin_adapter import (
        ApprovalMarginResolver,
    )
    from qp_supplier_front.infrastructure.adapters.master_setup_source import (
        MARGIN_SCOPE_DOCUMENTEME,
    )
    margin_resolver = ApprovalMarginResolver(
        scope=MARGIN_SCOPE_DOCUMENTEME, data=data, frappe_module=frappe
    )
    margin_resolver.prefetch(candidates)
    allocation_fn = make_product_allocation(
        data,
        backend,
        cb,
        is_service_supplier_fn=is_service_supplier_fn,
        resolve_supplier_rule_fn=resolve_supplier_rule_fn,
        is_home_delivery_fn=is_home_delivery_fn,
    )
    if allocation_fn is not None:
        valid, _errors, _allocation = allocation_fn(candidates)
    else:
        valid, _errors, _allocation = _allocate_registrables(
            candidates,
            po_ok,
            bank_fn,
            DEFAULT_EPSILON,
            resolve_rule_fn=resolve_rule,
            is_service_supplier_fn=is_service_supplier_fn,
            resolve_supplier_rule_fn=resolve_supplier_rule_fn,
            po_supplier_match_fn=po_supplier_match_fn,
            is_home_delivery_fn=is_home_delivery_fn,
            cash_without_po_blocks=(backend != "GP"),
            margin_fn=margin_resolver.epsilon_for,
        )

    promoted = []
    for doc in valid:
        if data is None:
            from qp_supplier_front.infrastructure.adapters.timeline_adapter import (
                RealTimelineAdapter,
            )
            RealTimelineAdapter(frappe_module=frappe).set_state(doc.get("name"), "V")
        else:
            data.timeline.set_state(doc.get("name"), "V")
        promoted.append(doc.get("nvfac_nume"))
    if data is None:
        frappe.db.commit()
    else:
        data.commit()
    return promoted


def get_v_doc_names(doc_names=None, backend=None):
    if backend is None:
        backend = _resolve_backend()
    filters = {
        "nvfac_esta": "V",
    }
    if doc_names:
        filters["name"] = ["in", list(doc_names)]

    data = _data()
    if data is None:
        docs = frappe.get_all(
            "qp_SP_DocumentDetail",
            filters=filters,
            fields=[
                "name", "nvfac_nume", "nvfac_ueve", "nvfac_conv",
                "qp_reverted_manual_only",
            ],
        )
    else:
        docs = data.get_all(
            "qp_SP_DocumentDetail",
            filters=filters,
            fields=[
                "name", "nvfac_nume", "nvfac_ueve", "nvfac_conv",
                "qp_reverted_manual_only",
            ],
        )
    docs = [
        doc for doc in (docs or [])
        if is_pending_ueve(
            doc.get("nvfac_ueve") if isinstance(doc, dict) else None
        )
        and not (
            isinstance(doc, dict) and _is_blocked_cash(doc, backend)
        )
        and not is_manual_only(doc)
    ]

    claimed = _claimed_invoice_numbers()
    names = []
    claimed_positions = set()
    for doc in docs:
        if isinstance(doc, dict):
            names.append(doc.get("name"))
            if doc.get("nvfac_nume") in claimed:
                claimed_positions.add(doc.get("name"))
        else:
            names.append(doc)
    return [name for name in names if name not in claimed_positions]


@system_job
@automatic_timeline
def run_auto_approve(enqueue=True, doc_names=None, force=False):
    data = _data()
    if not is_auto_approve_enabled():
        return {"approved": [], "errors": [], "skipped": True}

    backend = _resolve_backend()
    promoted = promote_eligible_to_v(doc_names, backend=backend)

    doc_names = get_v_doc_names(doc_names, backend=backend)
    if not doc_names:
        return {"approved": [], "errors": [], "skipped": False}

    if enqueue and (data is None or not data.is_in_memory):
        if not force and _is_job_pending():
            # Ya hay un job en cola/corriendo: no encolar otro, acumular.
            _add_pending(doc_names)
            mark_processing(doc_names)
            return {
                "approved": [],
                "errors": [],
                "skipped": False,
                "enqueued": 0,
                "already_queued": True,
                "promoted": promoted,
            }
        job_id = uuid.uuid4().hex
        _set_status(
            job_id=job_id, force=True, running=False, queued=True,
            total=len(doc_names), done=0, queued_at=time.time(),
        )
        frappe.enqueue(
            AUTO_APPROVE_JOB_METHOD,
            doc_names=doc_names,
            job_id=job_id,
            queue="long",
            timeout=14400,
            job_name="auto approve documents",
        )
        mark_processing(doc_names)
        return {
            "approved": [],
            "errors": [],
            "skipped": False,
            "enqueued": len(doc_names),
            "promoted": promoted,
        }

    result = approve_batch_job(doc_names)
    return {
        "approved": result.get("approved", []),
        "errors": result.get("errors", []),
        "skipped": False,
        "promoted": promoted,
    }


@automatic_timeline
def auto_approve_now(doc_names=None):
    return run_auto_approve(enqueue=False, doc_names=doc_names)


@system_job
@automatic_timeline
def approve_batch_job(doc_names, job_id=None):
    started_at = time.time()
    data = _data()
    backend = _resolve_backend()
    in_memory = data is not None and getattr(data, "is_in_memory", False)
    token = job_id or uuid.uuid4().hex
    if not in_memory and not _acquire_job_lock(token):
        # Otro job esta procesando: fusionar y salir (evita el doble envio a BC).
        # El estado se cierra con guarda de job_id: si el job en curso es de
        # este mismo site su estado no se pisa; si el lock es huerfano (nuestro
        # job_id) se libera al front para que no quede esperando al worker.
        _add_pending(doc_names)
        _set_status(
            job_id=job_id, running=False, queued=False,
            finished_at=time.time(), skipped_locked=True,
        )
        return {"approved": [], "errors": [], "skipped": True}

    result = {"approved": [], "errors": []}
    tracked = set(doc_names or [])
    try:
        names = list(doc_names or [])
        while True:
            # Re-filtrar en cada vuelta: descarta facturas ya aprobadas por un
            # job previo y toma las que se acumularon mientras este corria.
            names = _filter_registrable(
                names if in_memory else _merge_pending(names), backend)
            tracked.update(names)
            if not names:
                break
            if not in_memory:
                _touch_job_lock(token)
            _set_status(
                job_id=job_id, running=True, queued=False, total=len(names),
                done=0, started_at=started_at, queued_at=None,
            )
            batch = approve_documents_core(
                names, backend=backend
            )
            _merge_result(result, batch)
            data = _data()
            _demote_unregistrable(batch, data)
            if data is None:
                frappe.db.commit()
            else:
                data.commit()

            for err in batch.get("errors", []):
                frappe.log_error(
                    message="Factura {}: {}".format(
                        err.get("nvfac_nume"), err.get("error")
                    ),
                    title="Auto approve - error",
                )
            names = []

        return result
    finally:
        clear_processing(tracked)
        _set_status(
            job_id=job_id, running=False, queued=False,
            done=len(result.get("approved", [])),
            started_at=started_at,
            finished_at=time.time(),
            approved=len(result.get("approved", [])),
        )
        if not in_memory:
            _release_job_lock(token)


def _merge_result(target, batch):
    if not batch:
        return
    for key in ("approved", "errors", "unregistrable"):
        if batch.get(key):
            target.setdefault(key, []).extend(batch.get(key))


def _demote_unregistrable(result, data):
    """Red de seguridad: devuelve a "E" facturas "V" sin combinacion de recibos.

    Una factura promovida a "V" que al aprobarse no logra combinacion de
    recepciones (p. ej. otra factura de la misma OC se quedo con los recibos)
    vuelve a "E" (En Validación) en lugar de quedar atascada en "V". No inserta
    alerta: el proximo ciclo la re-evalua y, si llegan recibos que la completen,
    se vuelve a promover y aprobar; mientras tanto queda disponible para que el
    flujo de asignacion la asigne.
    """
    for item in (result.get("unregistrable") or []):
        name = item.get("name")
        if not name:
            continue
        if data is None:
            from qp_supplier_front.infrastructure.adapters.timeline_adapter import (
                RealTimelineAdapter,
            )
            RealTimelineAdapter(frappe_module=frappe).set_state(name, "E")
        else:
            data.timeline.set_state(name, "E")


@frappe.whitelist()
def auto_approve():
    try:
        result = run_auto_approve()
        _data().commit() if _data() is not None else frappe.db.commit()
        return {"success": True, "data": result}
    except Exception as error:
        frappe.db.rollback()
        frappe.log_error(frappe.get_traceback(), "auto_approve")
        return {"success": False, "error": str(error)}