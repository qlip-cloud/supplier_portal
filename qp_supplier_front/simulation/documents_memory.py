# -*- coding: utf-8 -*-
"""
documents_memory.py (documenteme simulation)
============================================
Implementacion in-memory del contrato domain/ports/documents_port.py sobre
simulation/store.MemoryStore. Misma semantica que services/document_sync.py
pero sin tocar la base de datos real.
"""

import base64
import json

from qp_supplier_front.uses_cases.documenteme.purchase_orders import (
    merge_purchase_orders,
    parse_purchase_orders,
)
from qp_supplier_front.uses_cases.documenteme.notification_state import (
    ADVANCED_STATES,
    final_state,
    is_final_conflict,
    is_locked,
    normalize,
    resolve_state,
    resolve_ueve,
)
from qp_supplier_front.uses_cases.documents.sync_logs import (
    attempt_fingerprint,
    find_repeated_attempt,
    next_attempt_count,
    summarize_documents_response,
    summarize_response,
    truncate_error_message,
)

LINE_FIELDS = [
    "nvfac_cont", "nvtip_docu", "nvfac_nume", "nvfac_cufe", "nvpro_nomb",
    "nvpro_ndoc", "nvfac_fech", "nvmon_codi", "nvfac_totp", "nvfac_esta",
    "nvfac_rfec", "nvfac_orde", "nvfac_rece", "nvfac_refe", "nvsuc_codi",
    "nvfac_venc", "nvfac_viva", "nvpro_ufac", "nvfac_vinc", "nvfac_vicb",
    "nvfac_ueve", "nvfac_stot", "nvfac_vicl", "nvfac_vinp", "nvfac_vibu",
    "nvfac_vicu", "nvfac_vadv",
]

DETAIL_FIELDS = [
    "nvfac_cont", "nvtip_docu", "nvfac_nume", "nvfac_cufe", "nvpro_nomb",
    "nvpro_ndoc", "nvfac_fech", "nvmon_codi", "nvfac_totp", "nvfac_esta",
    "nvfac_rfec", "nvfac_orde", "nvfac_rece", "nvfac_refe", "nvsuc_codi",
    "nvfac_venc", "nvfac_viva", "nvpro_ufac", "nvfac_ueve", "nvfac_stot",
    "nvfac_vinc", "nvfac_vicb", "nvfac_vicl", "nvfac_vinp", "nvfac_vibu",
    "nvfac_vicu", "nvfac_vadv", "nvfac_conv", "nvfac_fpag", "nvpro_cciu",
    "nvpro_ciud", "nvpro_cpai", "nvpro_pais", "nvpro_dire", "nvfac_tota",
    "nvfac_votr", "qp_ref_invoice", "qp_ref_date_start", "qp_ref_date_end",
    "qp_manual_purchase_order", "qp_manual_po_assigned_by",
    "qp_manual_po_assigned_at",
]

DETALLE_FIELDS = [
    "nvdet_cont", "nvpro_codi", "nvdet_desc", "nvdet_tcan", "nvdet_valo",
    "nvdet_stot", "nvdet_orde", "nvdet_rece", "nvdet_vdes", "nvuni_desc",
    "nvdet_nota",
]

TAX_FIELDS = ["nvimp_cdia", "nvimp_desc", "nvimp_base", "nvimp_valo", "nvimp_porc"]


def _src(field):
    """Clave fuente documenteme (Nvfac_esta etc.) desde el campo snake_case."""
    return field[:1].upper() + field[1:]


def _datetime(value):
    if value and isinstance(value, str) and len(value) >= 19:
        converted = value[:19].replace("T", " ")
        if converted.startswith("0001"):
            return None
        return converted
    return value


def _sync_line_name(nvpro_ndoc, nvfac_nume):
    if not nvpro_ndoc:
        return nvfac_nume
    return "{}:{}".format(nvpro_ndoc, nvfac_nume)


def _set_line_fields(log_name, doc_data):
    row = {"document_sync_log": log_name}
    for field in LINE_FIELDS:
        row[field] = doc_data.get(_src(field))
    row["nvfac_fech"] = _datetime(row.get("nvfac_fech"))
    row["nvfac_rfec"] = _datetime(row.get("nvfac_rfec"))
    row["nvfac_venc"] = _datetime(row.get("nvfac_venc"))
    row["nvpro_ufac"] = _datetime(row.get("nvpro_ufac"))
    row["is_completed"] = 0
    return row


class _DocRef(object):

    def __init__(self, name):
        self.name = name


def memory_create_sync_log(store, supplier_id, tax_id, endpoint_code,
                           payload, response, status):
    row = {
        "supplier": supplier_id,
        "tax_id": tax_id,
        "endpoint_code": endpoint_code,
        "payload": payload,
        "response": summarize_documents_response(response),
        "status": "Success" if status == 200 else "Error",
    }
    if status != 200:
        if isinstance(response, dict):
            row["error_message"] = truncate_error_message(
                response.get("Description") or summarize_response(response)
            )
        else:
            row["error_message"] = truncate_error_message(
                summarize_response(response)
            )
    return store.insert("qp_SP_DocumentSyncLog", row)


