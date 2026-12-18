# -*- coding: utf-8 -*-
"""
master_setup_source.py (documenteme simulation)
===============================================
Implementacion in-memory del adaptador de config de `qp_SP_MasterSetup`.

Lee SOLO del MemoryStore de la sesion (fila seed sembrada por los seeds); si
un campo no esta sembrado devuelve None/default. NUNCA hace lectura por frappe,
garantizando la independencia del modo real (la simulacion no se contamina con
la configuracion real).
"""

MASTER_SETUP_DOCTYPE = "qp_SP_MasterSetup"

DEFAULT_SEDE_SOURCE = "qp_md_headquarter"
DEFAULT_REJECT_MAX_ATTEMPTS = 5
DEFAULT_REJECT_RETRY_INTERVAL = 60
DEFAULT_REJECT_EVENT_DELAY = 60


class MemoryMasterSetupSource(object):

    def __init__(self, store):
        self._store = store

    def _value(self, field):
        rows = self._store.query(MASTER_SETUP_DOCTYPE)
        if not rows:
            return None
        return rows[0].get(field)

    def auto_approve_enabled(self):
        return bool(self._value("auto_approve"))

    def auto_reject_rule(self):
        return self._value("auto_reject")

    def assign_without_po_enabled(self):
        return bool(self._value("assign_invoices_without_po"))

    def documenteme_backend(self):
        return self._value("documenteme_backend")

    def bank_mode(self):
        from qp_supplier_front.uses_cases.documenteme.bank_mode import (
            normalize_bank_mode,
        )
        return normalize_bank_mode(self._value("documenteme_bank_mode"))

    def approval_margin(self, scope="documenteme"):
        """Config del margen de error de aprobacion desde el store."""
        from qp_supplier_front.infrastructure.adapters.master_setup_source import (
            approval_margin_fields,
            disabled_margin,
            flag_enabled,
            percent_value,
        )
        fields = approval_margin_fields(scope)
        if not fields:
            return disabled_margin()
        return {
            "enabled": flag_enabled(self._value(fields[0])),
            "percent": percent_value(self._value(fields[1])),
        }

    def new_invoice_fetch_blocked(self):
        from qp_supplier_front.infrastructure.adapters.master_setup_source import (
            flag_enabled,
        )
        return flag_enabled(self._value("documenteme_block_new_invoice_fetch"))

    def reject_config(self):
        return {
            "max_attempts": int(self._value("reject_retry_max_attempts")
                                or DEFAULT_REJECT_MAX_ATTEMPTS),
            "retry_interval": int(self._value("reject_retry_interval_seconds")
                                  or DEFAULT_REJECT_RETRY_INTERVAL),
            "event_delay": int(self._value("reject_event_delay_seconds")
                               or DEFAULT_REJECT_EVENT_DELAY),
        }

    def sede_source_doctype(self):
        return self._value("sede_source_doctype") or DEFAULT_SEDE_SOURCE

    def super_approvers(self):
        from qp_supplier_front.infrastructure.adapters.master_setup_source import (
            super_approver_row,
        )
        from qp_supplier_front.simulation.region_source import (
            MemoryRegionSource,
        )
        from qp_supplier_front.uses_cases.documenteme.super_approval import (
            TYPE_REGION,
            expand_super_approver_rows,
            normalize_tipo,
        )
        rows = self._value("super_approvers") or []
        raw_rows = [super_approver_row(row) for row in rows]
        region_rows = [
            row for row in raw_rows
            if normalize_tipo(row.get("tipo")) == TYPE_REGION
            and (row.get("region") or "").strip()
        ]
        if not region_rows:
            return raw_rows
        regions = [row.get("region") for row in region_rows]
        managers = MemoryRegionSource(
            self._store
        ).managers_by_region(regions)
        return expand_super_approver_rows(raw_rows, managers)
