"""
sync_by_supplier.py (purchase_invoice)
=======================================
Sincronizacion de facturas de compra BAJO DEMANDA por proveedor, con
checkpoint por proveedor en el campo Supplier.qp_invoices_last_sync.

Estrategias (igual que recibos):
  - sync_by_supplier : on-demand (portal). Resuelve la fecha de inicio:
      1. supplier.qp_invoices_last_sync
      2. ultima fecha en qp_SP_PurchaseInvoice del proveedor
      3. qp_SP_MasterSetup.initial_sync_date (default 2024-01-01)
      Al finalizar con exito actualiza el checkpoint a NOW().
  - sync_full (cron fin de semana) : proveedores SIN checkpoint, desde
      initial_sync_date hasta NOW(); actualiza el checkpoint al terminar.
  - sync_incremental (cron diario) : proveedores CON checkpoint, desde el
      checkpoint hasta NOW(); actualiza al terminar.

Reglas:
  - Si un proveedor falla, NO se actualiza su checkpoint y el error queda
    en qp_SP_SyncLog (ventana Error) + Error Log.
  - Idempotente: get_existing_ids descarta facturas ya insertadas.
  - Lock por proveedor (lease con dueño + heartbeat + stale-steal): full e
    incremental no colisionan sobre el mismo proveedor y un sync fallido se
    desbloquea solo (TTL corto renovado por heartbeat).
"""

import time

import frappe
from datetime import datetime

from qp_supplier_front.uses_cases.purchase_invoice.sync_core import (
    sync_invoices_window,
)
from qp_supplier_front.infrastructure.adapters.fetch_adapter import (
    fetch_invoices as fetch_bearer,
    fetch_purchase_invoices,
)
from qp_supplier_front.infrastructure.adapters.fetch_oauth_adapter import (
    fetch_invoices as fetch_oauth,
)
from qp_supplier_front.infrastructure.adapters.filter_adapter import (
    get_last_creation,
    get_existing_ids,
    get_oldest_open_invoice,
)
from qp_supplier_front.infrastructure.adapters.commit_adapter import (
    commit,
    rollback,
    log_error,
)
from qp_supplier_front.infrastructure.adapters.log_adapter import build_sync_log_fn
from qp_supplier_front.infrastructure.strategies.registry import get_strategy
from qp_supplier_front.services.flow_config import resolve_flow
from qp_supplier_front.services.sync_window import (
    coerce_datetime,
    compute_sync_start,
    generate_date_windows,
    resolve_on_demand_start,
)
from qp_supplier_front.services.sync_checkpoint import (
    get_initial_sync_date,
    get_checkpoint,
    set_checkpoint,
    suppliers_without_checkpoint,
    suppliers_with_checkpoint,
)
from qp_supplier_front.services.sync_lock import (
    acquire,
    release,
    heartbeat,
)


FETCH_MAP = {
    "GP": fetch_purchase_invoices,
    "BC": fetch_oauth,
}

SYNC_TYPE = "Invoice"
SYNC_DOMAIN = "invoices"
CHECKPOINT_FIELD = "qp_invoices_last_sync"
FULL_SYNC_TIME_BUDGET_SECONDS = 3 * 60 * 60


def _supplier_domain(supplier_id):
    return "{}:{}".format(SYNC_DOMAIN, supplier_id)


def _log_skipped(skip):
    frappe.log_error(
        message="Document_No={doc_no}, Entry_No={entry}, Vendor_No={vendor}, "
        "LHCOrdenCompra='{value}' ({length} chars)".format(
            doc_no=skip.get("Document_No"),
            entry=skip.get("Entry_No"),
            vendor=skip.get("Vendor_No"),
            value=skip.get("LHCOrdenCompra"),
            length=skip.get("length"),
        ),
        title="BC Sync - LHCOrdenCompra excede limite",
    )


