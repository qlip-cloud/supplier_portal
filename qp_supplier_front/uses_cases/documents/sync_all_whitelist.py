import uuid

import frappe
from qp_supplier_front.uses_cases.documents.sync_by_supplier import (
    sync_by_supplier,
    get_default_nvfac_fini,
    get_default_nvfac_ffin,
)
from qp_supplier_front.uses_cases.documents.sync_detail import sync_detail
from qp_supplier_front.uses_cases.documents.date_range import validate_date_range
from qp_supplier_front.services import documents_sync_state, sync_lock
from qp_supplier_front.services.document_sync import log_sync_progress
from qp_supplier_front.resources.documenteme import runtime
from qp_supplier_front.infrastructure.adapters.master_setup_source import (
    resolve_master_setup_source,
)
from qp_supplier_front.resources.documenteme.auto_assign import run_auto_assign
from qp_supplier_front.resources.documenteme.auto_approve import run_auto_approve
from qp_supplier_front.resources.documenteme.auto_reject import run_auto_reject
from qp_supplier_front.resources.documenteme.stale_status_alert import generate_stale_status_alerts

DOCUMENTS_LOCK_DOMAIN = "documents"
SYNC_JOB_METHOD = (
    "qp_supplier_front.uses_cases.documents.sync_all_whitelist."
    "run_documents_sync_job"
)


def get_company_tax_id(company_name):
    return frappe.get_doc("Company", company_name).tax_id


def _master_setup_source():
    """Adaptador de config (Real en modo real, memoria en simulador)."""
    data = runtime.resolve().get("data")
    return resolve_master_setup_source(data=data, frappe_module=frappe)


def is_new_invoice_fetch_blocked():
    """Guard de salida a produccion: bloquea la descarga de facturas nuevas.

    Lo lee qp_SP_MasterSetup.documenteme_block_new_invoice_fetch (Check).
    Bloquea SOLO la descarga (fases 1 y 2); asignacion, aprobacion, rechazo y
    alertas siguen corriendo con lo que ya existe localmente. La carga manual
    por rango (sync_by_date_range) pasa allow_fetch=True y no se ve afectada.
    """
    return _master_setup_source().new_invoice_fetch_blocked()


def _resolve_sync_runtime():
    """Retorna (send_request_fn, get_tax_id_fn, sync_persist) del composition root.

    En modo simulador las fases 1-2 del sync se sirven de fixtures JSON,
    la sesion se resetea y se siembra el escenario (seeds) en el nuevo store,
    y la persistencia es en memoria; nada se escribe en la base de datos real.
    La decision real vs simulado vive en runtime.resolve().
    """
    if runtime.is_simulation_enabled():
        _reset_simulation_session()
        _seed_simulation_scenario()
    components = runtime.resolve()
    return (components["sync_send_fn"], components["sync_tax_id_fn"],
            components["sync_persist"])


def _reset_simulation_session():
    """Nueva sesion de simulacion: descarta el store en memoria anterior."""
    from qp_supplier_front.simulation import session
    session.reset()


def _seed_simulation_scenario():
    """Siembra el escenario de referencia (PO, recibos, regla, config de
    asignacion) en el store de la sesion para alimentar approve/assign/reject."""
    from qp_supplier_front.simulation import seeds
    from qp_supplier_front.simulation import session
    seeds.seed_scenario(session.store())


