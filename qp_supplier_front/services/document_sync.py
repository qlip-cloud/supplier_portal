from qp_supplier_front.uses_cases.documenteme.notification_state import (
    ADVANCED_STATES,
    final_state,
    is_final_conflict,
    is_locked,
    normalize,
    resolve_state,
    resolve_ueve,
)
from qp_supplier_front.uses_cases.documenteme.purchase_orders import (
    merge_purchase_orders,
)


def build_document_params(tax_id, nvfac_esta, nvfac_fini, nvfac_ffin):
    return (
        "nvemp_nnit={tax_id}"
        "&nvfac_esta={nvfac_esta}"
        "&nvfac_fini={nvfac_fini}"
        "&nvfac_ffin={nvfac_ffin}"
    ).format(tax_id=tax_id, nvfac_esta=nvfac_esta,
             nvfac_fini=nvfac_fini, nvfac_ffin=nvfac_ffin)


def is_successful_response(response, status):
    return status == 200 and isinstance(response, dict) and response.get("Result") == 0


def get_response_description(response):
    return response.get("Description") if isinstance(response, dict) else None


def log_sync_progress(message):
    """Escribe el avance del sync documenteme al archivo de log de Frappe.

    Cae en `logs/documenteme_sync.log` (bench) y `sites/<sitio>/logs/
    documenteme_sync.log` (sitio), con rotacion, para poder seguirlo en
    produccion con `tail -f`. Nunca debe romper el sync si el logging falla.
    """
    import frappe
    try:
        frappe.logger("documenteme_sync").info(message)
    except Exception:
        pass


def create_sync_log(supplier_id, tax_id, endpoint_code, payload, response, status):
    import frappe
    from qp_supplier_front.uses_cases.documents.sync_logs import (
        summarize_documents_response,
        summarize_response,
        truncate_error_message,
    )

    log = frappe.new_doc("qp_SP_DocumentSyncLog")
    if supplier_id and frappe.db.exists("Supplier", supplier_id):
        log.supplier = supplier_id
    log.tax_id = tax_id
    log.endpoint_code = endpoint_code
    log.payload = payload
    log.response = summarize_documents_response(response)
    log.status = "Success" if status == 200 else "Error"

    if status != 200:
        log.error_message = truncate_error_message(
            get_response_description(response) or summarize_response(response)
        )

    log.insert(ignore_permissions=True)
    return log.name


def convert_to_mariadb_datetime(value):
    if value and isinstance(value, str) and len(value) >= 19:
        converted = value[:19].replace("T", " ")
        if converted.startswith("0001"):
            return None
        return converted
    return value


def _set_sync_line_fields(line, log_name, doc_data):
    line.document_sync_log = log_name
    line.nvfac_cont = doc_data.get("Nvfac_cont")
    line.nvtip_docu = doc_data.get("Nvtip_docu")
    line.nvfac_nume = doc_data.get("Nvfac_nume")
    line.nvfac_cufe = doc_data.get("Nvfac_cufe")
    line.nvpro_nomb = doc_data.get("Nvpro_nomb")
    line.nvpro_ndoc = doc_data.get("Nvpro_ndoc")
    line.nvfac_fech = convert_to_mariadb_datetime(doc_data.get("Nvfac_fech"))
    line.nvmon_codi = doc_data.get("Nvmon_codi")
    line.nvfac_totp = doc_data.get("Nvfac_totp")
    line.nvfac_esta = doc_data.get("Nvfac_esta")
    line.nvfac_rfec = convert_to_mariadb_datetime(doc_data.get("Nvfac_rfec"))
    line.nvfac_orde = doc_data.get("Nvfac_orde")
    line.nvfac_rece = doc_data.get("Nvfac_rece")
    line.nvfac_refe = doc_data.get("Nvfac_refe")
    line.nvsuc_codi = doc_data.get("Nvsuc_codi")
    line.nvfac_venc = convert_to_mariadb_datetime(doc_data.get("Nvfac_venc"))
    line.nvfac_viva = doc_data.get("Nvfac_viva")
    line.nvpro_ufac = convert_to_mariadb_datetime(doc_data.get("Nvpro_ufac"))
    line.nvfac_vinc = doc_data.get("Nvfac_vinc")
    line.nvfac_vicb = doc_data.get("Nvfac_vicb")
    line.nvfac_ueve = doc_data.get("Nvfac_ueve")
    line.nvfac_stot = doc_data.get("Nvfac_stot")
    line.nvfac_vicl = doc_data.get("Nvfac_vicl")
    line.nvfac_vinp = doc_data.get("Nvfac_vinp")
    line.nvfac_vibu = doc_data.get("Nvfac_vibu")
    line.nvfac_vicu = doc_data.get("Nvfac_vicu")
    line.nvfac_vadv = doc_data.get("Nvfac_vadv")
    return line