def memory_create_sync_lines(store, log_name, ldocuments):
    for doc_data in (ldocuments or []):
        name = _sync_line_name(
            doc_data.get("Nvpro_ndoc"), doc_data.get("Nvfac_nume")
        )
        fields = _set_line_fields(log_name, doc_data)
        if store.exists("qp_SP_DocumentSyncLine", name):
            previous = store.get("qp_SP_DocumentSyncLine", name) or {}
            # Igual que el flujo real: una linea ya completada no reinicia su
            # detalle; la re-sincronizacion solo reconcilia estado/ueve.
            fields["is_completed"] = previous.get("is_completed") or 0
            store.update("qp_SP_DocumentSyncLine", name, fields)
            if fields["is_completed"]:
                _memory_reconcile_detail(store, doc_data)
        else:
            store.insert("qp_SP_DocumentSyncLine", fields, name=name)


def _memory_reconcile_detail(store, doc_data):
    """Espejo de services/document_sync.reconcile_detail_from_line."""
    name = _sync_line_name(
        doc_data.get("Nvpro_ndoc"), doc_data.get("Nvfac_nume")
    )
    if not store.exists("qp_SP_DocumentDetail", name):
        return None

    current = store.get("qp_SP_DocumentDetail", name) or {}
    old_state = current.get("nvfac_esta")
    old_ueve = current.get("nvfac_ueve")
    if is_locked(old_state):
        return None
    origin_state = doc_data.get("Nvfac_esta")
    origin_ueve = doc_data.get("Nvfac_ueve")
    if is_final_conflict(old_state, old_ueve, origin_state, origin_ueve):
        _memory_record_final_conflict(
            store, name, old_state, old_ueve, origin_state, origin_ueve
        )
        return None
    new_state = resolve_state(old_state, origin_state, origin_ueve)
    new_ueve = resolve_ueve(old_ueve, origin_ueve, current_state=old_state)
    state_changed = (new_state or "") != (old_state or "")
    ueve_changed = normalize(new_ueve) != normalize(old_ueve)
    if not state_changed and not ueve_changed:
        return None

    store.update("qp_SP_DocumentDetail", name, {
        "nvfac_esta": new_state,
        "nvfac_ueve": new_ueve,
    })
    if normalize(new_ueve) or state_changed:
        _memory_timeline(store).add_documenteme_entry(
            name,
            code=new_ueve,
            previous_state=old_state,
            current_state=new_state,
        )
    if new_state in ("A", "R"):
        memory_clear_assignment(store, {
            "name": name,
            "document_sync_line": current.get("document_sync_line") or name,
        })
    return name


def _memory_record_final_conflict(store, name, local_state, local_ueve,
                                  origin_state, origin_ueve):
    """Espejo de services/document_sync._record_final_conflict."""
    local = final_state(local_state, local_ueve)
    origin = final_state(origin_state, origin_ueve)
    message = (
        "Documenteme reporta un estado final distinto ({0}) al estado final "
        "local ({1}). No se sobrescribe; revisar manualmente."
    ).format(origin or "-", local or "-")
    existing = store.query(
        "qp_SP_Alert",
        filters={
            "parent": name,
            "status": "Abierta",
            "alert_message": message,
        },
        limit=1,
    )
    if existing:
        return None
    now = _now_str()
    store.insert("qp_SP_Alert", {
        "parent": name,
        "alert_message": message,
        "alert_type": "ErrorUrgente",
        "status": "Abierta",
        "alert_date": now,
        "creation": now,
    })
    return None


def memory_get_uncompleted_lines(store):
    return store.query(
        "qp_SP_DocumentSyncLine",
        filters={"is_completed": 0},
        fields=["name", "document_sync_log", "nvpro_ndoc", "nvfac_esta",
                "nvfac_nume"],
    )


def memory_get_log_company_tax_id(store, log_name):
    return store.get_value("qp_SP_DocumentSyncLog", log_name, "tax_id")


def memory_log_sync_attempt(store, line_name, status, error_message, response):
    error_message = truncate_error_message(error_message)
    summary = summarize_response(response)
    fingerprint = attempt_fingerprint(status, error_message, summary)
    existing = store.query(
        "qp_SP_DetailSyncAttempt", filters={"parent": line_name}
    )
    repeated = find_repeated_attempt(existing, fingerprint)
    now = _now_str()
    if repeated:
        store.update("qp_SP_DetailSyncAttempt", repeated["name"], {
            "attempt_date": now,
            "attempt_count": next_attempt_count(repeated),
        })
        return repeated["name"]
    row = {
        "parent": line_name,
        "attempt_date": now,
        "first_attempt_date": now,
        "attempt_count": 1,
        "status": status,
        "error_message": error_message,
        "response": summary,
        "fingerprint": fingerprint,
    }
    return store.insert("qp_SP_DetailSyncAttempt", row)


def memory_mark_line_completed(store, line_name):
    store.set_value("qp_SP_DocumentSyncLine", line_name, "is_completed", 1)


