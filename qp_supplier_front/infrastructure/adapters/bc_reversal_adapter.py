# -*- coding: utf-8 -*-
"""
bc_reversal_adapter.py (documenteme)
====================================
Paso de notificacion de reversion de documentos de compra a Business Central.

Se ejecuta dentro del flujo de reversion de creacion
(`resources/documenteme/revert_creation.py`, modo `requires_bc`) antes de
desvincular los artefactos locales, para que el numero BC (Document_No) siga
disponible.

Contrato BC (OData V4):

    DELETE {environment}/Company('{company}')/FacturaCompra(
        Document_Type='{document_type}',No='{no}')

El endpoint se configura en `qp_md_Endpoint` con code `revert_purchase_invoice`:
- `type_url`: `with_company`
- `request`: `DELETE`
- `url`: template `FacturaCompra(Document_Type='{document_type}',No='{no}')`

Se envia `If-Match: *` (requerido por OData para DELETE). Respuestas:
- 2xx: documento eliminado -> outcome `deleted` (unico exito automatico).
- 404: el documento no existe segun BC -> outcome `not_found` (no se asume
  exito: el flujo decide si bloquea o si un Administrator fuerza).
- otro: outcome `error`.

El adaptador devuelve un dict con `outcome`, `status_code`, `detail`, `no` y
`notified`; nunca lanza. La reversion local decide luego (fail-closed salvo
forzar como Administrator).
"""

import json
import traceback

from qp_supplier_front.uses_cases.documenteme.conversion import is_credit_note
from qp_supplier_front.uses_cases.documenteme.revert_creation import (
    BC_OUTCOME_DELETED,
    BC_OUTCOME_ERROR,
    BC_OUTCOME_NOT_FOUND,
    BC_OUTCOME_SKIPPED,
)

REVERSAL_ENDPOINT_CODE = "revert_purchase_invoice"
PURCHASE_INVOICE = "qp_SP_PurchaseInvoice"
PURCHASE_INVOICE_BC = "qp_SP_PurchaseInvoiceBC"
DELETE_TIMEOUT_SECONDS = 30
NOT_FOUND_STATUS = 404
DOCUMENT_TYPE_PLACEHOLDER = "{document_type}"
NO_PLACEHOLDER = "{no}"


def _reversal_result(outcome, status_code=None, detail="", no=""):
    return {
        "outcome": outcome,
        "status_code": status_code,
        "detail": detail or "",
        "no": str(no or ""),
        "notified": outcome == BC_OUTCOME_DELETED,
    }


def _response_detail(response_data, raw_response):
    """Mensaje breve de BC para el resultado (error o not found)."""
    if isinstance(response_data, dict):
        error = response_data.get("error")
        if isinstance(error, dict):
            message = error.get("message")
            if message:
                return str(message)
            code = error.get("code")
            if code:
                return str(code)
    return str(raw_response or "").strip()[:500]


def resolve_document_type(nvtip_docu):
    """Document_Type de BC segun el tipo documenteme (Invoice / Credit Memo)."""
    return "Credit Memo" if is_credit_note(nvtip_docu) else "Invoice"


def render_reversal_url(url_template, document_type, no):
    """Renderiza la URL configurada para la clave compuesta de FacturaCompra."""
    template = str(url_template or "").strip()
    if not template:
        raise ValueError(
            "Endpoint {} sin url configurada".format(REVERSAL_ENDPOINT_CODE)
        )
    return (
        template
        .replace(DOCUMENT_TYPE_PLACEHOLDER, str(document_type))
        .replace(NO_PLACEHOLDER, str(no))
    )


def classify_delete_response(status_code):
    """Resultado del DELETE: ``deleted`` | ``not_found`` | ``error``."""
    try:
        status = int(status_code)
    except (TypeError, ValueError):
        return BC_OUTCOME_ERROR
    if status == NOT_FOUND_STATUS:
        return BC_OUTCOME_NOT_FOUND
    if 200 <= status < 300:
        return BC_OUTCOME_DELETED
    return BC_OUTCOME_ERROR


def is_successful_delete(status_code):
    return classify_delete_response(status_code) == BC_OUTCOME_DELETED


def resolve_bc_reference(frappe, doc_name):
    """(numero BC, sync_flow) del artefacto de creacion de la factura.

    El numero BC (Document_No) es `qp_SP_PurchaseInvoice.invoice_id`. Si la
    PI ya no existe pero quedo la referencia PIBC, su name conserva el numero.
    Sin PI se asume flujo BC (la PIBC es un artefacto de BC).
    """
    invoice_id = frappe.db.get_value(
        PURCHASE_INVOICE, doc_name, "invoice_id"
    )
    sync_flow = frappe.db.get_value(
        PURCHASE_INVOICE, doc_name, "qp_sync_flow"
    )
    if not invoice_id:
        invoice_id = frappe.db.get_value(
            PURCHASE_INVOICE_BC,
            {"purchase_invoice": doc_name},
            "name",
        )
    return (invoice_id or "", str(sync_flow or "BC").upper())