_SYNC_LINE_VALUE_FIELDS = (
    "nvfac_cont", "nvtip_docu", "nvfac_nume", "nvfac_cufe", "nvpro_nomb",
    "nvpro_ndoc", "nvfac_fech", "nvmon_codi", "nvfac_totp", "nvfac_esta",
    "nvfac_rfec", "nvfac_orde", "nvfac_rece", "nvfac_refe", "nvsuc_codi",
    "nvfac_venc", "nvfac_viva", "nvpro_ufac", "nvfac_vinc", "nvfac_vicb",
    "nvfac_ueve", "nvfac_stot", "nvfac_vicl", "nvfac_vinp", "nvfac_vibu",
    "nvfac_vicu", "nvfac_vadv",
)

_FLOAT_SYNC_FIELDS = frozenset((
    "nvfac_totp", "nvfac_viva", "nvfac_vinc", "nvfac_vicb", "nvfac_stot",
    "nvfac_vicl", "nvfac_vinp", "nvfac_vibu", "nvfac_vicu", "nvfac_vadv",
))

_DATETIME_SYNC_FIELDS = frozenset((
    "nvfac_fech", "nvfac_rfec", "nvfac_venc", "nvpro_ufac",
))


def _normalize_sync_datetime(value):
    text = str(value).strip().replace("T", " ")
    return text[:19] if len(text) >= 19 else text


def _same_sync_line_value(field, old_value, new_value):
    if old_value == new_value:
        return True
    if old_value in (None, "") and new_value in (None, ""):
        return True
    if field in _FLOAT_SYNC_FIELDS:
        try:
            return abs(float(old_value or 0) - float(new_value or 0)) < 1e-6
        except (TypeError, ValueError):
            pass
    if field in _DATETIME_SYNC_FIELDS:
        return _normalize_sync_datetime(old_value) == _normalize_sync_datetime(new_value)
    if old_value is None or new_value is None:
        return False
    return str(old_value).strip() == str(new_value).strip()


def _update_existing_sync_line(line, log_name, doc_data):
    """Re-sincroniza una linea existente sin crear Version por bookkeeping.

    El link `document_sync_log` cambia en cada corrida: si es lo unico que
    cambio se actualiza con `db.set_value` (sin Version). Solo se hace
    `save()` (auditoria Version) cuando cambio algun dato de negocio.
    """
    import frappe

    previous_log = line.get("document_sync_log")
    before_values = {
        field: line.get(field) for field in _SYNC_LINE_VALUE_FIELDS
    }
    line = _set_sync_line_fields(line, log_name, doc_data)
    business_changed = any(
        not _same_sync_line_value(
            field, before_values.get(field), line.get(field)
        )
        for field in _SYNC_LINE_VALUE_FIELDS
    )
    if business_changed:
        line.save(ignore_permissions=True)
    elif previous_log != log_name:
        frappe.db.set_value(
            "qp_SP_DocumentSyncLine", line.name, "document_sync_log", log_name
        )
    return line


def create_sync_line(log_name, doc_data):
    import frappe

    nvfac_nume = doc_data.get("Nvfac_nume")
    nvpro_ndoc = doc_data.get("Nvpro_ndoc")

    sync_line_name = build_sync_line_name(nvpro_ndoc, nvfac_nume)

    if frappe.db.exists("qp_SP_DocumentSyncLine", sync_line_name):
        line = frappe.get_doc("qp_SP_DocumentSyncLine", sync_line_name)
        line = _update_existing_sync_line(line, log_name, doc_data)
        _reconcile_completed_line(line, doc_data)
        return line

    existing = _get_existing_sync_line(nvpro_ndoc, nvfac_nume)
    if existing:
        line = frappe.get_doc("qp_SP_DocumentSyncLine", existing)
        line = _update_existing_sync_line(line, log_name, doc_data)
        _reconcile_completed_line(line, doc_data)
        return line

    line = frappe.new_doc("qp_SP_DocumentSyncLine")
    line = _set_sync_line_fields(line, log_name, doc_data)
    line.insert(ignore_permissions=True)
    return line


