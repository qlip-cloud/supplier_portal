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

Disparo principal: hook `after_insert` de Purchase Order. Al crearse una OC se
buscan las facturas en `SO` que la referencian (facturas huerfanas) y, si la
OC es valida, se dispara el proceso directo:

  1. `promote_pending_oc_with_valid_po` pasa SO -> E, registra el historial
     automatico y limpia/reasigna al grupo de la OC.
  2. `run_auto_assign` asigna segun el grupo de la OC (flujo normal).
  3. Se encola `run_auto_approve` DESPUES del commit (`enqueue_after_commit`)
     para que el worker vea la OC y los estados ya persistidos.

El hook corre dentro de la transaccion del insert de la PO; se protege con un
savepoint para no dejar cambios parciales si algo falla (la creacion de la OC
no se ve afectada). El patch de backfill usa `revalidate_pending_oc` una sola
vez en migrate para las facturas que ya estaban trabadas.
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
)

AUTO_APPROVE_JOB_METHOD = (
    "qp_supplier_front.resources.documenteme.so_revalidation."
    "run_auto_approve_for_docs"
)
SAVEPOINT = "documenteme_so_revalidation"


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


def run_auto_approve_for_docs(doc_names=None):
    """Job corto post-commit: encola la aprobacion automatica de las promovidas."""
    return run_auto_approve(enqueue=True, doc_names=doc_names)


def _enqueue_auto_approve_after_commit(doc_names):
    frappe.enqueue(
        AUTO_APPROVE_JOB_METHOD,
        doc_names=list(doc_names or []),
        queue="short",
        timeout=300,
        enqueue_after_commit=True,
    )


def promote_pending_oc_for_order(order_name):
    """Proceso directo al crear una OC: promueve las facturas huerfanas.

    Busca los `SO` que referencian la OC recien creada, revalida por el mismo
    criterio de siempre (batch) y, si quedaron promovidas, dispara asignacion
    normal y deja encolada la autoaprobacion tras el commit.

    Retorna {"promoted": [...], "assigned": [...]}.
    """
    names = _pending_oc_names_for_order(order_name)
    if not names:
        return {"promoted": [], "assigned": []}

    promoted = promote_pending_oc_with_valid_po(
        doc_names=names, limit=None)
    if not promoted:
        return {"promoted": [], "assigned": []}

    assigned = run_auto_assign(doc_names=promoted) or []
    _enqueue_auto_approve_after_commit(promoted)
    return {"promoted": promoted, "assigned": assigned}


def after_purchase_order_insert(doc, method=None):
    """doc_events ``after_insert`` de Purchase Order.

    Corre dentro de la transaccion del insert de la OC: usa un savepoint para
    aislar el proceso y no impedir ni revertir la creacion de la PO si falla.
    """
    if isinstance(doc, dict):
        order_name = doc.get("name")
    else:
        order_name = getattr(doc, "name", None)
    if not order_name:
        return None

    try:
        frappe.db.sql("SAVEPOINT {0}".format(SAVEPOINT))
        result = promote_pending_oc_for_order(order_name)
        frappe.db.sql("RELEASE SAVEPOINT {0}".format(SAVEPOINT))
        return result
    except Exception:
        try:
            frappe.db.sql("ROLLBACK TO SAVEPOINT {0}".format(SAVEPOINT))
            frappe.db.sql("RELEASE SAVEPOINT {0}".format(SAVEPOINT))
        except Exception:
            pass
        frappe.log_error(frappe.get_traceback(), "documenteme hook OC creada")
        return None


@automatic_timeline
def revalidate_pending_oc(doc_names=None, limit=None, auto_approve=True):
    """Backfill/manual: promueve SO -> E las facturas con OC valida.

    Misma revalidacion que el hook, aplicada en lote (la usa el patch de
    migrate para las facturas que ya estaban trabadas). Retorna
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