def _sync_documents(nvfac_esta=None, nvfac_fini=None, nvfac_ffin=None,
                    doc_names=None, heartbeat_fn=None, allow_fetch=None):
    """Fase SINCRONA del flujo documenteme (no depende de workers).

    Genera primero las alertas de estatus no definitivo (>48h): solo leen
    qp_SP_DocumentDetail e insertan en la child table qp_SP_Alert, asi que
    se ejecutan aunque el sync posterior falle (red, permisos o workers).
    Luego descarga lineas + detalles (trae las facturas), asigna y encola la
    aprobacion en segundo plano. NO lanza el auto-rechazo aqui.

    `allow_fetch=None` resuelve el guard de qp_SP_MasterSetup
    (documenteme_block_new_invoice_fetch): bloqueado, se saltan las fases de
    descarga y el resto del pipeline corre sobre lo ya existente. El bypass
    explicito (allow_fetch=True) es exclusivo de la carga manual por rango.

    `heartbeat_fn` renueva el lease del lock global durante fases largas.

    Retorna {"created": [..], "approved": [..], "enqueued": int}.
    """
    run_documenteme_stale_status_alerts()

    send_request_fn, get_tax_id_fn, persist = _resolve_sync_runtime()

    fetch_blocked = is_new_invoice_fetch_blocked() if allow_fetch is None \
        else not allow_fetch

    created_names = []
    if not fetch_blocked:
        companies = frappe.get_all("Company", pluck="name")
        log_sync_progress(
            "sync_documents: descargando listado documenteme ({} empresa(s))".format(
                len(companies)
            )
        )

        for company_id in companies:
            log_sync_progress(
                "sync_documents: listando empresa={}".format(company_id)
            )
            sync_by_supplier(
                supplier_id=company_id,
                get_tax_id_fn=get_tax_id_fn,
                send_request_fn=send_request_fn,
                create_log_fn=persist["create_log"],
                create_lines_fn=persist["create_lines"],
                commit_fn=lambda: frappe.db.commit(),
                nvfac_esta=nvfac_esta,
                nvfac_fini=nvfac_fini,
                nvfac_ffin=nvfac_ffin,
            )
            if heartbeat_fn:
                heartbeat_fn()

        created_names = sync_detail(
            get_uncompleted_lines_fn=persist["get_uncompleted_lines"],
            send_request_fn=send_request_fn,
            create_document_detail_fn=persist["create_document_detail"],
            log_sync_attempt_fn=persist["log_sync_attempt"],
            mark_line_completed_fn=persist["mark_line_completed"],
            commit_fn=lambda: frappe.db.commit(),
            get_company_tax_id_fn=persist["get_log_company_tax_id"],
            heartbeat_fn=heartbeat_fn,
            log_fn=log_sync_progress,
            detail_exists_fn=persist.get("detail_exists"),
            mark_arrived_final_fn=persist.get("mark_arrived_final"),
        )
    else:
        log_sync_progress("sync_documents: descarga bloqueada (fetch_blocked)")

    created_names = created_names or []
    run_documenteme_auto_assign(doc_names or created_names)
    approve_result = run_documenteme_auto_approve(doc_names or created_names)

    return {
        "created": created_names,
        "approved": (approve_result or {}).get("approved") or [],
        "enqueued": (approve_result or {}).get("enqueued") or 0,
        "already_queued": (approve_result or {}).get("already_queued") or False,
        "fetch_blocked": fetch_blocked,
    }


def _truthy(value):
    """Normaliza valores que llegan como string desde el front (form_dict)."""
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _is_in_memory_runtime():
    """True en modo simulacion: el MemoryStore no cruza workers, corre inline."""
    try:
        data = runtime.resolve().get("data")
    except Exception:
        return False
    return data is not None and bool(getattr(data, "is_in_memory", False))


def _build_summary(sync_result, reject_result):
    """Resumen comun de sync_all / refresh_documents / job en background."""
    sync_result = sync_result or {}
    return {
        "success": True,
        "companies_count": len(frappe.get_all("Company", pluck="name")),
        "created_count": len(sync_result.get("created") or []),
        "fetch_blocked": sync_result.get("fetch_blocked", False),
        "rejected": (reject_result or {}).get("rejected") or [],
        "approved": sync_result.get("approved") or [],
        "enqueued": sync_result.get("enqueued", 0),
        "already_queued": sync_result.get("already_queued", False),
    }


def _run_sync_body(nvfac_esta=None, nvfac_fini=None, nvfac_ffin=None,
                   allow_fetch=None, heartbeat_fn=None):
    """Descarga + asignacion + encolado de aprobacion + rechazo (sin lock)."""
    sync_result = _sync_documents(
        nvfac_esta=nvfac_esta,
        nvfac_fini=nvfac_fini,
        nvfac_ffin=nvfac_ffin,
        heartbeat_fn=heartbeat_fn,
        allow_fetch=allow_fetch,
    )
    reject_result = _launch_reject((sync_result or {}).get("created"))
    return _build_summary(sync_result, reject_result)


