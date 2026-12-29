# -*- coding: utf-8 -*-
"""
reference_source.py (infrastructure - reference data adapter)
=============================================================
Adaptador de referencias de compras para el flujo documenteme: Purchase Order
y Purchase Receipt (+ sus child tables) son consultados a traves de este
contrato, no con doctype hardcodeado en los servicios.

Dos implementaciones:
  - RealReferenceSource: lee frappe (modo real). Replica exactamente las
    consultas que hacia services/enrich_document_detail para no cambiar el
    comportamiento real.
  - MemoryReferenceSource (en simulation/reference_source.py): lee el
    MemoryStore de la sesion (modo simulador).

La vista (services/enrich_document_detail) recibe el adaptador por inyeccion;
si no se inyecta, se resuelve desde el facade de datos (data.references) o se
usa la implementacion real por defecto.
"""


def _frappe():
    import frappe
    return frappe


class RealReferenceSource(object):
    """Referencias de compras (Purchase Order / Purchase Receipt) sobre frappe."""

    def po_exists(self, purchase_order):
        frappe = _frappe()
        if not purchase_order:
            return False
        return bool(frappe.db.exists("Purchase Order", purchase_order))

    def po_items(self, purchase_order):
        frappe = _frappe()
        if not purchase_order:
            return []
        return frappe.get_all(
            "Purchase Order Item",
            filters={
                "parent": purchase_order,
                "parenttype": "Purchase Order",
            },
            fields=["item_code", "uom", "qty", "qp_unit_cost", "qp_extd_cost"],
        )

    def po_headquarters(self, purchase_orders):
        """Sede (qp_headquarter) de cada OC: {oc: codigo_sede}."""
        frappe = _frappe()
        orders = [order for order in (purchase_orders or []) if order]
        if not orders:
            return {}
        rows = frappe.get_all(
            "Purchase Order",
            filters={"name": ["in", orders]},
            fields=["name", "qp_headquarter"],
        ) or []
        return dict(
            (row.get("name"), (row.get("qp_headquarter") or "").strip())
            for row in rows if row.get("name")
        )

    def headquarter_titles(self, codes):
        """Nombre (title) de cada sede: {codigo_sede: titulo}."""
        frappe = _frappe()
        wanted = [code for code in (codes or []) if code]
        if not wanted:
            return {}
        rows = frappe.get_all(
            "qp_md_headquarter",
            filters={"code": ["in", wanted]},
            fields=["code", "title"],
        ) or []
        return dict(
            (row.get("code"), (row.get("title") or "").strip())
            for row in rows if row.get("code")
        )

    def po_items_many(self, purchase_orders):
        """Items de varias OC en una sola consulta: {oc: [items]}."""
        frappe = _frappe()
        orders = [order for order in (purchase_orders or []) if order]
        grouped = {}
        if not orders:
            return grouped
        items = frappe.get_all(
            "Purchase Order Item",
            filters={
                "parent": ["in", orders],
                "parenttype": "Purchase Order",
            },
            fields=["parent", "item_code", "uom", "qty", "qp_unit_cost",
                    "qp_extd_cost"],
        ) or []
        for item in items:
            grouped.setdefault(item.get("parent"), []).append(item)
        return grouped

    def po_belongs_to_supplier_many(self, purchase_orders, tax_id):
        """OC (de la lista) que existen y pertenecen al proveedor, en 1 consulta."""
        frappe = _frappe()
        orders = [order for order in (purchase_orders or []) if order]
        if not orders:
            return []
        supplier = self.supplier_by_tax_id(tax_id)
        if not supplier:
            return []
        return frappe.get_all(
            "Purchase Order",
            filters={"name": ["in", orders], "supplier": supplier},
            pluck="name",
        ) or []

    def po_belongs_to_supplier(self, purchase_order, tax_id):
        """True si la OC existe y pertenece al proveedor de la factura (tax_id).

        Los Purchase Order se nombran con order_confirmation_no y el numero
        puede repetirse entre proveedores; por eso la existencia por numero no
        basta. Espejo de la validacion de aprobacion
        (resources/documenteme/_approve_base.po_supplier_match) para que el
        front no muestre la OC de otro proveedor.
        """
        frappe = _frappe()
        if not purchase_order:
            return False
        supplier = self.supplier_by_tax_id(tax_id)
        if not supplier:
            return False
        return bool(frappe.db.exists(
            "Purchase Order",
            {"name": purchase_order, "supplier": supplier},
        ))

    def receipts_for(self, purchase_order, qp_invoice=None):
        """Recibos de una OC; si qp_invoice se indica, solo los asignados a esa
        factura (consumidos con nvfac_nume = qp_invoice)."""
        frappe = _frappe()
        if not purchase_order:
            return []
        filters = {"qp_supplier_oc": purchase_order}
        if qp_invoice is not None:
            filters["qp_invoice"] = qp_invoice
        return frappe.get_all(
            "Purchase Receipt",
            filters=filters,
            fields=["name", "supplier_delivery_note", "posting_date", "total"],
        )

    def receipts_for_many(self, purchase_orders, qp_invoice=None):
        """Recibos de varias OC en una sola consulta, anotando su OC."""
        frappe = _frappe()
        orders = [order for order in (purchase_orders or []) if order]
        if not orders:
            return []
        filters = {"qp_supplier_oc": ["in", orders]}
        if qp_invoice is not None:
            filters["qp_invoice"] = qp_invoice
        receipts = frappe.get_all(
            "Purchase Receipt",
            filters=filters,
            fields=["name", "supplier_delivery_note", "posting_date", "total",
                    "qp_supplier_oc"],
        ) or []
        for receipt in receipts:
            receipt["oc"] = receipt.get("qp_supplier_oc")
        return receipts

    def receipt_bank_for(self, purchase_order):
        from qp_supplier_front.infrastructure.adapters import (
            documenteme_http_adapter,
        )

        return documenteme_http_adapter.get_receipt_bank(purchase_order)

    def bank_for_invoice(self, purchase_order, invoice_number):
        """Banco visible para la seleccion manual de una factura (nuevo flujo)."""
        from qp_supplier_front.infrastructure.adapters.receipt_claim_adapter import (
            get_bank_for_invoice,
        )

        return get_bank_for_invoice(purchase_order, invoice_number)

    def bank_for_invoice_many(self, purchase_orders, invoice_number):
        """Banco visible de varias OC en una sola consulta."""
        from qp_supplier_front.infrastructure.adapters.receipt_claim_adapter import (
            get_bank_for_orders,
        )

        return get_bank_for_orders(purchase_orders, invoice_number)

    def has_claimed_receipts(self, invoice_number):
        from qp_supplier_front.infrastructure.adapters.receipt_claim_adapter import (
            has_claimed_receipts as _real_has_claims,
        )

        return _real_has_claims(invoice_number)

    def receipt_items_for(self, receipt_names):
        frappe = _frappe()
        if not receipt_names:
            return []
        return frappe.get_all(
            "Purchase Receipt Item",
            filters={
                "parent": ["in", receipt_names],
                "parenttype": "Purchase Receipt",
            },
            fields=["name", "parent", "item_code", "uom", "qty", "rate",
                    "amount", "idx"],
            order_by="parent, idx",
        )

    def supplier_by_tax_id(self, tax_id):
        """Resuelve el proveedor (Supplier) por su tax_id (NIT de la factura)."""
        from qp_supplier_front.infrastructure.adapters.item_homologation_adapter import (
            resolve_supplier,
        )

        return resolve_supplier(tax_id)

    def registered_suppliers(self, tax_ids):
        """NITs (tax_id) que tienen un Supplier registrado, en 1 consulta."""
        frappe = _frappe()
        ids = []
        for tax_id in (tax_ids or []):
            if tax_id and tax_id not in ids:
                ids.append(tax_id)
        if not ids:
            return set()
        values = frappe.get_all(
            "Supplier",
            filters={"tax_id": ["in", ids]},
            pluck="tax_id",
        ) or []
        return set(value for value in values if value)

    def homologation_map(self, supplier):
        """Mapa {supplier_item_code: bc_item_code} activo del proveedor."""
        from qp_supplier_front.infrastructure.adapters.item_homologation_adapter import (
            get_homologation_map,
        )

        return get_homologation_map(supplier)