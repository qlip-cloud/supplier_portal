# -*- coding: utf-8 -*-
"""
invoice_regions.py (services)
=============================
Resuelve las regiones de una factura documenteme a partir de sus OC:

  factura.nvfac_orde (1 o varias OC) -> Purchase Order.qp_headquarter
  -> qp_md_headquarter.region

Con varias OC en sedes de regiones distintas se devuelven todas las regiones
involucradas. No importa Frappe: usa el region_source inyectado (real o
memoria).
"""

from qp_supplier_front.uses_cases.documenteme.purchase_orders import (
    parse_purchase_orders,
)


def region_source_for(data=None):
    """Adaptador de regiones segun el modo (facade de memoria o real)."""
    if data is not None:
        source = getattr(data, "region_source", None)
        if source is not None:
            return source
    from qp_supplier_front.infrastructure.adapters.region_source import (
        RealRegionSource,
    )
    return RealRegionSource()


def resolve_many_invoice_regions(documents, source):
    """Lista de regiones por documento, en el mismo orden de entrada."""
    docs = list(documents or [])
    orders_by_doc = []
    all_orders = []
    for doc in docs:
        orders = parse_purchase_orders((doc or {}).get("nvfac_orde"))
        orders_by_doc.append(orders)
        for order in orders:
            if order not in all_orders:
                all_orders.append(order)

    headquarters = (
        source.headquarters_for_orders(all_orders) if all_orders else {}
    )
    headquarter_codes = []
    for order in all_orders:
        headquarter = (headquarters.get(order) or "").strip()
        if headquarter and headquarter not in headquarter_codes:
            headquarter_codes.append(headquarter)
    regions_by_headquarter = (
        source.regions_for_headquarters(headquarter_codes)
        if headquarter_codes else {}
    )

    results = []
    for orders in orders_by_doc:
        regions = []
        for order in orders:
            headquarter = (headquarters.get(order) or "").strip()
            region = (regions_by_headquarter.get(headquarter) or "").strip()
            if region and region not in regions:
                regions.append(region)
        results.append(regions)
    return results


def resolve_invoice_regions(document, data=None, source=None):
    """Regiones de una factura (lista vacia si no tiene OC/sede/region)."""
    adapter = source or region_source_for(data)
    return resolve_many_invoice_regions([document], adapter)[0]
