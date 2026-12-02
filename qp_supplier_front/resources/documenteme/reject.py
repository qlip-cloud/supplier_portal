import frappe
from qp_supplier_front.resources.response import handler as response
from qp_supplier_front.resources.documenteme._reject_base import (
    _has_permission,
    build_reject_selection,
    run_reject,
)


@frappe.whitelist()
def validate(doc_names):
    """Pre-valida un rechazo por lote: rechazables vs omitidas por estado."""
    try:
        if not _has_permission(frappe.get_roles()):
            response(403, "No tiene permisos para rechazar facturas")
            return

        docs, skipped, forbidden = build_reject_selection(doc_names)
        if forbidden:
            response(
                403,
                "No tiene permisos para rechazar algunas facturas",
                {"forbidden": forbidden},
            )
            return

        rejectable = [
            {
                "name": doc.name,
                "nvfac_nume": doc.get("nvfac_nume"),
                "nvfac_esta": doc.get("nvfac_esta"),
            }
            for doc in docs
        ]
        response(200, "ok", {
            "rejectable": rejectable,
            "skipped": skipped,
        })

    except Exception as error:
        frappe.db.rollback()
        response(500, "Error al validar rechazo: {}".format(str(error)))


@frappe.whitelist()
def reject(doc_names, motive, is_invoice_error):
    try:
        # run_reject es asincrono (marca PR y encola el job de fondo); el
        # parametro send_request_fn es ignorado por el flujo actual, por lo
        # que no se construye ningun double aqui (la logica de simulacion de
        # eventos vive en auto_reject.reject_batch_job).
        run_reject(doc_names, motive, is_invoice_error, None)

    except Exception as error:
        frappe.db.rollback()
        response(500, "Error al rechazar: {}".format(str(error)))