def _has_invoices(supplier_id, flow, fetch_fn):
    """Sonda barata antes de abrir las ventanas del historico.

    Llama UNA vez al endpoint por proveedor (sin rango de fechas) y usa la
    respuesta como "count": si no trae facturas no hay nada que sincronizar y
    se evitan las ~34 ventanas de 30 dias (cada una con su request y su
    posible 404). Aplica a los modos full y on_demand.
    """
    strategy = get_strategy(flow)
    result = fetch_fn(
        strategy["endpoints"]["per_supplier"],
        param=strategy["build_param"](supplier_id),
    )
    if not isinstance(result, dict):
        return True
    return bool(result.get(strategy["request_key"]) or [])


def _resolve_start(supplier_id, flow, mode, today):
    """Fecha de inicio segun la estrategia (full/incremental/on_demand)."""
    strategy = get_strategy(flow)
    initial = get_initial_sync_date()

    if mode == "full":
        return compute_sync_start(None, today, historical_start=initial)

    if mode == "incremental":
        start = compute_sync_start(
            get_checkpoint(supplier_id, CHECKPOINT_FIELD),
            today,
            historical_start=initial,
        )
        return _include_open_invoices(supplier_id, strategy, start)

    checkpoint = get_checkpoint(supplier_id, CHECKPOINT_FIELD)
    last_invoice = get_last_creation(
        strategy["doctype"],
        supplier_id,
        strategy["db_fields"]["order_field"],
    )
    start = resolve_on_demand_start(checkpoint, last_invoice, initial, today)
    return _include_open_invoices(supplier_id, strategy, start)


def _include_open_invoices(supplier_id, strategy, start):
    """Bring the window back to the oldest locally-open invoice.

    Open invoices are the only ones whose status can change (Abierto ->
    Historico). Once they are closed the window shrinks naturally.
    """
    oldest_open = get_oldest_open_invoice(
        strategy["doctype"],
        supplier_id,
        strategy["db_fields"]["order_field"],
    )
    oldest_open = coerce_datetime(oldest_open) if oldest_open else None

    if oldest_open and oldest_open < start:
        return oldest_open

    return start


def _safe_log_error(log_fn, w_start, w_end, error):
    try:
        log_fn(
            status="Error",
            window_start=w_start,
            window_end=w_end,
            error_message=error,
        )
    except Exception:
        pass


def _run_supplier(
    supplier_id,
    flow,
    mode,
    today,
    lock_domain=None,
    lock_token=None,
    has_invoices_fn=None,
):
    """Ejecuta el sync por ventanas para un proveedor. Reanima el lease
    (heartbeat) entre ventanas. No toca el checkpoint: eso lo decide el caller
    si todo fue ok.

    En full/on_demand primero consulta si el proveedor tiene facturas (una
    sola llamada). Si no tiene, no recorre las ventanas historicas.
    """
    strategy = get_strategy(flow)
    fetch_fn = FETCH_MAP.get(flow, fetch_bearer)

    if mode in ("full", "on_demand"):
        has_invoices_fn = has_invoices_fn or _has_invoices
        if not has_invoices_fn(supplier_id, flow, fetch_fn):
            return {"inserted": 0, "windows": 0}

    start = _resolve_start(supplier_id, flow, mode, today)

    total_inserted = 0
    windows_count = 0
    track_in_progress = mode in ("full", "on_demand")

    for w_start, w_end in generate_date_windows(start, today):
        windows_count += 1
        if lock_domain and lock_token:
            heartbeat(lock_domain, lock_token)

        log_fn = build_sync_log_fn(
            SYNC_TYPE,
            supplier_id,
            flow,
            mode,
            today,
            track_in_progress=track_in_progress,
        )
        try:
            result = sync_invoices_window(
                supplier_id=supplier_id,
                flow=flow,
                window_start=w_start,
                window_end=w_end,
                fetch_fn=fetch_fn,
                existing_ids_fn=get_existing_ids,
                commit_fn=commit,
                log_sync_fn=log_fn,
                now=str(today),
                log_skipped_fn=_log_skipped,
            )
            total_inserted += result["inserted"]
        except Exception as e:
            rollback()
            _safe_log_error(log_fn, w_start, w_end, str(e))
            commit()
            raise

    return {
        "inserted": total_inserted,
        "windows": windows_count,
    }