def _run_inline(nvfac_esta=None, nvfac_fini=None, nvfac_ffin=None,
                allow_fetch=None, log_title="refresh_documents"):
    """Ejecuta el sync dentro del request (simulacion o enqueue=False)."""
    lock = sync_lock.acquire(DOCUMENTS_LOCK_DOMAIN)
    if not lock:
        return {
            "success": False,
            "skipped": True,
            "error": "Ya hay una sincronización en curso",
        }

    token = lock.get("token")
    heartbeat_fn = lambda: sync_lock.heartbeat(DOCUMENTS_LOCK_DOMAIN, token)
    try:
        return _run_sync_body(
            nvfac_esta=nvfac_esta,
            nvfac_fini=nvfac_fini,
            nvfac_ffin=nvfac_ffin,
            allow_fetch=allow_fetch,
            heartbeat_fn=heartbeat_fn,
        )
    except Exception:
        frappe.db.rollback()
        frappe.log_error(frappe.get_traceback(), log_title)
        return {"success": False, "error": "Internal error"}
    finally:
        sync_lock.release(DOCUMENTS_LOCK_DOMAIN, token)


def _job_active(status):
    """True si ya hay un job encolado o corriendo (incluye waiting_worker)."""
    status = status or {}
    return bool(status.get("queued") or status.get("running"))


def _already_queued_response(status):
    status = status or {}
    return {
        "success": True,
        "sync_enqueued": True,
        "already_queued": True,
        "job_id": status.get("job_id"),
    }


def _enqueue_sync(nvfac_esta=None, nvfac_fini=None, nvfac_ffin=None,
                  allow_fetch=None):
    """Encola el sync en la cola long y responde de inmediato.

    El front espera con polling el fin del job (`get_documents_sync_job_status`)
    conservando la vista bloqueada, igual que la ejecucion sincrona anterior.
    `claim` hace el single-flight de forma atomica: dos requests simultaneos
    no encolan dos jobs.
    """
    current = documents_sync_state.get_status()
    if _job_active(current):
        return _already_queued_response(current)

    job_id = uuid.uuid4().hex
    if not documents_sync_state.claim(job_id):
        return _already_queued_response(documents_sync_state.get_status())

    documents_sync_state.mark_queued(job_id)
    try:
        frappe.enqueue(
            SYNC_JOB_METHOD,
            job_id=job_id,
            nvfac_esta=nvfac_esta,
            nvfac_fini=nvfac_fini,
            nvfac_ffin=nvfac_ffin,
            allow_fetch=allow_fetch,
            queue="long",
            timeout=14400,
            job_name="documenteme documents sync",
        )
    except Exception:
        frappe.log_error(
            frappe.get_traceback(), "documenteme documents sync enqueue")
        documents_sync_state.mark_finished(
            job_id, success=False, error="No se pudo encolar la sincronización")
        documents_sync_state.release_guard(job_id)
        return {"success": False, "error": "No se pudo encolar la sincronización"}

    return {
        "success": True,
        "sync_enqueued": True,
        "job_id": job_id,
        "created_count": 0,
    }


def run_documents_sync_job(job_id=None, nvfac_esta=None, nvfac_fini=None,
                           nvfac_ffin=None, allow_fetch=None):
    """Job de fondo: mismo sync que el boton/rango, sin el timeout del proxy.

    Toma el lock global `documents` (single-flight real). Si otro sync lo
    tiene, cierra el estado como `skipped_locked` para que el front no espere.
    """
    documents_sync_state.mark_running(job_id)

    lock = sync_lock.acquire(DOCUMENTS_LOCK_DOMAIN)
    if not lock:
        documents_sync_state.mark_finished(
            job_id,
            success=False,
            skipped_locked=True,
            error="Ya hay una sincronización en curso",
        )
        documents_sync_state.release_guard(job_id)
        return {
            "success": False,
            "skipped": True,
            "error": "Ya hay una sincronización en curso",
        }

    token = lock.get("token")

    def heartbeat_fn():
        sync_lock.heartbeat(DOCUMENTS_LOCK_DOMAIN, token)
        documents_sync_state.touch(job_id)

    try:
        result = _run_sync_body(
            nvfac_esta=nvfac_esta,
            nvfac_fini=nvfac_fini,
            nvfac_ffin=nvfac_ffin,
            allow_fetch=allow_fetch,
            heartbeat_fn=heartbeat_fn,
        )
        frappe.db.commit()
        documents_sync_state.mark_finished(
            job_id,
            success=result.get("success", True),
            created_count=result.get("created_count", 0),
            fetch_blocked=result.get("fetch_blocked", False),
            approved=result.get("approved") or [],
            enqueued=result.get("enqueued", 0),
            already_queued=result.get("already_queued", False),
        )
        return result
    except Exception:
        frappe.db.rollback()
        frappe.log_error(frappe.get_traceback(), "documenteme documents sync job")
        documents_sync_state.mark_finished(
            job_id, success=False, error="Internal error")
        return {"success": False, "error": "Internal error"}
    finally:
        sync_lock.release(DOCUMENTS_LOCK_DOMAIN, token)
        documents_sync_state.release_guard(job_id)


