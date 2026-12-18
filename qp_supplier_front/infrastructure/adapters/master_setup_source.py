# -*- coding: utf-8 -*-
"""
master_setup_source.py (infrastructure - MasterSetup adapter)
============================================================
Adaptador de configuracion de `qp_SP_MasterSetup` para el flujo documenteme.

La config del escenario (auto_approve, auto_reject, reintentos) se lee a
traves de este contrato, no con doctype hardcodeado en los resources:

  - RealMasterSetupSource: lee frappe (modo real). Replica exactamente las
    lecturas anteriores (mismo doctype/campo y defaults).
  - MemoryMasterSetupSource (simulation/master_setup_source.py): lee el store
    de la sesion (modo simulador), sin NUNCA caer a frappe.

Independencia real/simulador: la decision de simular vive SOLO en
resources/documenteme/runtime.py (documenteme_simulation); este adaptador no
expone ese campo. En modo real los consumidores usan por defecto la
implementacion Real (con el frappe de su propio modulo, patron frappe_module),
y en modo simulador el composition root inyecta la de memoria.
"""

from qp_supplier_front.uses_cases.documenteme.bank_mode import (
    DEFAULT_BANK_MODE,
    normalize_bank_mode,
)

MASTER_SETUP_DOCTYPE = "qp_SP_MasterSetup"

# Guard de salida a produccion: bloquea la DESCARGA de facturas nuevas
# (boton Actualizar y sync programado). La carga manual por rango lo ignora.
NEW_INVOICE_FETCH_BLOCK_FIELD = "documenteme_block_new_invoice_fetch"

MARGIN_SCOPE_DOCUMENTEME = "documenteme"
MARGIN_SCOPE_COLLECTION = "collection"

MARGIN_FIELDS = {
    MARGIN_SCOPE_DOCUMENTEME: (
        "documenteme_approval_margin_enabled",
        "documenteme_approval_margin_percent",
    ),
    MARGIN_SCOPE_COLLECTION: (
        "collection_approval_margin_enabled",
        "collection_approval_margin_percent",
    ),
}

DEFAULT_SEDE_SOURCE = "qp_md_headquarter"
DEFAULT_REJECT_MAX_ATTEMPTS = 5
DEFAULT_REJECT_RETRY_INTERVAL = 60
DEFAULT_REJECT_EVENT_DELAY = 60

SUPER_APPROVER_FIELDS = (
    "tipo",
    "user",
    "region",
    "enabled",
    "threshold_amount",
    "limit_amount",
    "threshold_percentage",
    "limit_percentage",
)


