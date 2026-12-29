# -*- coding: utf-8 -*-
"""
runtime.py (documenteme) -- composition root
============================================
Unico punto donde el proceso documenteme decide si ejecutar con adaptadores
reales (documenteme, Business Central, middleware) o simulados.

Los orquestadores (resources/) y los casos de uso (uses_cases/) NO saben si
se esta simulando: piden su bundle de adaptadores via resolve() y lo aplican.
La decision (lectura del flag qp_SP_MasterSetup.documenteme_simulation) vive
unicamente en este modulo.
"""

from qp_supplier_front.resources.documenteme import simulation


def is_simulation_enabled():
    """True si el modo simulador documenteme esta activo en el setup.

    Si el flag no puede leerse (columna/campo ausente, tabla inexistente o
    error de lectura) se asume que la simulacion NO esta activa (modo real) y
    se loguea, en lugar de tumbar el flujo de sincronizacion.
    """
    import frappe

    try:
        return bool(frappe.db.get_single_value(
            "qp_SP_MasterSetup", "documenteme_simulation"
        ))
    except Exception:
        try:
            frappe.log_error(
                message=frappe.get_traceback(),
                title="documenteme is_simulation_enabled",
            )
        except Exception:
            pass
        return False


def _real_bundle():
    """Adaptadores reales: documenteme, Business Central y middleware.

    En modo real NO se usa el facade de datos (data): los flujos llaman a
    frappe directamente (comportamiento original). El facade solo existe en
    simulacion (memoria).
    """
    from qp_authorization.use_case.basic.authorize import send_request_status
    from qp_supplier_front.infrastructure.adapters import (
        bc_reversal_adapter,
        documenteme_http_adapter,
        receipt_claim_adapter,
    )
    from qp_supplier_front.resources.documenteme import _approve_base
    from qp_supplier_front.resources.documenteme import auto_reject
    from qp_supplier_front.services import document_sync
    from qp_supplier_front.uses_cases.documents import sync_all_whitelist

    return {
        "sync_send_fn": send_request_status,
        "sync_tax_id_fn": sync_all_whitelist.get_company_tax_id,
        "approve_send_fn": _approve_base.send_purchase_invoice_request,
        "approve_send_gp_fn": _approve_base.send_purchase_invoice_request_gp,
        "super_approvers_fn": _approve_base.get_super_approvers,
        "mark_pending_super_fn": _approve_base.mark_pending_super,
        "get_invoice_regions_fn": _approve_base.get_invoice_regions,
        "event_http_fn": auto_reject.raw_http,
        "company_tax_id_fn": documenteme_http_adapter.get_company_tax_id,
        "event_endpoint_fn": documenteme_http_adapter.get_event_endpoint,
        "on_batch_approved_fn": None,
        "receipt_bank_for_invoice_fn": receipt_claim_adapter.get_bank_for_invoice,
        "claim_receipts_fn": receipt_claim_adapter.claim_receipts,
        "release_receipts_fn": receipt_claim_adapter.release_receipts,
        "has_claimed_receipts_fn": receipt_claim_adapter.has_claimed_receipts,
        "claimed_invoice_numbers_fn": receipt_claim_adapter.claimed_invoice_numbers,
        "reversal_notifier_fn": bc_reversal_adapter.notify_reversal,
        "sync_persist": {
            "create_log": document_sync.create_sync_log,
            "create_lines": document_sync.create_sync_lines,
            "get_uncompleted_lines": document_sync.get_uncompleted_lines,
            "get_log_company_tax_id": document_sync.get_log_company_tax_id,
            "create_document_detail": document_sync.create_document_detail,
            "log_sync_attempt": document_sync.log_sync_attempt,
            "mark_line_completed": document_sync.mark_line_completed,
            "detail_exists": document_sync.detail_exists,
            "mark_arrived_final": document_sync.mark_arrived_final,
        },
    }


def _apply_simulated_confirmation(result):
    """Actor BC simulado: tras aprobar (BCC) carga confirmation_id via
    process_confirmation para completar E -> V -> BCC -> PA -> A sobre el
    store en memoria de la sesion."""
    from qp_supplier_front.simulation import documents_memory
    from qp_supplier_front.simulation import session

    store = session.store()
    process = (
        lambda invoice_id, confirmation_id: documents_memory
        .memory_process_confirmation(store, invoice_id, confirmation_id)
    )
    result["simulation_confirmation"] = simulation.run_simulated_confirmation(
        (result or {}).get("approved") or [],
        process_confirmation_fn=process,
    )


def _simulated_reversal_notifier(doc, motive):
    """Reversion BC en simulacion: placeholder que solo retorna.

    Igual que en modo real, el aviso externo no existe todavia; el flujo de
    reversion continua localmente.
    """
    return None