def _launch_reject(doc_names):
    """Lanza el auto-rechazo EN SEGUNDO PLANO (job de fondo).

    En modo simulador (facade in-memory) el rechazo corre inline sobre el
    store de la sesion (el store no cruza workers); el resto encola el job
    de fondo real.
    """
    try:
        data = runtime.resolve().get("data")
        if data is not None and data.is_in_memory:
            from qp_supplier_front.simulation import reject_memory
            from qp_supplier_front.simulation import session
            result = reject_memory.run_reject(
                session.store(), doc_names=doc_names)
        else:
            result = run_auto_reject(enqueue=True, doc_names=doc_names)
        frappe.db.commit()
        return result
    except Exception:
        frappe.db.rollback()
        frappe.log_error(frappe.get_traceback(), "documenteme auto_reject sync_all")
        return None


def run_documenteme_auto_assign(doc_names=None):
    try:
        data = runtime.resolve().get("data")
        if data is not None and data.is_in_memory:
            from qp_supplier_front.simulation import assign_memory
            from qp_supplier_front.simulation import session
            assign_memory.run_auto_assign(session.store(), doc_names=doc_names)
        else:
            run_auto_assign(doc_names=doc_names)
        frappe.db.commit()

    except Exception:
        frappe.db.rollback()
        frappe.log_error(frappe.get_traceback(), "documenteme auto_assign sync_all")


def run_documenteme_auto_reject(doc_names=None):
    return _launch_reject(doc_names)


def run_documenteme_auto_approve(doc_names=None):
    try:
        result = run_auto_approve(enqueue=True, doc_names=doc_names)
        frappe.db.commit()
        return result

    except Exception:
        frappe.db.rollback()
        frappe.log_error(frappe.get_traceback(), "documenteme auto_approve sync_all")
        return None


def run_documenteme_stale_status_alerts():
    try:
        generate_stale_status_alerts()
        frappe.db.commit()

    except Exception:
        frappe.db.rollback()
        frappe.log_error(frappe.get_traceback(), "documenteme stale_status_alerts sync_all")


@frappe.whitelist()
def sync_all(nvfac_esta=None, nvfac_fini=None, nvfac_ffin=None):
    """Sincronizacion programada (cron 0 6 * * *, una vez al dia a las 6 AM).

    La descarga de facturas es SINCRONA dentro del lock (para no pisar a
    otro cron en curso). Al final se lanza el auto-rechazo en segundo plano
    sobre las facturas nuevas.

    Guard de salida a produccion: con documenteme_block_new_invoice_fetch
    activo el job es un NO-OP total (no descarga, no toma lock y no corre el
    pipeline), aunque se reactive el Scheduled Job Type o alguien invoque el
    metodo a mano. La unica via de carga es la manual por rango.
    """
    if is_new_invoice_fetch_blocked():
        return {
            "success": True,
            "skipped": True,
            "fetch_blocked": True,
            "created_count": 0,
            "approved": [],
            "rejected": [],
            "enqueued": 0,
            "message": "Descarga de facturas documenteme bloqueada por configuracion",
        }

    nvfac_fini = nvfac_fini if nvfac_fini is not None else get_default_nvfac_fini()
    nvfac_ffin = nvfac_ffin if nvfac_ffin is not None else get_default_nvfac_ffin()

    return _run_inline(
        nvfac_esta=nvfac_esta,
        nvfac_fini=nvfac_fini,
        nvfac_ffin=nvfac_ffin,
        log_title="sync_all",
    )