def _reconcile_completed_line(line, doc_data):
    """Reconcilia el detalle ya creado con el estado/ueve del listado actual.

    Solo aplica a lineas ya completadas: el detalle se construye una sola vez
    (fase 2) y una re-sincronizacion no lo vuelve a descargar. Esta funcion
    mantiene el estado de la factura y su `nvfac_ueve` alineados con
    documenteme sin costo de HTTP ni de archivos.
    """
    if not line.get("is_completed"):
        return None
    return reconcile_detail_from_line(doc_data)


def reconcile_detail_from_line(doc_data):
    """Aplica estado/ueve de origen a un `qp_SP_DocumentDetail` existente.

    Reglas en `uses_cases/documenteme/notification_state`:
    - Origen final (A/R o ueve 031/033) manda.
    - Origen intermedio (030/032/vacio) respeta el estado local avanzado.
    - Un ueve final local nunca baja a un valor intermedio.

    No toca `is_completed`, no re-descarga el detalle ni reinicia la
    secuencia de eventos. Registra en el historial cuando el ueve cambia.
    """
    import frappe

    detail_name = _get_existing_detail_name(
        doc_data.get("Nvfac_nume"), doc_data.get("Nvpro_ndoc")
    )
    if not detail_name:
        return None

    current = frappe.db.get_value(
        "qp_SP_DocumentDetail",
        detail_name,
        ["nvfac_esta", "nvfac_ueve", "document_sync_line"],
        as_dict=True,
    ) or {}
    old_state = current.get("nvfac_esta")
    old_ueve = current.get("nvfac_ueve")

    # FE (Cerrada) es terminal: el sync no la toca en absoluto
    # (ni estado, ni ueve, ni historial, ni alertas).
    if is_locked(old_state):
        return None

    origin_state = doc_data.get("Nvfac_esta")
    origin_ueve = doc_data.get("Nvfac_ueve")
    if is_final_conflict(old_state, old_ueve, origin_state, origin_ueve):
        _record_final_conflict(
            detail_name, old_state, old_ueve, origin_state, origin_ueve
        )
        return None

    new_state = resolve_state(old_state, origin_state, origin_ueve)
    new_ueve = resolve_ueve(old_ueve, origin_ueve, current_state=old_state)

    state_changed = (new_state or "") != (old_state or "")
    ueve_changed = normalize(new_ueve) != normalize(old_ueve)
    if not state_changed and not ueve_changed:
        return None

    values = {"nvfac_esta": new_state, "nvfac_ueve": new_ueve}
    frappe.db.set_value("qp_SP_DocumentDetail", detail_name, values)
    _record_origin_history(
        detail_name, new_ueve, old_state, new_state,
        state_changed=state_changed,
    )
    if new_state in ("A", "R"):
        _clear_assignment_on_final(
            detail_name,
            current.get("document_sync_line") or detail_name,
        )
    return detail_name


def _clear_assignment_on_final(detail_name, sync_line):
    """Quita la asignacion cuando el re-sync deja la factura en A/R.

    Un origen final (documenteme ya aprobo o rechazo) debe dejar la factura
    sin asignacion, igual que el flujo manual. Lazy import: el helper real
    vive en resources y la capa services no lo importa al cargar el modulo.
    """
    if not sync_line:
        return
    from qp_supplier_front.resources.documenteme._approve_base import (
        clear_document_assignment,
    )
    clear_document_assignment({
        "name": detail_name,
        "document_sync_line": sync_line,
    })


def _record_final_conflict(detail_name, local_state, local_ueve,
                           origin_state, origin_ueve):
    """Alerta: documenteme reporta un final distinto al final local.

    No sobrescribe el estado local (ver `is_final_conflict`); deja una alerta
    abierta, deduplicada por mensaje, para revision manual.
    """
    import frappe
    from datetime import datetime

    local = final_state(local_state, local_ueve)
    origin = final_state(origin_state, origin_ueve)
    message = (
        "Documenteme reporta un estado final distinto ({0}) al estado final "
        "local ({1}). No se sobrescribe; revisar manualmente."
    ).format(origin or "-", local or "-")
    try:
        existing = frappe.get_all(
            "qp_SP_Alert",
            filters={
                "parent": detail_name,
                "status": "Abierta",
                "alert_message": message,
            },
            limit=1,
        )
        if existing:
            return None
        from qp_supplier_front.resources.documenteme._alerts import insert_alert
        insert_alert(
            detail_name, message,
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            alert_type="ErrorUrgente",
        )
    except Exception:
        frappe.log_error(
            frappe.get_traceback(), "documenteme final conflict"
        )
    return None