def memory_detail_exists(store, nvfac_nume, nvpro_ndoc=None):
    if not nvfac_nume:
        return False
    filters = {"nvfac_nume": nvfac_nume}
    if nvpro_ndoc:
        filters["nvpro_ndoc"] = nvpro_ndoc
    return bool(store.query("qp_SP_DocumentDetail", filters=filters, limit=1))


def memory_mark_arrived_final(store, line_name):
    store.set_value("qp_SP_DocumentSyncLine", line_name, "arrived_final", 1)
    store.set_value("qp_SP_DocumentSyncLine", line_name, "is_completed", 1)


def _set_detail_fields(sync_line_name, document_data):
    row = {"document_sync_line": sync_line_name}
    for field in DETAIL_FIELDS:
        row[field] = document_data.get(_src(field))
    for attr in ("nvfac_fech", "nvfac_rfec", "nvfac_venc", "nvpro_ufac"):
        row[attr] = _datetime(row.get(attr))
    return row


def _apply_manual_po(store, doc, name):
    """Preserva la OC manual y el estado SO frente a un re-sync."""
    previous = store.get("qp_SP_DocumentDetail", name) or {}
    if not previous:
        return doc

    origin_po = str(doc.get("nvfac_orde") or "").strip()
    manual_po = str(previous.get("qp_manual_purchase_order") or "").strip()
    user_managed = bool(
        str(previous.get("qp_manual_po_assigned_at") or "").strip())
    if user_managed:
        # El usuario ajusto las OC (pudo quitar la del origen): conservar su
        # seleccion y su estado frente al re-sync.
        doc["nvfac_orde"] = previous.get("nvfac_orde") or ""
    else:
        doc["nvfac_orde"] = ", ".join(
            merge_purchase_orders(origin_po, manual_po))
        if previous.get("nvfac_esta") == "SO":
            doc["nvfac_esta"] = "E" if origin_po else "SO"
    for field in ("qp_manual_purchase_order", "qp_manual_po_assigned_by",
                  "qp_manual_po_assigned_at"):
        if previous.get(field):
            doc[field] = previous.get(field)
    return doc


def _memory_apply_nc_sync_fields(store, doc, attached_list):
    """Espejo de services/document_sync._apply_nc_sync_fields (en memoria).

    NC tipo 5 (proveedor NO servicio) sin qp_ref_invoice -> estado "SR" (Sin
    referencia); el rango de fechas (StartDate/EndDate) se extrae del XML
    adjunto si no viene en el doc. En re-sync se preserva la referencia
    asignada por el usuario (leida del registro previo), igual que en el flujo
    real (el sync no toca qp_ref_invoice).
    """
    from qp_supplier_front.simulation import references_memory

    if (doc.get("nvtip_docu") or "") != "C":
        return doc

    previous = store.get("qp_SP_DocumentDetail", doc.get("name")) or {}
    document_reference = (
        doc.get("qp_ref_invoice") or previous.get("qp_ref_invoice") or ""
    )

    start = doc.get("qp_ref_date_start") or previous.get("qp_ref_date_start")
    end = doc.get("qp_ref_date_end") or previous.get("qp_ref_date_end")
    if not start and not end:
        from qp_supplier_front.services.xml_period import (
            extract_period_dates,
        )
        for item in (attached_list or []):
            if (item.get("Nvdoc_tipo") or "").upper() != "XML":
                continue
            content = item.get("Nvdoc_file")
            if not content:
                continue
            xml_content = None
            try:
                xml_content = base64.b64decode(content).decode(
                    "utf-8", "replace"
                )
            except (TypeError, ValueError):
                xml_content = content
            if not xml_content:
                continue
            _start, _end = extract_period_dates(xml_content)
            if _start or _end:
                start = _start
                end = _end
            break
    if start or end:
        doc["qp_ref_date_start"] = start
        doc["qp_ref_date_end"] = end

    current = doc.get("nvfac_esta") or "T"
    if is_locked(current):
        return doc
    if current in ADVANCED_STATES:
        return doc
    if document_reference:
        doc["qp_ref_invoice"] = document_reference
        return doc
    if references_memory.memory_is_service_supplier(
            store, doc.get("nvpro_ndoc")):
        return doc
    doc["nvfac_esta"] = "SR"
    return doc


def _build_detail_lines(store, parent, detalle):
    for item in (detalle or []):
        line = {"parent": parent, "parenttype": "qp_SP_DocumentDetail"}
        for field in DETALLE_FIELDS:
            line[field] = item.get(_src(field))
        store.insert("qp_SP_DetailLine", line)
        for impuesto in (item.get("lImpuestos") or []):
            tax = {"parent": parent, "parenttype": "qp_SP_DocumentDetail"}
            for field in TAX_FIELDS:
                tax[field] = impuesto.get(_src(field))
            store.insert("qp_SP_DetailLineTax", tax)


def _build_attached_files(store, parent, attached_list):
    for item in (attached_list or []):
        row = {"parent": parent, "parenttype": "qp_SP_DocumentDetail"}
        row["file_name"] = item.get("Nvdoc_nomb")
        row["file_type"] = item.get("Nvdoc_tipo")
        row["file_url"] = item.get("Nvdoc_nomb") or ""
        file_content_b64 = item.get("Nvdoc_file")
        if file_content_b64:
            try:
                row["file_content"] = base64.b64decode(
                    file_content_b64
                ).decode("utf-8", "replace")
            except (TypeError, ValueError):
                pass
        store.insert("qp_SP_DocumentAttach", row)