@frappe.whitelist()
def refresh_documents(nvfac_esta=None, nvfac_fini=None, nvfac_ffin=None,
                      allow_fetch=None, enqueue=False):
    """Refresco manual (boton) — single-flight por lock global.

    Con `enqueue=true` (el front) el trabajo pesado se encola en la cola
    `long` y el endpoint responde al instante; el front espera con polling
    (`get_documents_sync_job_status`) manteniendo la vista bloqueada, igual
    que cuando corria sincrono. Sin `enqueue` (scripts, tests, simulacion)
    corre inline como antes, dentro del lock `documents`.

    Con `allow_fetch=None` manda el guard de qp_SP_MasterSetup: si la descarga
    esta bloqueada, el boton conserva sus tareas (alertas, asignacion,
    aprobacion, rechazo) pero no trae facturas nuevas y responde
    `fetch_blocked: True`.
    """
    if _truthy(enqueue) and not _is_in_memory_runtime():
        return _enqueue_sync(nvfac_esta, nvfac_fini, nvfac_ffin, allow_fetch)

    return _run_inline(
        nvfac_esta=nvfac_esta,
        nvfac_fini=nvfac_fini,
        nvfac_ffin=nvfac_ffin,
        allow_fetch=allow_fetch,
        log_title="refresh_documents",
    )


@frappe.whitelist()
def sync_by_date_range(fecha_inicio, fecha_fin, enqueue=False):
    """Sincronizacion manual de documenteme por rango de fechas (contingencia).

    Emula el boton Actualizar del monitor documenteme, pero con un rango
    explicito de maximo 90 dias. Valida en el servidor (el front tambien
    valida) y delega en refresh_documents para reutilizar el lock global,
    la descarga por Company, la asignacion, el rechazo y la aprobacion.

    Con `enqueue=true` (el front) se encola en la cola `long` y se responde
    de inmediato: un rango de hasta 90 dias supera el timeout del proxy y
    devolvia 502. Sin `enqueue` corre inline como antes.

    Bypassa el guard de descarga (allow_fetch=True): es el unico camino para
    seguir cargando facturas mientras documenteme_block_new_invoice_fetch
    esta activo en produccion.
    """
    frappe.only_for("System Manager")

    validation = validate_date_range(fecha_inicio, fecha_fin)
    if not validation["ok"]:
        return {"success": False, "error": validation["error"]}

    kwargs = {
        "nvfac_esta": "T",
        "nvfac_fini": validation["nvfac_fini"],
        "nvfac_ffin": validation["nvfac_ffin"],
        "allow_fetch": True,
    }
    if _truthy(enqueue):
        kwargs["enqueue"] = True
    return refresh_documents(**kwargs)


@frappe.whitelist()
def unlock_documents_sync():
    """Desbloqueo manual del sync global (lock colgado sin worker/crash).

    Solo el usuario Administrator puede liberar el lock a mano: los demas
    usuarios deben esperar a que el lease venza o se libere solo.
    """
    if frappe.session.user != "Administrator":
        return {
            "success": False,
            "error": "No tiene permiso para desbloquear la sincronización",
        }
    sync_lock.force_release(DOCUMENTS_LOCK_DOMAIN)
    documents_sync_state.clear()
    return {"success": True, "locked": False}


@frappe.whitelist()
def get_documents_sync_status():
    """Estado del lock global de sincronizacion (para el polling del front).

    Solo expone si hay una sincronizacion en curso. El front no necesita (y no
    debe recibir) el dueno, las fechas ni los detalles internos del lock.
    """
    return {"locked": bool(sync_lock.get_status(DOCUMENTS_LOCK_DOMAIN))}


@frappe.whitelist()
def get_documents_sync_job_status():
    """Estado del job de sync encolado (boton Actualizar / por rango).

    El front lo consulta para mantener la vista bloqueada hasta que el job
    termina. No expone job_id ni marcas internas: solo si hay que esperar,
    si no hay worker, si quedo interrumpido y el resultado.
    """
    return documents_sync_state.compute()