def _response_body(response):
    """Cuerpo de la respuesta como dict/texto, o None si viene vacio."""
    try:
        body = response.json()
    except Exception:
        body = None
    if isinstance(body, dict):
        return body
    text = getattr(response, "text", "") or ""
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except Exception:
        return text
    return parsed if isinstance(parsed, dict) else text


def _default_token_getter(environment_name):
    from qp_authorization.use_case.oauth2.authorize import get_token
    return get_token(environment_name)


def _default_http_delete(url, headers):
    import requests as http_requests
    return http_requests.delete(
        url, headers=headers, timeout=DELETE_TIMEOUT_SECONDS
    )


def _default_log(frappe, payload, response_data, raw_response):
    try:
        from qp_supplier_front.services.utils import add_log
        add_log(
            title="Reversion documenteme -> BC ({})".format(
                REVERSAL_ENDPOINT_CODE
            ),
            payload=payload,
            response=response_data,
            raw_response=raw_response,
        )
    except Exception:
        _safe_error_log(
            frappe,
            "No se pudo registrar el log de la reversion BC",
        )


def _safe_error_log(frappe, message):
    if frappe is None:
        return
    try:
        frappe.log_error(
            message=message,
            title="Reversion documenteme -> BC",
        )
    except Exception:
        pass


def notify_reversal(doc, motive, frappe_module=None, http_delete_fn=None,
                    token_getter=None, log_fn=None):
    """Notifica a BC la reversion del documento creado por el portal.

    Devuelve un dict con `outcome` (deleted | not_found | error | skipped),
    `status_code`, `detail`, `no` y `notified`. Solo `deleted` (2xx) confirma
    la eliminacion; `not_found` (404) no se asume exito. Nunca lanza.
    """
    frappe = frappe_module
    bc_number = ""
    try:
        if frappe is None:
            import frappe as frappe_imported
            frappe = frappe_imported

        if not hasattr(doc, "get"):
            return _reversal_result(
                BC_OUTCOME_SKIPPED, detail="Documento invalido"
            )
        doc_name = doc.get("name")
        if not doc_name:
            return _reversal_result(
                BC_OUTCOME_SKIPPED, detail="Sin nombre de documento"
            )

        bc_number, sync_flow = resolve_bc_reference(frappe, doc_name)
        if sync_flow != "BC":
            return _reversal_result(
                BC_OUTCOME_SKIPPED, detail="Flujo no BC", no=bc_number
            )
        if not bc_number:
            return _reversal_result(
                BC_OUTCOME_SKIPPED, detail="Sin numero BC"
            )

        document_type = resolve_document_type(doc.get("nvtip_docu"))

        endpoint = frappe.get_doc("qp_md_Endpoint", REVERSAL_ENDPOINT_CODE)
        if (getattr(endpoint, "type_url", "") or "") != "with_company":
            raise ValueError(
                "Endpoint {} debe usar type_url=with_company".format(
                    REVERSAL_ENDPOINT_CODE
                )
            )
        if (getattr(endpoint, "request", "") or "").upper() != "DELETE":
            raise ValueError(
                "Endpoint {} debe usar request=DELETE".format(
                    REVERSAL_ENDPOINT_CODE
                )
            )

        setup = frappe.get_doc("qp_md_Setup", endpoint.setup)
        environment = frappe.get_doc("qp_md_Enviroment", setup.enviroment)

        rendered_url = render_reversal_url(
            endpoint.url, document_type, bc_number
        )
        url = environment.get_url_with_company(rendered_url)

        get_token = token_getter or _default_token_getter
        token = get_token(environment.name)
        headers = {
            "Authorization": "Bearer {}".format(token),
            "If-Match": "*",
            "Accept": "application/json",
        }

        send_delete = http_delete_fn or _default_http_delete
        response = send_delete(url, headers)
        status_code = getattr(response, "status_code", None)
        raw_response = getattr(response, "text", "") or ""
        response_data = _response_body(response)
        outcome = classify_delete_response(status_code)
        detail = (
            _response_detail(response_data, raw_response)
            if outcome != BC_OUTCOME_DELETED
            else ""
        )

        logger = log_fn or (
            lambda payload, data, raw: _default_log(
                frappe, payload, data, raw
            )
        )
        try:
            logger(
                {
                    "document": doc_name,
                    "document_type": document_type,
                    "no": bc_number,
                },
                {"status_code": status_code, "body": response_data},
                raw_response,
            )
        except Exception:
            pass

        if outcome == BC_OUTCOME_ERROR:
            _safe_error_log(
                frappe,
                "BC respondio {} al revertir el documento {} (No {}). "
                "Respuesta: {}".format(
                    status_code, doc_name, bc_number, raw_response
                ),
            )

        return _reversal_result(
            outcome,
            status_code=status_code,
            detail=detail,
            no=bc_number,
        )

    except Exception as error:
        _safe_error_log(frappe, traceback.format_exc())
        return _reversal_result(
            BC_OUTCOME_ERROR,
            detail=str(error),
            no=bc_number,
        )