def _build_allowance_charges(store, parent, attached_list):
    from qp_supplier_front.services.xml_allowance_charge import (
        extract_document_allowance_charges,
    )

    for item in (attached_list or []):
        if item.get("Nvdoc_tipo") != "XML":
            continue
        file_content_b64 = item.get("Nvdoc_file")
        if not file_content_b64:
            continue
        try:
            xml_content = base64.b64decode(file_content_b64)
        except (TypeError, ValueError):
            continue
        for charge in extract_document_allowance_charges(xml_content):
            store.insert("qp_SP_AllowanceCharge", {
                "parent": parent,
                "parenttype": "qp_SP_DocumentDetail",
                "charge_indicator": charge.get("charge_indicator", 0),
                "reason_code": charge.get("reason_code"),
                "reason": charge.get("reason"),
                "multiplier_factor": charge.get("multiplier_factor"),
                "amount": charge.get("amount"),
                "currency": charge.get("currency"),
                "base_amount": charge.get("base_amount"),
            })


def memory_create_document_detail(store, sync_line_name, document_data,
                                  attached_list):
    nvfac_nume = document_data.get("Nvfac_nume")
    nvpro_ndoc = document_data.get("Nvpro_ndoc")
    name = _sync_line_name(nvpro_ndoc, nvfac_nume)

    previous = store.get("qp_SP_DocumentDetail", name) or {}
    if is_locked(previous.get("nvfac_esta")):
        return previous
    doc = _set_detail_fields(sync_line_name, document_data)
    doc["name"] = name
    # El detalle real conserva estos campos (no vienen en el payload); en
    # memoria se reinyectan desde el registro previo para no perderlos.
    for field in ("qp_ref_invoice", "qp_ref_date_start", "qp_ref_date_end"):
        if not doc.get(field) and previous.get(field):
            doc[field] = previous.get(field)
    conflict = is_final_conflict(
        previous.get("nvfac_esta"), previous.get("nvfac_ueve"),
        document_data.get("Nvfac_esta"), document_data.get("Nvfac_ueve"),
    )
    doc["nvfac_esta"] = previous.get("nvfac_esta") if conflict else resolve_state(
        previous.get("nvfac_esta"),
        document_data.get("Nvfac_esta"),
        document_data.get("Nvfac_ueve"),
    )
    doc["nvfac_ueve"] = previous.get("nvfac_ueve") if conflict else resolve_ueve(
        previous.get("nvfac_ueve"), doc.get("nvfac_ueve")
    )
    _apply_manual_po(store, doc, name)
    _memory_apply_nc_sync_fields(store, doc, attached_list)
    if store.exists("qp_SP_DocumentDetail", name):
        old_state = previous.get("nvfac_esta")
        old_ueve = previous.get("nvfac_ueve")
        new_state = doc.get("nvfac_esta")
        new_ueve = doc.get("nvfac_ueve")
        for child_doctype in ("qp_SP_DetailLine", "qp_SP_DetailLineTax",
                              "qp_SP_DocumentAttach", "qp_SP_AllowanceCharge"):
            for child in store.query(child_doctype, filters={"parent": name}):
                store.delete(child_doctype, child["name"])
        store.update("qp_SP_DocumentDetail", name, doc)
        if conflict:
            _memory_record_final_conflict(
                store, name, old_state, old_ueve,
                document_data.get("Nvfac_esta"),
                document_data.get("Nvfac_ueve"),
            )
        state_changed = (old_state or "") != (new_state or "")
        if state_changed:
            _memory_timeline(store).set_state(
                name, new_state, old_state=old_state
            )
        if normalize(new_ueve) != normalize(old_ueve) and normalize(new_ueve):
            _memory_timeline(store).add_documenteme_entry(
                name,
                code=new_ueve,
                previous_state=old_state,
                current_state=new_state,
            )
    else:
        store.insert("qp_SP_DocumentDetail", doc, name=name)
        _memory_timeline(store).record_creation(name)
        if normalize(doc.get("nvfac_ueve")):
            _memory_timeline(store).add_documenteme_entry(
                name,
                code=doc.get("nvfac_ueve"),
                previous_state=None,
                current_state=doc.get("nvfac_esta"),
            )

    _build_detail_lines(store, name, document_data.get("Detalle"))
    _build_attached_files(store, name, attached_list)
    _build_allowance_charges(store, name, attached_list)
    return _DocRef(name)


def memory_query_documents(store, filters, fields=None, order_by=None,
                           start=0, page_length=None, pluck=None, limit=None):
    return store.query(
        "qp_SP_DocumentDetail",
        filters=filters or {},
        fields=fields,
        order_by=order_by,
        start=start,
        page_length=page_length,
        pluck=pluck,
        limit=limit,
    )


def memory_get_document(store, name):
    return store.get("qp_SP_DocumentDetail", name)