def flag_enabled(value):
    """Interpreta un Check (0/1, bool, "1") sin caer en truthiness raro.

    Un valor ilegible (columna ausente, MagicMock, None) NO bloquea la
    descarga: el guard es fail-open para no romper sitios sin el campo. Se
    exige el tipo real porque MagicMock soporta __int__ y devolveria 1.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value == 1
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true")
    return False


def percent_value(value):
    """Interpreta un porcentaje (0-100) sin depender de truthiness raro.

    Valores no numericos (MagicMock, None, etc.) devuelven 0.0.
    """
    if isinstance(value, bool):
        return 0.0
    if isinstance(value, (int, float)):
        return max(float(value), 0.0)
    if isinstance(value, str):
        try:
            return max(float(value.strip()), 0.0)
        except (TypeError, ValueError):
            return 0.0
    return 0.0


def approval_margin_fields(scope):
    """Campos (check, porcentaje) de config del margen para `scope`."""
    return MARGIN_FIELDS.get(scope)


def disabled_margin():
    return {"enabled": False, "percent": 0.0}


def super_approver_row(row):
    """Normaliza una fila (child doc o dict) a un dict plano."""
    if isinstance(row, dict):
        return {field: row.get(field) for field in SUPER_APPROVER_FIELDS}
    if hasattr(row, "as_dict"):
        data = row.as_dict()
        return {field: data.get(field) for field in SUPER_APPROVER_FIELDS}
    return {field: getattr(row, field, None) for field in SUPER_APPROVER_FIELDS}


class RealMasterSetupSource(object):
    """Config de qp_SP_MasterSetup sobre frappe (modo real)."""

    def __init__(self, frappe_module=None):
        self._frappe = frappe_module

    def _frappe_module(self):
        if self._frappe is None:
            import frappe
            return frappe
        return self._frappe

    def auto_approve_enabled(self):
        frappe = self._frappe_module()
        return bool(frappe.db.get_single_value(
            MASTER_SETUP_DOCTYPE, "auto_approve"))

    def auto_reject_rule(self):
        frappe = self._frappe_module()
        return frappe.db.get_single_value(MASTER_SETUP_DOCTYPE, "auto_reject")

    def assign_without_po_enabled(self):
        frappe = self._frappe_module()
        return bool(frappe.db.get_single_value(
            MASTER_SETUP_DOCTYPE, "assign_invoices_without_po"))

    def documenteme_backend(self):
        frappe = self._frappe_module()
        return frappe.db.get_single_value(
            MASTER_SETUP_DOCTYPE, "documenteme_backend")

    def bank_mode(self):
        """Modo de banco (Por Recepcion / Por Producto) del MasterSetup.

        Fail-safe: columna ausente (migrate pendiente) o lectura fallida
        devuelve el modo por recepcion (comportamiento actual).
        """
        frappe = self._frappe_module()
        try:
            value = frappe.db.get_single_value(
                MASTER_SETUP_DOCTYPE, "documenteme_bank_mode")
        except Exception:
            return DEFAULT_BANK_MODE
        return normalize_bank_mode(value)

    def approval_margin(self, scope=MARGIN_SCOPE_DOCUMENTEME):
        """Configuracion del margen de error de aprobacion (check + %)."""
        fields = approval_margin_fields(scope)
        if not fields:
            return disabled_margin()
        frappe = self._frappe_module()
        try:
            enabled = frappe.db.get_single_value(
                MASTER_SETUP_DOCTYPE, fields[0])
            percent = frappe.db.get_single_value(
                MASTER_SETUP_DOCTYPE, fields[1])
        except Exception:
            return disabled_margin()
        return {
            "enabled": flag_enabled(enabled),
            "percent": percent_value(percent),
        }

    def new_invoice_fetch_blocked(self):
        """True si la descarga de facturas documenteme esta bloqueada."""
        frappe = self._frappe_module()
        try:
            value = frappe.db.get_single_value(
                MASTER_SETUP_DOCTYPE, NEW_INVOICE_FETCH_BLOCK_FIELD)
        except Exception:
            # Columna ausente (migrate pendiente) o lectura fallida: fail-open.
            return False
        return flag_enabled(value)

    def reject_config(self):
        frappe = self._frappe_module()
        return {
            "max_attempts": int(frappe.db.get_single_value(
                MASTER_SETUP_DOCTYPE, "reject_retry_max_attempts")
                or DEFAULT_REJECT_MAX_ATTEMPTS),
            "retry_interval": int(frappe.db.get_single_value(
                MASTER_SETUP_DOCTYPE, "reject_retry_interval_seconds")
                or DEFAULT_REJECT_RETRY_INTERVAL),
            "event_delay": int(frappe.db.get_single_value(
                MASTER_SETUP_DOCTYPE, "reject_event_delay_seconds")
                or DEFAULT_REJECT_EVENT_DELAY),
        }

    def sede_source_doctype(self):
        frappe = self._frappe_module()
        source = frappe.db.get_single_value(
            MASTER_SETUP_DOCTYPE, "sede_source_doctype")
        return source or DEFAULT_SEDE_SOURCE

    def super_approvers(self):
        """Filas de superaprobadores del single, sin depender de permisos."""
        frappe = self._frappe_module()
        try:
            rows = frappe.get_all(
                "qp_SP_SuperApprover",
                filters={
                    "parent": MASTER_SETUP_DOCTYPE,
                    "parenttype": MASTER_SETUP_DOCTYPE,
                },
                fields=list(SUPER_APPROVER_FIELDS),
                order_by="idx asc",
            )
        except Exception:
            return []
        raw_rows = [super_approver_row(row) for row in (rows or [])]
        return _expand_super_approver_rows(raw_rows, frappe)


def _expand_super_approver_rows(raw_rows, frappe):
    """Expande filas tipo Region a sus gerentes (las Admin quedan igual)."""
    from qp_supplier_front.uses_cases.documenteme.super_approval import (
        TYPE_REGION,
        expand_super_approver_rows,
        normalize_tipo,
    )
    region_rows = [
        row for row in raw_rows
        if normalize_tipo(row.get("tipo")) == TYPE_REGION
        and (row.get("region") or "").strip()
    ]
    if not region_rows:
        return raw_rows
    from qp_supplier_front.infrastructure.adapters.region_source import (
        RealRegionSource,
    )
    regions = [row.get("region") for row in region_rows]
    managers = RealRegionSource(
        frappe_module=frappe
    ).managers_by_region(regions)
    return expand_super_approver_rows(raw_rows, managers)


def resolve_master_setup_source(data=None, frappe_module=None):
    """Adaptador de config: data.master_setup (memoria) o Real por defecto.

    Con data (facade) en modo simulador usa el adaptador de memoria; sin data
    (modo real) usa la implementacion real delegando al frappe inyectado.
    """
    if data is not None:
        refs = getattr(data, "master_setup", None)
        if refs is not None:
            return refs
    return RealMasterSetupSource(frappe_module=frappe_module)