def _sweep(flow, supplier_ids, mode, time_budget_seconds=None):
    """Barrido por proveedor con lock individual y checkpoint por proveedor.

    Se corta elegantemente al agotar `time_budget_seconds` (default 3h): los
    proveedores ya procesados quedaron con checkpoint, asi que la proxima
    corrida continua donde esta. Evita que el job quede "pegado" hasta que lo
    mate el timeout.
    """
    today = datetime.now()
    total_inserted = 0
    ok = 0
    failed = 0
    started_at = time.time()
    budget = (
        FULL_SYNC_TIME_BUDGET_SECONDS
        if time_budget_seconds is None
        else time_budget_seconds
    )
    stopped = False

    for supplier_id in supplier_ids:
        if budget and (time.time() - started_at) >= budget:
            stopped = True
            break
        supplier_domain = _supplier_domain(supplier_id)
        lock = acquire(supplier_domain)
        if lock is None:
            continue
        token = lock["token"]
        try:
            result = _run_supplier(
                supplier_id,
                flow,
                mode,
                today,
                supplier_domain,
                token,
            )
            set_checkpoint(supplier_id, CHECKPOINT_FIELD, str(today))
            total_inserted += result["inserted"]
            ok += 1
        except Exception as e:
            rollback()
            log_error(
                message=str(e),
                title="Error sync purchase invoices: {} ({})".format(
                    supplier_id, flow
                ),
            )
            failed += 1
        finally:
            release(supplier_domain, token)

    return {
        "success": True,
        "inserted": total_inserted,
        "ok": ok,
        "failed": failed,
        "stopped": stopped,
    }


@frappe.whitelist()
def sync_by_supplier(supplier_id, flow="GP"):
    """On-demand (portal): sincroniza un proveedor desde el checkpoint/facturas
    previas/fecha inicial hasta ahora. Actualiza el checkpoint si todo ok."""
    supplier_domain = _supplier_domain(supplier_id)
    lock = acquire(supplier_domain)
    if lock is None:
        return {
            "success": True,
            "synced_count": 0,
            "windows": 0,
            "skipped": True,
        }
    token = lock["token"]
    today = datetime.now()
    try:
        result = _run_supplier(
            supplier_id,
            flow,
            "on_demand",
            today,
            supplier_domain,
            token,
        )
        set_checkpoint(supplier_id, CHECKPOINT_FIELD, str(today))
        return {
            "success": True,
            "synced_count": result["inserted"],
            "windows": result["windows"],
            "skipped": False,
        }
    except Exception as e:
        rollback()
        log_error(
            message=frappe.get_traceback(),
            title="Error sync purchase invoice: {} ({})".format(
                supplier_id, flow
            ),
        )
        return {
            "success": False,
            "error": str(e),
            "skipped": False,
        }
    finally:
        release(supplier_domain, token)


@frappe.whitelist()
def sync_all(flow=None):
    """Full por lotes (cron fin de semana): proveedores SIN checkpoint desde
    la fecha inicial global. Aqui solo se programa; el trabajo corre en
    segundo plano."""
    flow = resolve_flow(flow)
    frappe.enqueue(
        "qp_supplier_front.uses_cases.purchase_invoice.sync_by_supplier.sync_full_job",
        flow=flow,
        queue="long",
        timeout=14400,
        job_name="sync full purchase invoices",
    )
    return {"success": True, "enqueued": True}


@frappe.whitelist()
def sync_all_suppliers(flow=None):
    return sync_all(flow=flow)


@frappe.whitelist()
def sync_full(flow=None):
    return sync_all(flow=flow)


def sync_full_job(flow=None):
    flow = resolve_flow(flow)
    return _sweep(flow, suppliers_without_checkpoint(CHECKPOINT_FIELD), "full")


@frappe.whitelist()
def sync_incremental(flow=None):
    """Delta diario (cron 00:00): proveedores CON checkpoint, desde su
    checkpoint hasta ahora."""
    flow = resolve_flow(flow)
    return _sweep(flow, suppliers_with_checkpoint(CHECKPOINT_FIELD), "incremental")


def scheduled_sync_bc():
    return sync_incremental()