def _record_origin_history(detail_name, code, previous_state, current_state,
                           state_changed=True):
    """Historial: registra que el ueve/estado vino de documenteme.

    Fail-tolerant: un problema al escribir el historial no debe cortar el
    sync. Solo escribe cuando hay un codigo de origen o cambio de estado.
    """
    import frappe

    if not normalize(code) and not state_changed:
        return None
    try:
        from qp_supplier_front.infrastructure.adapters.timeline_adapter import (
            RealTimelineAdapter,
        )
        return RealTimelineAdapter(frappe_module=frappe).add_documenteme_entry(
            detail_name,
            code=code,
            previous_state=previous_state,
            current_state=current_state,
        )
    except Exception:
        frappe.log_error(
            frappe.get_traceback(), "documenteme origin history"
        )
        return None


def build_sync_line_name(nvpro_ndoc, nvfac_nume):
    """Nombre (autoname) de qp_SP_DocumentSyncLine: {nvpro_ndoc}:{nvfac_nume}."""
    if not nvpro_ndoc:
        return nvfac_nume
    return "{}:{}".format(nvpro_ndoc, nvfac_nume)


def _get_existing_sync_line(nvpro_ndoc, nvfac_nume):
    """Busca una SyncLine previa del mismo proveedor y numero de factura.

    Cubre el formato legacy (name == nvfac_nume) y el prefijado, para
    reutilizar la linea ya sincronizada (sin duplicarla ni forzar una
    re-sincronizacion del detalle). Retorna el name o None.
    """
    import frappe

    if not nvfac_nume:
        return None
    filters = {"nvfac_nume": nvfac_nume}
    if nvpro_ndoc:
        filters["nvpro_ndoc"] = nvpro_ndoc
    names = frappe.get_all(
        "qp_SP_DocumentSyncLine",
        filters=filters,
        pluck="name",
        limit=1,
    )
    return names[0] if names else None


def create_sync_lines(log_name, ldocuments):
    for doc_data in ldocuments:
        create_sync_line(log_name, doc_data)


def build_detail_params(nvemp_nnit, nvpro_ndoc, nvfac_esta, nvfac_nume):
    return (
        "nvemp_nnit={nvemp_nnit}"
        "&nvfac_esta={nvfac_esta}"
        "&nvfac_nume={nvfac_nume}"
        "&nvpro_docu={nvpro_docu}"
    ).format(nvemp_nnit=nvemp_nnit, nvfac_esta=nvfac_esta,
             nvfac_nume=nvfac_nume, nvpro_docu=nvpro_ndoc)


def get_log_company_tax_id(log_name):
    import frappe
    if not log_name:
        return None
    return frappe.db.get_value("qp_SP_DocumentSyncLog", log_name, "tax_id")


def get_uncompleted_lines():
    import frappe
    return frappe.get_all(
        "qp_SP_DocumentSyncLine",
        filters={"is_completed": 0},
        fields=["name", "document_sync_log", "nvpro_ndoc", "nvfac_esta", "nvfac_nume"]
    )


def create_attached_file(detail_name, attached_item):
    import frappe
    import base64
    file_name = attached_item.get("Nvdoc_nomb")
    file_type = attached_item.get("Nvdoc_tipo")
    file_content_b64 = attached_item.get("Nvdoc_file")

    if not file_content_b64:
        return None

    content = base64.b64decode(file_content_b64)

    file_doc = frappe.get_doc({
        "doctype": "File",
        "file_name": file_name,
        "content": content,
        "attached_to_doctype": "qp_SP_DocumentDetail",
        "attached_to_name": detail_name,
    })
    file_doc.save(ignore_permissions=True)

    return file_doc