def memory_get_document_by_number(store, nvfac_nume, nvpro_ndoc=None):
    filters = {"nvfac_nume": nvfac_nume}
    if nvpro_ndoc:
        filters["nvpro_ndoc"] = nvpro_ndoc
    rows = store.query("qp_SP_DocumentDetail", filters=filters, limit=1)
    return rows[0]["name"] if rows else None


def memory_set_document_value(store, name, field, value):
    store.set_value("qp_SP_DocumentDetail", name, field, value)


def memory_update_document(store, name, fields):
    store.update("qp_SP_DocumentDetail", name, fields)


def memory_get_child_rows(store, child_doctype, parent):
    return store.query(child_doctype, filters={"parent": parent})


def memory_get_assigned_line_names(store, user):
    names = set()
    for row in store.query("qp_SP_SyncLineAssignedUser",
                           filters={"user": user}):
        if row.get("parent"):
            names.add(row.get("parent"))
    for row in store.query("qp_SP_DocumentSyncLine",
                           filters={"assigned_to": user}):
        names.add(row.get("name"))
    return list(names)


def memory_count_documents(store, filters=None):
    return store.count("qp_SP_DocumentDetail", filters)


APPOINT_DOC_FIELDS = [
    "name", "nvfac_nume", "nvpro_ndoc", "nvfac_fech", "nvfac_cufe",
    "nvtip_docu", "nvfac_fpag", "nvfac_orde", "nvfac_rece", "nvfac_totp",
    "nvfac_esta", "nvfac_ueve", "nvfac_conv", "nvmon_codi", "nvfac_stot",
    "nvfac_viva", "nvpro_nomb", "document_sync_line", "qp_ref_invoice",
    "qp_ref_date_start", "qp_ref_date_end",
]


def memory_get_docs(store, doc_names):
    return store.query(
        "qp_SP_DocumentDetail",
        filters={"name": ["in", list(doc_names or [])]},
        fields=APPOINT_DOC_FIELDS,
    )


def memory_get_lines(store, doc):
    """Lineas del payload BC (espejo de resources/documenteme/_approve_base).

    Sin homologacion: un tipo de delivery usa UNA linea con el producto
    configurado en el proveedor o en qp_SP_MasterSetup; con recepciones se
    usan los items de los recibos; con OC sin recepciones se usan los items de
    la OC; sin OC ni recibos la factura queda en error.
    """
    from qp_supplier_front.simulation import references_memory
    from qp_supplier_front.simulation.delivery_source import (
        MemoryDeliverySource,
    )
    from qp_supplier_front.uses_cases.documenteme.home_delivery import (
        build_home_delivery_line,
        resolve_delivery,
    )

    source = MemoryDeliverySource(store)
    supplier = references_memory.memory_get_supplier_by_tax_id(
        store, (doc or {}).get("nvpro_ndoc")
    )
    delivery = resolve_delivery(
        doc,
        source.delivery_types(),
        source.supplier_items(supplier),
        source.master_items(),
    )
    if delivery is not None:
        item_code = delivery.get("item_code")
        if not item_code:
            delivery_type = delivery.get("delivery_type") or {}
            return [], (
                "No hay producto configurado para el tipo de delivery '{}' "
                "({}). Configure el producto en el proveedor o en "
                "qp_SP_MasterSetup.delivery_items"
            ).format(
                delivery_type.get("title") or delivery_type.get("name") or "",
                delivery_type.get("name") or "",
            )
        rows = store.query("qp_SP_DetailLine",
                           filters={"parent": doc.get("name")})
        line = build_home_delivery_line(rows, item_code)
        if line is None:
            delivery_type = delivery.get("delivery_type") or {}
            return [], (
                "La factura del tipo de delivery '{}' no tiene lineas de "
                "detalle para enviar"
            ).format(
                delivery_type.get("title") or delivery_type.get("name") or ""
            )
        return [line], ""

    purchase_order = doc.get("nvfac_orde")
    receipt_lines = _memory_bc_receipt_lines(store, purchase_order)
    if receipt_lines:
        return receipt_lines, ""
    po_lines = _memory_bc_po_lines(store, purchase_order)
    if po_lines:
        return po_lines, ""
    return [], "La factura no tiene orden de compra ni recepciones para enviar"


def _memory_bc_receipt_lines(store, purchase_order):
    orders = parse_purchase_orders(purchase_order)
    if not orders:
        return []
    receipts = store.query(
        "qp_SP_PurchaseReceipt",
        filters={"qp_supplier_oc": ["in", orders]},
        fields=["name", "qp_supplier_oc"],
    )
    oc_by_receipt = {
        row.get("name"): row.get("qp_supplier_oc") or ""
        for row in receipts
    }
    if not oc_by_receipt:
        return []
    items = store.query(
        "qp_SP_PurchaseReceiptItem",
        filters={"parent": ["in", list(oc_by_receipt)],
                 "parenttype": "Purchase Receipt"},
        fields=["parent", "item_code", "qty", "rate", "idx", "uom"],
        order_by="parent, idx",
    )
    return [
        {
            "item_code": item.get("item_code"),
            "qty": item.get("qty"),
            "rate": item.get("rate"),
            "idx": item.get("idx") or 0,
            "uom": item.get("uom") or "",
            "receiving_no": item.get("parent") or "",
            "order_no": oc_by_receipt.get(item.get("parent")) or "",
        }
        for item in items
    ]