def _simulated_bundle():
    """Adaptadores simulados: sin efectos externos (documenteme / BC)."""
    from qp_supplier_front.infrastructure.adapters import data_facade
    from qp_supplier_front.simulation import documents_memory
    from qp_supplier_front.simulation import references_memory
    from qp_supplier_front.simulation import session

    from qp_supplier_front.services import invoice_regions

    fixtures = simulation.load_fixtures()
    store = session.store()
    facade = data_facade.DataFacade(store=store)

    def _bind(fn):
        def wrapped(*args, **kwargs):
            return fn(store, *args, **kwargs)
        return wrapped

    return {
        "sync_send_fn": simulation.build_inbound_sync_double(
            headers=fixtures.get("headers") or [],
            details=fixtures.get("details") or {},
        ),
        "sync_tax_id_fn": lambda _company_id: simulation.get_company_tax_id(),
        "approve_send_fn": simulation.send_purchase_invoice_request,
        "approve_send_gp_fn": simulation.send_purchase_invoice_request_gp,
        "super_approvers_fn": _bind(
            documents_memory.memory_get_super_approvers),
        "mark_pending_super_fn": _bind(
            documents_memory.memory_mark_pending_super),
        "get_invoice_regions_fn": lambda doc: (
            invoice_regions.resolve_invoice_regions(doc, data=facade)
        ),
        "event_http_fn": simulation.http_event,
        "company_tax_id_fn": simulation.get_company_tax_id,
        "event_endpoint_fn": simulation.get_event_endpoint,
        "on_batch_approved_fn": _apply_simulated_confirmation,
        "data": facade,
        "receipt_bank_for_invoice_fn": _bind(
            references_memory.memory_get_receipt_bank_for_invoice),
        "claim_receipts_fn": _bind(references_memory.memory_claim_receipts),
        "release_receipts_fn": _bind(references_memory.memory_release_receipts),
        "has_claimed_receipts_fn": _bind(
            references_memory.memory_has_claimed_receipts),
        "claimed_invoice_numbers_fn": _bind(
            references_memory.memory_claimed_invoice_numbers),
        "reversal_notifier_fn": _simulated_reversal_notifier,
        "approve_callbacks": {
            "current_user_fn": lambda: "Administrator",
            "get_docs_fn": _bind(documents_memory.memory_get_docs),
            "get_lines_fn": _bind(documents_memory.memory_get_lines),
            "get_lines_gp_fn": _bind(references_memory.memory_get_lines_gp),
            "resolve_nc_tipo_fn": _bind(
                references_memory.memory_resolve_nc_tipo_doc),
            "resolve_gp_tipo_fn": _bind(
                references_memory.memory_resolve_gp_tipo_for_doc),
            "get_po_dates_fn": _bind(references_memory.memory_get_po_dates),
            "get_headquarter_fn": _bind(
                references_memory.memory_get_headquarter),
            "po_exists_fn": _bind(references_memory.memory_po_exists),
            "receipts_total_fn": _bind(
                references_memory.memory_receipts_total),
            "receipt_bank_fn": _bind(
                references_memory.memory_get_receipt_bank),
            "consume_receipts_fn": _bind(
                documents_memory.memory_consume_receipts),
            "persist_invoice_fn": _bind(
                documents_memory.memory_persist_invoice),
            "mark_registered_fn": _bind(
                documents_memory.memory_mark_registered),
            "mark_error_fn": _bind(documents_memory.memory_mark_error),
            "mark_duplicate_registered_fn": _bind(
                documents_memory.memory_mark_duplicate_registered),
            "get_supplier_by_tax_id_fn": _bind(
                references_memory.memory_get_supplier_by_tax_id),
            "resolve_rule_fn": _bind(references_memory.memory_resolve_rule),
            "is_service_supplier_fn": _bind(
                references_memory.memory_is_service_supplier_doc),
            "resolve_supplier_rule_fn": _bind(
                references_memory.memory_resolve_supplier_rule),
            "po_supplier_match_fn": _bind(
                references_memory.memory_po_supplier_match),
        },
        "sync_persist": {
            "create_log": _bind(documents_memory.memory_create_sync_log),
            "create_lines": _bind(documents_memory.memory_create_sync_lines),
            "get_uncompleted_lines": _bind(
                documents_memory.memory_get_uncompleted_lines),
            "get_log_company_tax_id": _bind(
                documents_memory.memory_get_log_company_tax_id),
            "create_document_detail": _bind(
                documents_memory.memory_create_document_detail),
            "log_sync_attempt": _bind(
                documents_memory.memory_log_sync_attempt),
            "mark_line_completed": _bind(
                documents_memory.memory_mark_line_completed),
            "detail_exists": _bind(documents_memory.memory_detail_exists),
            "mark_arrived_final": _bind(
                documents_memory.memory_mark_arrived_final),
        },
        "_simulation_store": store,
    }


def resolve():
    """Adaptadores para ejecutar el flujo documenteme (real o simulado).

    Los consumidores obtienen solo las claves que necesitan y nunca deciden
    sobre simulacion. Unico punto de decision del flag.
    """
    if is_simulation_enabled():
        return _simulated_bundle()
    return _real_bundle()