def create_detail_line(detalle_item):
    import frappe
    line = frappe.new_doc("qp_SP_DetailLine")
    line.nvdet_cont = detalle_item.get("Nvdet_cont")
    line.nvpro_codi = detalle_item.get("Nvpro_codi")
    line.nvdet_desc = detalle_item.get("Nvdet_desc")
    line.nvdet_tcan = detalle_item.get("Nvdet_tcan")
    line.nvdet_valo = detalle_item.get("Nvdet_valo")
    line.nvdet_stot = detalle_item.get("Nvdet_stot")
    line.nvdet_orde = detalle_item.get("Nvdet_orde")
    line.nvdet_rece = detalle_item.get("Nvdet_rece")
    line.nvdet_vdes = detalle_item.get("Nvdet_vdes")
    line.nvuni_desc = detalle_item.get("Nvuni_desc")
    line.nvdet_nota = detalle_item.get("Nvdet_nota")

    for impuesto in (detalle_item.get("lImpuestos") or []):
        tax_line = line.append("impuestos")
        tax_line.nvimp_cdia = impuesto.get("Nvimp_cdia")
        tax_line.nvimp_desc = impuesto.get("Nvimp_desc")
        tax_line.nvimp_base = impuesto.get("Nvimp_base")
        tax_line.nvimp_valo = impuesto.get("Nvimp_valo")
        tax_line.nvimp_porc = impuesto.get("Nvimp_porc")

    return line


def _resolve_sync_state(current_state, origin_state, origin_ueve):
    """Compatibilidad: delega en el nucleo puro `notification_state`.

    Reglas: un origen final (A/R o ueve 031/033) manda; un origen intermedio
    (030/032/vacio) nunca degrada un estado local avanzado.
    """
    return resolve_state(current_state, origin_state, origin_ueve)


def _set_document_detail_fields(doc, document_data):
    current_state = doc.get("nvfac_esta")
    current_ueve = doc.get("nvfac_ueve")
    origin_state = document_data.get("Nvfac_esta")
    origin_ueve = document_data.get("Nvfac_ueve")
    conflict = is_final_conflict(
        current_state, current_ueve, origin_state, origin_ueve
    )
    origin_po = str(document_data.get("Nvfac_orde") or "").strip()
    manual_po = str(doc.get("qp_manual_purchase_order") or "").strip()
    doc.nvfac_cont = document_data.get("Nvfac_cont")
    doc.nvtip_docu = document_data.get("Nvtip_docu")
    doc.nvfac_nume = document_data.get("Nvfac_nume")
    doc.nvfac_cufe = document_data.get("Nvfac_cufe")
    doc.nvpro_nomb = document_data.get("Nvpro_nomb")
    doc.nvpro_ndoc = document_data.get("Nvpro_ndoc")
    doc.nvfac_fech = convert_to_mariadb_datetime(document_data.get("Nvfac_fech"))
    doc.nvmon_codi = document_data.get("Nvmon_codi")
    doc.nvfac_totp = document_data.get("Nvfac_totp")
    doc.nvfac_esta = current_state if conflict else resolve_state(
        current_state, origin_state, origin_ueve
    )
    doc.nvfac_rfec = convert_to_mariadb_datetime(document_data.get("Nvfac_rfec"))
    # Si el usuario ya ajusto las OC, su seleccion manda: puede haber quitado
    # la OC que vino mal desde el origen y el re-sync no debe reinyectarla.
    user_managed = bool(str(doc.get("qp_manual_po_assigned_at") or "").strip())
    if not user_managed:
        doc.nvfac_orde = ", ".join(
            merge_purchase_orders(origin_po, manual_po))
        if doc.nvfac_esta == "SO" and origin_po:
            doc.nvfac_esta = "E"
    doc.nvfac_rece = document_data.get("Nvfac_rece")
    doc.nvfac_refe = document_data.get("Nvfac_refe")
    doc.nvsuc_codi = document_data.get("Nvsuc_codi")
    doc.nvfac_venc = convert_to_mariadb_datetime(document_data.get("Nvfac_venc"))
    doc.nvfac_viva = document_data.get("Nvfac_viva")
    doc.nvpro_ufac = convert_to_mariadb_datetime(document_data.get("Nvpro_ufac"))
    doc.nvfac_ueve = current_ueve if conflict else resolve_ueve(
        current_ueve, origin_ueve, current_state=current_state
    )
    doc.nvfac_stot = document_data.get("Nvfac_stot")
    doc.nvfac_vinc = document_data.get("Nvfac_vinc")
    doc.nvfac_vicb = document_data.get("Nvfac_vicb")
    doc.nvfac_vicl = document_data.get("Nvfac_vicl")
    doc.nvfac_vinp = document_data.get("Nvfac_vinp")
    doc.nvfac_vibu = document_data.get("Nvfac_vibu")
    doc.nvfac_vicu = document_data.get("Nvfac_vicu")
    doc.nvfac_vadv = document_data.get("Nvfac_vadv")
    doc.nvfac_conv = document_data.get("Nvfac_conv")
    doc.nvfac_fpag = document_data.get("Nvfac_fpag")
    doc.nvpro_cciu = document_data.get("Nvpro_cciu")
    doc.nvpro_ciud = document_data.get("Nvpro_ciud")
    doc.nvpro_cpai = document_data.get("Nvpro_cpai")
    doc.nvpro_pais = document_data.get("Nvpro_pais")
    doc.nvpro_dire = document_data.get("Nvpro_dire")
    doc.nvfac_tota = document_data.get("Nvfac_tota")
    doc.nvfac_votr = document_data.get("Nvfac_votr")
    return doc


