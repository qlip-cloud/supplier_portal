# -*- coding: utf-8 -*-
"""
region_source.py (infrastructure - region adapter)
==================================================
Adaptador de regiones y su relacion con sedes/ordenes de compra para
documenteme:

  - RealRegionSource: lee frappe (modo real).
  - MemoryRegionSource (simulation/region_source.py): lee el MemoryStore.

Contrato usado por la visibilidad/asignacion del superaprobador regional.
"""

REGION_DOCTYPE = "qp_SP_Region"
REGION_USER_DOCTYPE = "qp_SP_RegionUser"
HEADQUARTER_DOCTYPE = "qp_md_headquarter"
PURCHASE_ORDER_DOCTYPE = "Purchase Order"


def _frappe():
    import frappe
    return frappe


def _unique(values):
    result = []
    for value in (values or []):
        cleaned = str(value or "").strip()
        if cleaned and cleaned not in result:
            result.append(cleaned)
    return result


class RealRegionSource(object):
    """Regiones, gerentes y sedes/ordenes de compra sobre frappe."""

    def __init__(self, frappe_module=None):
        self._frappe = frappe_module

    def _frappe_module(self):
        if self._frappe is None:
            return _frappe()
        return self._frappe

    def managers_by_region(self, regions=None):
        """{region: [usuarios]} con los gerentes configurados."""
        frappe = self._frappe_module()
        filters = {"parenttype": REGION_DOCTYPE}
        if regions is not None:
            wanted = _unique(regions)
            if not wanted:
                return {}
            filters["parent"] = ["in", wanted]
        try:
            rows = frappe.get_all(
                REGION_USER_DOCTYPE,
                filters=filters,
                fields=["parent", "user"],
            ) or []
        except Exception:
            return {}
        grouped = {}
        for row in rows:
            parent = (row.get("parent") or "").strip()
            user = (row.get("user") or "").strip()
            if not parent or not user:
                continue
            users = grouped.setdefault(parent, [])
            if user not in users:
                users.append(user)
        return grouped

    def headquarters_for_orders(self, orders):
        """{orden_compra: codigo_sede} para las OC indicadas."""
        frappe = self._frappe_module()
        names = _unique(orders)
        if not names:
            return {}
        try:
            rows = frappe.get_all(
                PURCHASE_ORDER_DOCTYPE,
                filters={"name": ["in", names]},
                fields=["name", "qp_headquarter"],
            ) or []
        except Exception:
            return {}
        return dict(
            (row.get("name"), row.get("qp_headquarter") or "")
            for row in rows if row.get("name")
        )

    def regions_for_headquarters(self, codes):
        """{codigo_sede: region} para las sedes indicadas."""
        frappe = self._frappe_module()
        wanted = _unique(codes)
        if not wanted:
            return {}
        try:
            rows = frappe.get_all(
                HEADQUARTER_DOCTYPE,
                filters={"name": ["in", wanted]},
                fields=["name", "code", "region"],
            ) or []
        except Exception:
            return {}
        mapping = {}
        for row in rows:
            region = row.get("region") or ""
            if row.get("name"):
                mapping[row.get("name")] = region
            if row.get("code"):
                mapping[row.get("code")] = region
        return mapping
