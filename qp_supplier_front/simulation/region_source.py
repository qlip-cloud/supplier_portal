# -*- coding: utf-8 -*-
"""
region_source.py (documenteme simulation)
=========================================
Implementacion in-memory del contrato RealRegionSource sobre el MemoryStore.
"""

REGION_DOCTYPE = "qp_SP_Region"
REGION_USER_DOCTYPE = "qp_SP_RegionUser"
HEADQUARTER_DOCTYPE = "qp_md_headquarter"
PURCHASE_ORDER_DOCTYPE = "qp_SP_PurchaseOrder"


def _unique(values):
    result = []
    for value in (values or []):
        cleaned = str(value or "").strip()
        if cleaned and cleaned not in result:
            result.append(cleaned)
    return result


class MemoryRegionSource(object):

    def __init__(self, store):
        self._store = store

    def managers_by_region(self, regions=None):
        filters = {}
        if regions is not None:
            wanted = _unique(regions)
            if not wanted:
                return {}
            filters["parent"] = ["in", wanted]
        rows = self._store.query(
            REGION_USER_DOCTYPE,
            filters=filters,
            fields=["parent", "user"],
        ) or []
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
        names = _unique(orders)
        if not names:
            return {}
        rows = self._store.query(
            PURCHASE_ORDER_DOCTYPE,
            filters={"name": ["in", names]},
            fields=["name", "qp_headquarter"],
        ) or []
        return dict(
            (row.get("name"), row.get("qp_headquarter") or "")
            for row in rows if row.get("name")
        )

    def regions_for_headquarters(self, codes):
        wanted = _unique(codes)
        if not wanted:
            return {}
        rows = self._store.query(
            HEADQUARTER_DOCTYPE,
            filters={"name": ["in", wanted]},
            fields=["name", "code", "region"],
        ) or []
        mapping = {}
        for row in rows:
            region = row.get("region") or ""
            if row.get("name"):
                mapping[row.get("name")] = region
            if row.get("code"):
                mapping[row.get("code")] = region
        return mapping