def _is_service_supplier(tax_id):
    """True si el NIT corresponde a un proveedor de servicio (CxP)."""
    import frappe
    from qp_supplier_front.infrastructure.adapters.item_homologation_adapter import (
        resolve_supplier,
    )

    if not tax_id:
        return False
    supplier = resolve_supplier(tax_id)
    if not supplier:
        return False
    return bool(frappe.db.get_value(
        "Supplier", supplier, "qp_is_service_supplier"
    ))


def _resolve_nc_detail_state(detail):
    """Estado local de una nota de credito sin factura de compra referenciada.

    Una NC tipo 5 (proveedor NO servicio) sin qp_ref_invoice no puede armar su
    payload (el proveedor no agrega la referencia en el XML porque la factura
    referenciada ya fue aceptada); se marca "SR" (Sin referencia) hasta que el
    usuario asigne la factura de compra. NC tipo 4 (proveedor de servicio) y
    las ya avanzadas (BCC/PA/A/R) conservan su estado.
    """
    if (detail.get("nvtip_docu") or "") != "C":
        return detail.get("nvfac_esta")
    current = detail.get("nvfac_esta") or "T"
    if is_locked(current):
        return current
    if current in ADVANCED_STATES:
        return current
    if detail.get("qp_ref_invoice"):
        return current
    if _is_service_supplier(detail.get("nvpro_ndoc")):
        return current
    return "SR"


def _set_nc_period_from_xml(detail, attached_list):
    """Rango de fechas (StartDate/EndDate) del XML de una NC a los campos."""
    import base64
    from qp_supplier_front.services.xml_period import extract_period_dates

    for attached_item in (attached_list or []):
        if (attached_item.get("Nvdoc_tipo") or "").upper() != "XML":
            continue
        file_content_b64 = attached_item.get("Nvdoc_file")
        if not file_content_b64:
            continue
        try:
            xml_content = base64.b64decode(file_content_b64)
        except Exception:
            continue
        start, end = extract_period_dates(xml_content)
        if start or end:
            detail.qp_ref_date_start = start
            detail.qp_ref_date_end = end
        break


def _apply_nc_sync_fields(detail, attached_list):
    """Notas de credito: estado SR (sin referencia) y rango de fechas del XML."""
    if (detail.get("nvtip_docu") or "") != "C":
        return detail
    _set_nc_period_from_xml(detail, attached_list)
    detail.nvfac_esta = _resolve_nc_detail_state(detail)
    return detail


def _create_allowance_charges_from_xml(detail, attached_list):
    import base64
    from qp_supplier_front.services.xml_allowance_charge import extract_document_allowance_charges

    for attached_item in (attached_list or []):
        if attached_item.get("Nvdoc_tipo") != "XML":
            continue
        file_content_b64 = attached_item.get("Nvdoc_file")
        if not file_content_b64:
            continue
        xml_content = base64.b64decode(file_content_b64)
        for charge in extract_document_allowance_charges(xml_content):
            row = detail.append("allowance_charges", {})
            row.charge_indicator = charge.get("charge_indicator", 0)
            row.reason_code = charge.get("reason_code")
            row.reason = charge.get("reason")
            row.multiplier_factor = charge.get("multiplier_factor")
            row.amount = charge.get("amount")
            row.currency = charge.get("currency")
            row.base_amount = charge.get("base_amount")

