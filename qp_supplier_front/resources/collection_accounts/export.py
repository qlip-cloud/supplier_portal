# -*- coding: utf-8 -*-
"""
export.py (collection_accounts) - infraestructura
=================================================
Descarga en Excel de las facturas visibles en la vista de collection.

- Aplica los mismos filtros normalizados que el listado (`normalize_filters`)
  y fuerza qp_sync_flow="COLLECTION" en servidor.
- Exporta TODAS las filas que cumplen los filtros, no solo la pagina visible.
- Resuelve nombre de proveedor, OC y recepciones con los adaptadores reales o
  de memoria segun `runtime.resolve()`.
- Collection no maneja arrived_final: no pide confirmacion ni agrega la
  columna "Procesada en qlip".
"""
import json

import frappe

from qp_supplier_front.resources.collection_accounts import (
    _collection_invoice_base as base,
)
from qp_supplier_front.resources.collection_accounts import runtime
from qp_supplier_front.resources.response import handler as response
from qp_supplier_front.services.collection_export import (
    build_filename,
    build_workbook_bytes,
    collect_export_rows,
)
from qp_supplier_front.services.flow_config import get_sync_backend
from qp_supplier_front.uses_cases.collection_invoices.filters import (
    normalize_filters,
)


def _parse_filters(raw):
    if raw is None or raw == "":
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except Exception:
            raise ValueError("Filtros invalidos")
        if not isinstance(parsed, dict):
            raise ValueError("Filtros invalidos")
        return parsed
    raise ValueError("Filtros invalidos")


@frappe.whitelist()
def export_excel(filters="{}", supplier_id=None):
    try:
        data = runtime.resolve().get("data")
        clean_filters = normalize_filters(
            _parse_filters(filters),
            supplier_ids_for_name=lambda term: base.resolve_supplier_ids_by_name(
                term, data=data
            ),
            supplier_id=supplier_id or None,
        )
        rows = collect_export_rows(
            clean_filters,
            data=data,
            backend=get_sync_backend(),
        )
        content = build_workbook_bytes(rows)
        frappe.local.response.filename = build_filename()
        frappe.local.response.filecontent = content
        frappe.local.response.type = "download"
    except ValueError as error:
        response(400, str(error))
    except Exception as error:
        response(500, "Error al exportar las facturas: {}".format(str(error)))