def _memory_bc_po_lines(store, purchase_order):
    orders = parse_purchase_orders(purchase_order)
    if not orders:
        return []
    items = store.query(
        "qp_SP_PurchaseOrderItem",
        filters={"parent": ["in", orders],
                 "parenttype": "Purchase Order"},
        fields=["parent", "item_code", "qty", "rate", "qp_unit_cost", "idx",
                "uom"],
        order_by="idx",
    )
    return [
        {
            "item_code": item.get("item_code"),
            "qty": item.get("qty"),
            "rate": item.get("rate") or item.get("qp_unit_cost"),
            "idx": item.get("idx") or 0,
            "uom": item.get("uom") or "",
            "receiving_no": "",
            "order_no": item.get("parent") or "",
        }
        for item in items
    ]


def memory_persist_invoice(store, doc, doc_number, now, sync_flow="BC"):
    if not doc_number:
        doc_number = doc.get("nvfac_nume") or doc.get("name")
    if store.exists("qp_SP_PurchaseInvoice", doc.get("name")):
        return doc_number
    now_str = now or _now_str()
    store.insert("qp_SP_PurchaseInvoice", {
        "name": doc.get("name"),
        "invoice_id": doc_number,
        "status": "Abierto",
        "supplier": None,
        "qp_sync_flow": sync_flow,
        "gp_tipo_factura_doc": doc.get("_gp_tipo_factura_doc"),
        "nvfac_nume": doc.get("nvfac_nume"),
        "detail": doc.get("nvfac_nume"),
        "nvmon_codi": doc.get("nvmon_codi") or "COP",
        "nvfac_stot": doc.get("nvfac_stot") or 0,
        "nvfac_viva": doc.get("nvfac_viva") or 0,
        "nvfac_totp": doc.get("nvfac_totp") or 0,
        "creation": now_str,
        "modified": now_str,
    })
    store.insert("qp_SP_PurchaseInvoiceBC", {
        "invoice_id": doc_number,
        "purchase_invoice": doc.get("name"),
    }, name=doc_number)
    _memory_persist_nc_devolution(store, doc)
    return doc_number


def _memory_persist_nc_devolution(store, doc):
    """Registra en memoria el consumo del banco de una NC tipo 5."""
    devolution = (doc or {}).get("_gp_nc_devolution")
    if not devolution or not isinstance(devolution, tuple) or len(devolution) != 3:
        return
    reference, pi, assigned = devolution
    pi_name = (pi or {}).get("name") if isinstance(pi, dict) else pi
    if not pi_name or not assigned:
        return
    for line in (assigned or []):
        store.insert("qp_SP_Devolution", {
            "reference_invoice": pi_name,
            "document_detail": doc.get("name"),
            "item_code": line.get("item_code"),
            "qty": line.get("qty") or 0,
            "receiving_no": line.get("receiving_no") or "",
            "order_no": line.get("order_no") or "",
        })


def memory_clear_assignment(store, doc):
    """Quita la asignacion de la factura aprobada en el store en memoria."""
    sync_line = doc.get("document_sync_line") or doc.get("nvfac_nume")
    if not sync_line or not store.exists("qp_SP_DocumentSyncLine", sync_line):
        return
    store.set_value("qp_SP_DocumentSyncLine", sync_line, "assigned_to", None)
    for row in store.query(
            "qp_SP_SyncLineAssignedUser", filters={"parent": sync_line}):
        store.delete("qp_SP_SyncLineAssignedUser", row.get("name"))


def memory_mark_registered(store, doc, doc_number=None):
    old_state = store.get_value(
        "qp_SP_DocumentDetail", doc.get("name"), "nvfac_esta"
    )
    store.set_value("qp_SP_DocumentDetail", doc.get("name"), "nvfac_esta", "BCC")
    _memory_timeline(store).set_state(
        doc.get("name"), "BCC", old_state=old_state
    )
    for alert in store.query("qp_SP_Alert", filters={"parent": doc.get("name")}):
        store.set_value("qp_SP_Alert", alert["name"], "status", "Resuelta")
    memory_clear_assignment(store, doc)


def memory_mark_error(store, doc, error):
    store.insert("qp_SP_Alert", {
        "parent": doc.get("name"),
        "message": error or "",
        "creation": _now_str(),
    })


def memory_get_super_approvers(store):
    """Configuracion de superaprobadores sembrada en el MasterSetup."""
    from qp_supplier_front.simulation.master_setup_source import (
        MemoryMasterSetupSource,
    )
    return MemoryMasterSetupSource(store).super_approvers()