def _get_existing_detail_name(nvfac_nume, nvpro_ndoc=None):
    import frappe
    if not nvfac_nume:
        return None
    filters = {"nvfac_nume": nvfac_nume}
    if nvpro_ndoc:
        filters["nvpro_ndoc"] = nvpro_ndoc
    names = frappe.get_all(
        "qp_SP_DocumentDetail",
        filters=filters,
        pluck="name",
        limit=1,
    )
    return names[0] if names else None


def create_document_detail(document_sync_line_name, document_data, attached_list):
    import frappe

    nvfac_nume = document_data.get("Nvfac_nume")
    nvpro_ndoc = document_data.get("Nvpro_ndoc")
    detail_name = _get_existing_detail_name(nvfac_nume, nvpro_ndoc)

    if detail_name:
        detail = frappe.get_doc("qp_SP_DocumentDetail", detail_name)
        previous_state = detail.get("nvfac_esta")
        previous_ueve = detail.get("nvfac_ueve")
        # FE: no se re-descarga ni se re-puebla nada de la factura.
        if is_locked(previous_state):
            return detail
        detail = _set_document_detail_fields(detail, document_data)
        detail.document_sync_line = document_sync_line_name
        _apply_nc_sync_fields(detail, attached_list)

        # Clean up old File docs before clearing child table
        old_file_ids = frappe.db.sql_list(
            "SELECT file_id FROM `tabqp_SP_DocumentAttach` WHERE parent=%s",
            detail_name
        )
        for file_id in old_file_ids:
            if file_id:
                frappe.delete_doc("File", file_id, ignore_permissions=True, force=True)

        # Remove old child rows from DB
        frappe.db.sql("DELETE FROM `tabqp_SP_DetailLine` WHERE parent=%s", detail_name)
        frappe.db.sql("DELETE FROM `tabqp_SP_DocumentAttach` WHERE parent=%s", detail_name)
        frappe.db.sql("DELETE FROM `tabqp_SP_AllowanceCharge` WHERE parent=%s", detail_name)

        # Clear the child rows already loaded in memory by get_doc, otherwise
        # save() re-persists the stale rows and _validate_links fails on the
        # File links that were deleted above.
        detail.detail_lines = []
        detail.attached_files = []
        detail.allowance_charges = []

        # Re-populate detail lines
        for detalle_item in (document_data.get("Detalle") or []):
            detail.append("detail_lines", create_detail_line(detalle_item))

        # Re-populate attached files
        for attached_item in (attached_list or []):
            file_doc = create_attached_file(detail_name, attached_item)
            if file_doc:
                attach_row = detail.append("attached_files")
                attach_row.file_name = attached_item.get("Nvdoc_nomb")
                attach_row.file_type = attached_item.get("Nvdoc_tipo")
                attach_row.file_url = file_doc.file_url
                attach_row.file_id = file_doc.name

        _create_allowance_charges_from_xml(detail, attached_list)

        detail.save(ignore_permissions=True)
        if is_final_conflict(
            previous_state, previous_ueve,
            document_data.get("Nvfac_esta"), document_data.get("Nvfac_ueve"),
        ):
            _record_final_conflict(
                detail.name, previous_state, previous_ueve,
                document_data.get("Nvfac_esta"),
                document_data.get("Nvfac_ueve"),
            )
        _record_detail_origin_entry(detail, previous_state, previous_ueve)
        return detail

    detail = frappe.new_doc("qp_SP_DocumentDetail")
    detail.document_sync_line = document_sync_line_name
    detail = _set_document_detail_fields(detail, document_data)
    _apply_nc_sync_fields(detail, attached_list)

    for detalle_item in (document_data.get("Detalle") or []):
        detail_line = create_detail_line(detalle_item)
        detail.append("detail_lines", detail_line)

    detail.insert(ignore_permissions=True)

    for attached_item in (attached_list or []):
        file_doc = create_attached_file(detail.name, attached_item)
        if file_doc:
            attach_row = detail.append("attached_files")
            attach_row.file_name = attached_item.get("Nvdoc_nomb")
            attach_row.file_type = attached_item.get("Nvdoc_tipo")
            attach_row.file_url = file_doc.file_url
            attach_row.file_id = file_doc.name

    _create_allowance_charges_from_xml(detail, attached_list)

    detail.save(ignore_permissions=True)

    if normalize(document_data.get("Nvfac_ueve")):
        _record_origin_history(
            detail.name,
            detail.get("nvfac_ueve"),
            None,
            detail.get("nvfac_esta"),
            state_changed=False,
        )

    return detail


