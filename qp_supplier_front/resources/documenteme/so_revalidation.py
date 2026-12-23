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

Disparo: hook `after_insert` de Purchase Order. Para responder rapido al
servidor externo que crea la OC, el hook NO consulta ni promueve nada: solo
encola un job corto que se ejecuta despues del commit (cuando la OC ya es
visible para el worker).

Job (`revalidate_oc_for_order`):
  1. Busca facturas en `SO` que referencian la OC recien creada (huerfanas).
  2. `promote_pending_oc_with_valid_po` valida en lote (existe + proveedor),
     pasa SO -> E, registra historial automatico y reasigna al grupo de la OC.
  3. `run_auto_assign` asigna segun el grupo de la OC (flujo normal).
  4. `run_auto_approve(enqueue=True)` encola la aprobacion automatica segun
     las reglas vigentes (solo si `auto_approve` esta configurado).

El patch de backfill usa `revalidate_pending_oc` una sola vez en migrate para
las facturas que ya estaban trabadas.
"""

import frappe

from qp_supplier_front.resources.documenteme.auto_approve import (
    run_auto_approve,
)
from qp_supplier_front.resources.documenteme.auto_assign import (
    promote_pending_oc_with_valid_po,
    run_auto_assign,
)
from qp_supplier_front.uses_cases.documenteme.timeline_origin import (
    automatic_timeline,
    system_job,
)

REVALIDATE_ORDER_JOB_METHOD = (
    "qp_supplier_front.resources.documenteme.so_revalidation."
    "revalidate_oc_for_order"
)


def _pending_oc_names_for_order(order_name):
    """Nombres de detalles en SO cuya OC declarada referencia `order_name`."""
    if not order_name:
        return []
    return frappe.get_all(
        "qp_SP_DocumentDetail",
        filters={
            "nvfac_esta": "SO",
            "nvfac_orde": ["like", "%{0}%".format(order_name)],
        },
        pluck="name",
    ) or []


def _enqueue_revalidation_for_order(order_name):
    frappe.enqueue(
        REVALIDATE_ORDER_JOB_METHOD,
        order_name=order_name,
        queue="short",
        timeout=300,
        enqueue_after_commit=True,
    )


def after_purchase_order_insert(doc, method=None):
    """doc_events ``after_insert`` de Purchase Order.

    Solo encola la revalidacion en segundo plano (despues del commit) para
    responder rapido al servidor externo. No consulta ni escribe la base.
    """
    if isinstance(doc, dict):
        order_name = doc.get("name")
    else:
        order_name = getattr(doc, "name", None)
    if not order_name:
        return None

    try:
        _enqueue_revalidation_for_order(order_name)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "documenteme hook OC creada")
    return None


@system_job
@automatic_timeline
def revalidate_oc_for_order(order_name):
    """Job en segundo plano: promueve huerfanas de la OC recien creada.

    Retorna {"promoted": [...], "assigned": [...], "auto_approve": ...}.
    """
    try:
        names = _pending_oc_names_for_order(order_name)
        if not names:
            return {"promoted": [], "assigned": [], "auto_approve": None}

        promoted = promote_pending_oc_with_valid_po(
            doc_names=names, limit=None)
        if not promoted:
            return {"promoted": [], "assigned": [], "auto_approve": None}

        assigned = run_auto_assign(doc_names=promoted) or []
        frappe.db.commit()
        approve_result = run_auto_approve(enqueue=True, doc_names=promoted)
        frappe.db.commit()
        return {
            "promoted": promoted,
            "assigned": assigned,
            "auto_approve": approve_result,
        }
    except Exception:
        frappe.db.rollback()
        frappe.log_error(frappe.get_traceback(), "documenteme revalidacion OC")
        return {"error": True}


@automatic_timeline
def revalidate_pending_oc(doc_names=None, limit=None, auto_approve=True):
    """Backfill: promueve SO -> E las facturas con OC valida.

    Misma revalidacion que el job del hook, aplicada en lote (la usa el patch
    de migrate para las facturas que ya estaban trabadas). Retorna
    {"promoted": [...], "assigned": [...], "auto_approve": ...}.
    """
    promoted = promote_pending_oc_with_valid_po(
        doc_names=doc_names, limit=limit)
    if not promoted:
        return {"promoted": [], "assigned": [], "auto_approve": None}

    assigned = run_auto_assign(doc_names=promoted) or []
    approve_result = None
    if auto_approve:
        # Confirmar la promocion/asignacion antes de encolar la aprobacion.
        frappe.db.commit()
        approve_result = run_auto_approve(enqueue=True, doc_names=promoted)
    return {
        "promoted": promoted,
        "assigned": assigned,
        "auto_approve": approve_result,
    }
