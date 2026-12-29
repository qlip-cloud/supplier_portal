# -*- coding: utf-8 -*-
"""
approval_margin_adapter.py (infrastructure)
===========================================
Resolver del margen de error de aprobacion (documenteme / collection).

Combina la configuracion de `qp_SP_MasterSetup` (via master_setup_source) con
los tipos de OC (`Purchase Order.qp_oc_type` -> `qp_SP_OCType.is_inventariable`)
y devuelve la tolerancia extendida por factura, o None si el margen no aplica.

Se usa en todos los puntos de cobertura (promocion a V, auto-asignacion,
validacion de aprobacion, seleccion manual, enriquecimiento/badge front y
collection). Funciona con datos reales (frappe) o con DataFacade en simulacion.
"""

from qp_supplier_front.infrastructure.adapters.master_setup_source import (
    MARGIN_SCOPE_DOCUMENTEME,
    disabled_margin,
    resolve_master_setup_source,
)
from qp_supplier_front.uses_cases.documenteme.approval_margin import (
    margin_epsilon_for_invoice,
)
from qp_supplier_front.uses_cases.documenteme.purchase_orders import (
    parse_purchase_orders,
)

PO_DOCTYPE = "Purchase Order"
PO_DOCTYPE_SIM = "qp_SP_PurchaseOrder"
OC_TYPE_DOCTYPE = "qp_SP_OCType"


class ApprovalMarginResolver(object):
    """Resuelve la tolerancia extendida por factura (o None).

    Guarda en cache la configuracion y los tipos de OC de cada orden pedida,
    de modo que un mismo resolvedor se reutilice durante una corrida/pagina.
    """

    def __init__(self, scope=MARGIN_SCOPE_DOCUMENTEME, source=None, data=None,
                 frappe_module=None):
        self.scope = scope
        self.data = data
        self._frappe = frappe_module
        self._source = source or resolve_master_setup_source(
            data=data, frappe_module=frappe_module
        )
        self._config = None
        self._order_types = {}

    def _frappe_module(self):
        if self._frappe is None:
            import frappe
            return frappe
        return self._frappe

    def _is_memory_data(self):
        return bool(
            self.data is not None
            and getattr(self.data, "is_in_memory", False)
        )

    def _get_all(self, doctype, filters=None, fields=None):
        if self.data is not None:
            return self.data.get_all(
                doctype, filters=filters or {}, fields=fields or []
            )
        frappe = self._frappe_module()
        return frappe.get_all(
            doctype, filters=filters or {}, fields=fields or []
        )

    def config(self):
        if self._config is not None:
            return self._config
        try:
            configured = self._source.approval_margin(self.scope)
        except Exception:
            configured = disabled_margin()
        enabled = bool((configured or {}).get("enabled"))
        try:
            percent = float((configured or {}).get("percent") or 0.0)
        except (TypeError, ValueError):
            percent = 0.0
        self._config = {
            "enabled": enabled,
            "percent": max(percent, 0.0),
        }
        return self._config

    def is_enabled(self):
        config = self.config()
        return bool(config.get("enabled") and config.get("percent", 0) > 0)

    def prefetch(self, docs):
        """Precarga los tipos de OC de las facturas indicadas en un solo lote."""
        if not self.is_enabled():
            return
        orders = []
        seen = set()
        for doc in (docs or []):
            for order in parse_purchase_orders(
                    (doc or {}).get("nvfac_orde")):
                if order and order not in seen and order not in self._order_types:
                    seen.add(order)
                    orders.append(order)
        if orders:
            self._load_order_types(orders)

    def _po_doctype(self):
        return PO_DOCTYPE_SIM if self._is_memory_data() else PO_DOCTYPE

    def _load_order_types(self, orders):
        missing = [
            order for order in orders if order not in self._order_types
        ]
        if not missing:
            return
        try:
            po_rows = self._get_all(
                self._po_doctype(),
                filters={"name": ["in", missing]},
                fields=["name", "qp_oc_type"],
            ) or []
        except Exception:
            po_rows = []
        try:
            type_rows = self._get_all(
                OC_TYPE_DOCTYPE,
                filters={},
                fields=["name", "oc_type", "is_inventariable"],
            ) or []
        except Exception:
            type_rows = []

        type_flags = {}
        for row in type_rows:
            flag = bool(row.get("is_inventariable"))
            for key in (row.get("name"), row.get("oc_type")):
                if key and key not in type_flags:
                    type_flags[key] = flag

        found = {}
        for row in po_rows:
            order = row.get("name")
            if not order:
                continue
            code = str(row.get("qp_oc_type") or "").strip()
            if not code or code not in type_flags:
                found[order] = None
            else:
                found[order] = type_flags[code]
        for order in missing:
            self._order_types[order] = found.get(order)

    def _order_inventariable_map(self, orders):
        missing = [order for order in orders if order not in self._order_types]
        if missing:
            self._load_order_types(missing)
        return {order: self._order_types.get(order) for order in orders}

    def epsilon_for(self, doc):
        """Tolerancia extendida para `doc`, o None si no aplica."""
        config = self.config()
        if not config.get("enabled") or config.get("percent", 0) <= 0:
            return None
        orders = parse_purchase_orders((doc or {}).get("nvfac_orde"))
        if not orders:
            return None
        order_map = self._order_inventariable_map(orders)
        return margin_epsilon_for_invoice(
            doc or {}, config.get("percent"), order_map
        )