def _record_detail_origin_entry(detail, previous_state, previous_ueve):
    """Historial (fase 2): registra el ueve de origen si cambio.

    Un cambio solo de estado ya lo registra el hook before_save; aca solo se
    agrega la entrada de origen cuando llego un codigo de notificacion nuevo.
    """
    ueve_changed = normalize(previous_ueve) != normalize(detail.get("nvfac_ueve"))
    if not ueve_changed or not normalize(detail.get("nvfac_ueve")):
        return None
    state_changed = (previous_state or "") != (detail.get("nvfac_esta") or "")
    return _record_origin_history(
        detail.name,
        detail.get("nvfac_ueve"),
        previous_state,
        detail.get("nvfac_esta"),
        state_changed=state_changed,
    )


def log_sync_attempt(line_name, status, error_message, response):
    """Registra un intento de detalle como child directo (sin Version).

    La respuesta se guarda compacta (sin archivos/base64); si el intento es
    identico a uno previo de la misma linea se actualiza fecha y contador.
    """
    import frappe
    from datetime import datetime
    from qp_supplier_front.uses_cases.documents.sync_logs import (
        attempt_fingerprint,
        find_repeated_attempt,
        next_attempt_count,
        summarize_response,
        truncate_error_message,
    )

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    error_message = truncate_error_message(error_message)
    user = getattr(getattr(frappe, "session", None), "user", None) or "Administrator"
    summary = summarize_response(response)
    fingerprint = attempt_fingerprint(status, error_message, summary)
    existing = frappe.db.sql(
        """
        SELECT name, fingerprint, attempt_count, idx
        FROM `tabqp_SP_DetailSyncAttempt`
        WHERE parent = %s
        ORDER BY idx ASC
        """,
        (line_name,),
        as_dict=True,
    ) or []
    repeated = find_repeated_attempt(existing, fingerprint)
    if repeated:
        frappe.db.sql(
            """
            UPDATE `tabqp_SP_DetailSyncAttempt`
            SET attempt_date = %s, attempt_count = %s, modified = %s,
                modified_by = %s
            WHERE name = %s
            """,
            (now, next_attempt_count(repeated), now, user,
             repeated["name"]),
        )
        return repeated["name"]

    next_idx = max(
        [int(row.get("idx") or 0) for row in existing] or [0]
    ) + 1
    row_name = frappe.generate_hash(length=10)
    frappe.db.sql(
        """
        INSERT INTO `tabqp_SP_DetailSyncAttempt`
        (name, parent, parentfield, parenttype, idx, attempt_date,
         first_attempt_date, attempt_count, status, error_message, response,
         fingerprint, creation, modified, modified_by, owner)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s)
        """,
        (
            row_name,
            line_name,
            "sync_attempts",
            "qp_SP_DocumentSyncLine",
            next_idx,
            now,
            now,
            1,
            status,
            error_message,
            summary,
            fingerprint,
            now,
            now,
            user,
            user,
        ),
    )
    return row_name


def mark_line_completed(line_name):
    import frappe
    frappe.db.set_value(
        "qp_SP_DocumentSyncLine", line_name, "is_completed", 1
    )


def detail_exists(nvfac_nume, nvpro_ndoc=None):
    """True si la factura ya tiene un qp_SP_DocumentDetail."""
    return bool(_get_existing_detail_name(nvfac_nume, nvpro_ndoc))


def mark_arrived_final(line_name):
    """Marca la linea como 'llego final' y la cierra sin descargar detalle.

    Documenteme solo expone el detalle de facturas en estados no finales; una
    factura que aparece por primera vez ya en A/R nunca se podra descargar.
    Se conserva la linea (datos del listado) y se evita el reintento perpetuo.
    """
    import frappe
    frappe.db.set_value(
        "qp_SP_DocumentSyncLine", line_name, "arrived_final", 1
    )
    frappe.db.set_value(
        "qp_SP_DocumentSyncLine", line_name, "is_completed", 1
    )