def memory_mark_pending_super(store, doc, classification, requested_by, now):
    """Marca la factura "Por Autorizacion" y asigna a los superaprobadores."""
    from qp_supplier_front.simulation.assign_memory import _add_assignees
    from qp_supplier_front.uses_cases.documenteme.super_approval import (
        STATE_SUPER_APPROVAL,
    )

    name = doc.get("name")
    fields = {
        "qp_super_difference_amount": classification.get("difference_amount"),
        "qp_super_difference_percentage": classification.get(
            "difference_percentage"
        ),
        "qp_super_requested_by": requested_by,
    }
    current = store.get_value(
        "qp_SP_DocumentDetail", name, "nvfac_esta"
    )
    if current != STATE_SUPER_APPROVAL:
        _memory_timeline(store).set_state(
            name, STATE_SUPER_APPROVAL, extra_fields=fields,
            user=requested_by, now=now,
        )
    else:
        for field, value in fields.items():
            store.set_value("qp_SP_DocumentDetail", name, field, value)

    sync_line = doc.get("document_sync_line") or doc.get("nvfac_nume")
    if sync_line and store.exists("qp_SP_DocumentSyncLine", sync_line):
        _add_assignees(
            store, sync_line, classification.get("supervisors") or []
        )

    store.insert("qp_SP_Alert", {
        "parent": name,
        "message": (
            "Requiere autorizacion del super aprobador. Diferencia: monto "
            "{0}, {1}%.".format(
                classification.get("difference_amount"),
                round(classification.get("difference_percentage") or 0, 2),
            )
        ),
        "alert_type": "Alerta",
        "status": "Abierta",
        "creation": now or _now_str(),
    })

    doc.update(fields)
    doc["nvfac_esta"] = STATE_SUPER_APPROVAL


def memory_consume_receipts(store, doc, receipt_names):
    """Marca las recepciones asignadas con qp_invoice = nvfac_nume.

    Solo se consumen recepciones cuyo qp_invoice sigue vacio (evita doble
    consumo), replicando en memoria el UPDATE guardado del modo real.
    """
    if not receipt_names:
        return
    invoice_number = doc.get("nvfac_nume")
    if not invoice_number:
        return
    for name in receipt_names:
        row = store.get("qp_SP_PurchaseReceipt", name)
        if row and not row.get("qp_invoice"):
            store.set_value("qp_SP_PurchaseReceipt", name, "qp_invoice", invoice_number)


def _memory_backend(store):
    rows = store.query("qp_SP_MasterSetup")
    value = (rows[0].get("documenteme_backend") if rows else None) or ""
    return "GP" if str(value).strip().upper() == "GP" else "BC"


def memory_mark_duplicate_registered(store, doc, error, now, backend=None):
    label = "GP" if (
        str(backend or "").strip().upper() == "GP"
        or (not backend and _memory_backend(store) == "GP")
    ) else "BC"
    old_state = store.get_value(
        "qp_SP_DocumentDetail", doc.get("name"), "nvfac_esta"
    )
    store.set_value("qp_SP_DocumentDetail", doc.get("name"), "nvfac_esta", "BCC")
    _memory_timeline(store).set_state(
        doc.get("name"), "BCC", old_state=old_state
    )
    memory_clear_assignment(store, doc)
    store.insert("qp_SP_Alert", {
        "parent": doc.get("name"),
        "alert_message": (
            "La factura ya existe en {0}; se detuvo el reintento. "
            "No se pudo obtener el codigo {0} para enlazar su confirmacion. "
            "Error: {1}".format(label, error or "")
        ),
        "alert_type": "ErrorUrgente",
        "status": "Abierta",
        "alert_date": now or _now_str(),
        "creation": now or _now_str(),
    })


def memory_find_document_by_invoice_id(store, invoice_id):
    if not invoice_id:
        return None
    names = store.query("qp_SP_PurchaseInvoice",
                        filters={"invoice_id": invoice_id}, pluck="name", limit=1)
    if not names:
        return None
    name = names[0]
    if not store.exists("qp_SP_DocumentDetail", name):
        return None
    return {"name": name, "invoice_id": invoice_id}


def memory_set_confirmation_id(store, doc, confirmation_id):
    invoice_id = doc.get("invoice_id")
    for row in store.query("qp_SP_PurchaseInvoice",
                           filters={"invoice_id": invoice_id}):
        store.set_value("qp_SP_PurchaseInvoice", row["name"],
                        "confirmation_id", confirmation_id)


def memory_mark_pending_approval(store, doc):
    old_state = store.get_value(
        "qp_SP_DocumentDetail", doc.get("name"), "nvfac_esta"
    )
    store.set_value("qp_SP_DocumentDetail", doc.get("name"), "nvfac_esta", "PA")
    _memory_timeline(store).set_state(
        doc.get("name"), "PA", old_state=old_state
    )


def memory_enqueue_approve(store, doc):
    """Cash: directo a A. Credito: secuencia 030/032/033 simulada -> A."""
    conv = store.get_value("qp_SP_DocumentDetail", doc.get("name"), "nvfac_conv")
    if str(conv) == "1":
        old_state = store.get_value(
            "qp_SP_DocumentDetail", doc.get("name"), "nvfac_esta"
        )
        store.set_value("qp_SP_DocumentDetail", doc.get("name"),
                        "nvfac_esta", "A")
        store.set_value("qp_SP_DocumentDetail", doc.get("name"),
                        "qp_is_event_completed", 1)
        _memory_timeline(store).set_state(
            doc.get("name"), "A",
            extra_fields={"qp_is_event_completed": 1},
            old_state=old_state,
        )
        for alert in store.query("qp_SP_Alert",
                                 filters={"parent": doc.get("name")}):
            store.set_value("qp_SP_Alert", alert["name"], "status", "Resuelta")
    else:
        memory_run_credit_confirmation(store, doc.get("name"))


