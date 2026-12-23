# -*- coding: utf-8 -*-
"""
so_revalidation.py (documenteme) — infraestructura
==================================================
Revalidacion automatica de facturas en estado `SO` ("Sin OC").

Regla de negocio: una factura puede quedar en `SO` cuando su OC declarada no
es valida (vacia, inexistente o de otro proveedor), pero NO puede permanecer
en `SO` cuando la OC ya es valida. La OC valida se calcula con el mismo
criterio de la asignacion/entrega: existe la Purchase Order y pertenece al
proveedor de la factura (`valid_purchase_orders`).

Disparo: job periodico acotado (cada 10 min, cola short) con lock Redis para
evitar corridas simultaneas. No hay hooks por Purchase Order: las POs llegan
por cargas masivas (REST/SQL) y consultar la tabla de detalles por cada PO
seria costoso. El job hace un numero fijo de consultas (detalles SO con OC,
POs en lote y proveedores en lote) y solo actua si hay facturas promovibles.

Flujo para cada factura promovible:
  1. `promote_pending_oc_with_valid_po` pasa SO -> E, registra historial
     automatico y limpia/reasigna al grupo de la OC.
  2. `run_auto_assign` asigna segun el grupo de la OC (flujo normal).
  3. `run_auto_approve(enqueue=True)` encola la aprobacion automatica segun
     las reglas vigentes (solo si `auto_approve` esta configurado).

El mismo camino lo usa el patch de backfill para las facturas ya trabadas.
"""

import frappe

from qp_supplier_front.resources.documenteme.auto_approve import (
    run_auto_approve,
)
from qp_supplier_front.resources.documenteme.auto_assign import (
    promote_pending_oc_with_valid_po,
    run_auto_assign,
)
from qp_supplier_front.services import sync_lock
from qp_supplier_front.uses_cases.documenteme.timeline_origin import (
    automatic_timeline,
    system_job,
)

LOCK_DOMAIN = "documenteme_so_revalidation"
BATCH_LIMIT = 200
JOB_METHOD = (
    "qp_supplier_front.resources.documenteme.so_revalidation."
    "run_so_revalidation_job"
)


@automatic_timeline
def revalidate_pending_oc(doc_names=None, limit=BATCH_LIMIT,
                          auto_approve=True):
    """Promueve SO -> E las facturas con OC valida y sigue el flujo normal.

    Retorna {"promoted": [...], "assigned": [...], "auto_approve": ...}.
    Sin facturas promovibles no consulta asignacion ni aprobacion.
    """
    promoted = promote_pending_oc_with_valid_po(
        doc_names=doc_names, limit=limit)
    if not promoted:
        return {"promoted": [], "assigned": [], "auto_approve": None}

    assigned = run_auto_assign(doc_names=promoted) or []
    approve_result = None
    if auto_approve:
        # Confirmar la promocion/asignacion antes de encolar la aprobacion,
        # igual que el flujo manual (el worker lee el estado ya persistido).
        frappe.db.commit()
        approve_result = run_auto_approve(enqueue=True, doc_names=promoted)
    return {
        "promoted": promoted,
        "assigned": assigned,
        "auto_approve": approve_result,
    }


@system_job
def run_so_revalidation_job():
    """Entrypoint del scheduler (cada 10 min, cola short).

    Lock Redis single-flight: si ya hay una corrida en curso retorna
    `skipped` sin consultar la base. Cualquier error se registra sin romper
    el scheduler.
    """
    lock = sync_lock.acquire(LOCK_DOMAIN)
    if not lock:
        return {"skipped": True, "reason": "locked"}
    token = lock.get("token")
    try:
        result = revalidate_pending_oc()
        frappe.db.commit()
        return result
    except Exception:
        frappe.db.rollback()
        frappe.log_error(
            frappe.get_traceback(), "documenteme so revalidation")
        return {"error": True}
    finally:
        sync_lock.release(LOCK_DOMAIN, token)