def memory_run_credit_confirmation(store, doc_name):
    """Confirma la aprobacion credito en memoria: envia 030/032/033 (simulados)
    y marca A + nvfac_ueve 033 + resuelve alertas. Si algun evento falla, deja
    PA con alerta."""
    import json

    from qp_supplier_front.resources.documenteme import runtime
    from qp_supplier_front.uses_cases.documenteme.event_logs import (
        build_event_log_entry,
        event_is_success,
        is_already_applied,
    )
    from qp_supplier_front.uses_cases.documenteme.event_notifier import (
        DOCUMENTEME_EVENT_STATES,
        _get_error_message,
        _is_error,
    )

    components = runtime.resolve()
    company_tax_id = components["company_tax_id_fn"]()
    url, headers, method = components["event_endpoint_fn"]()
    event_http_fn = components["event_http_fn"]

    doc = store.get("qp_SP_DocumentDetail", doc_name) or {}

    from qp_supplier_front.uses_cases.documenteme.event_retry import (
        sequence_for,
    )
    from qp_supplier_front.uses_cases.documenteme.notification_state import (
        start_code,
    )

    start = start_code("A", doc.get("nvfac_ueve"))
    if start is None:
        now = _now_str()
        store.insert("qp_SP_Alert", {
            "parent": doc_name,
            "alert_message": ("No se programo la notificacion: documenteme ya "
                              "reporta un evento final para la factura."),
            "alert_type": "ErrorUrgente",
            "status": "Abierta",
            "alert_date": now,
            "creation": now,
        })
        return False
    sequence = sequence_for("A")
    for event_code in sequence[sequence.index(start):]:
        payload = {
            "Nvemp_nnit": company_tax_id,
            "Nvpro_ndoc": doc.get("nvpro_ndoc"),
            "Nvfac_cont": doc.get("nvfac_cont"),
            "Nvfac_esta": DOCUMENTEME_EVENT_STATES.get(event_code, "E"),
            "Nveve_dian": event_code,
            "Nvint_desc": "Factura aprobada",
        }
        response, status = event_http_fn(payload, url, headers, method)
        now = _now_str()
        existing = store.query(
            "qp_SP_EventLog",
            filters={"parent": doc_name, "event_code": event_code},
        )
        new_is_success = event_is_success(response, status)
        already_applied = is_already_applied(response)
        error_message = (
            "" if (new_is_success and not already_applied)
            else _get_error_message(response)
        )
        action, values = build_event_log_entry(
            existing, event_code, payload, response, status, now,
            error_message,
        )
        if action == "update":
            store.update("qp_SP_EventLog", existing[-1]["name"], values)
        else:
            values["parent"] = doc_name
            store.insert("qp_SP_EventLog", values)
        if _is_error(response, status):
            store.insert("qp_SP_Alert", {
                "parent": doc_name,
                "alert_message": ("No se ha podido notificar la aprobacion de {} "
                                  "en documenteme.".format(event_code)),
                "alert_type": "ErrorUrgente",
                "status": "Abierta",
                "alert_date": now,
                "creation": now,
            })
            return False

    old_state = store.get_value("qp_SP_DocumentDetail", doc_name, "nvfac_esta")
    store.set_value("qp_SP_DocumentDetail", doc_name, "nvfac_esta", "A")
    store.set_value("qp_SP_DocumentDetail", doc_name, "nvfac_ueve", "033")
    store.set_value("qp_SP_DocumentDetail", doc_name, "qp_is_event_completed", 1)
    _memory_timeline(store).set_state(
        doc_name, "A",
        extra_fields={"qp_is_event_completed": 1},
        old_state=old_state,
    )
    for alert in store.query("qp_SP_Alert", filters={"parent": doc_name}):
        store.set_value("qp_SP_Alert", alert["name"], "status", "Resuelta")
    return True


def memory_process_confirmation(store, invoice_id, confirmation_id):
    from qp_supplier_front.uses_cases.documenteme.approve_confirmation import (
        process_confirmation,
    )

    return process_confirmation(
        invoice_id,
        confirmation_id,
        find_document_fn=lambda doc_number: memory_find_document_by_invoice_id(
            store, doc_number),
        set_confirmation_id_fn=lambda doc, conf: memory_set_confirmation_id(
            store, doc, conf),
        mark_pending_approval_fn=lambda doc: memory_mark_pending_approval(
            store, doc),
        enqueue_approve_fn=lambda doc: memory_enqueue_approve(store, doc),
        commit_fn=lambda: None,
    )


def _memory_timeline(store):
    from qp_supplier_front.simulation.timeline_memory import MemoryTimelineAdapter
    return MemoryTimelineAdapter(store)


def _now_str():
    from datetime import datetime
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")