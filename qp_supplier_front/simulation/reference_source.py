# -*- coding: utf-8 -*-
"""
reference_source.py (documenteme simulation)
============================================
Implementacion in-memory del contrato de referencias de compras (
infrastructure/adapters/reference_source.RealReferenceSource) sobre el
MemoryStore de la sesion.

Reemplaza el doctype hardcodeado por el adaptador que inyecta la vista en modo
simulador: Purchase Order / Purchase Receipt (+ child tables) se leen de las
tablas en memoria (qp_SP_PurchaseOrder / qp_SP_PurchaseReceipt /
qp_SP_PurchaseOrderItem / qp_SP_PurchaseReceiptItem) sembradas por los seeds.
"""

from qp_supplier_front.simulation import references_memory


class MemoryReferenceSource(object):

    def __init__(self, store):
        self._store = store

    def po_exists(self, purchase_order):
        return references_memory.memory_po_exists(self._store, purchase_order)

    def po_belongs_to_supplier(self, purchase_order, tax_id):
        return references_memory.memory_po_belongs_to_supplier(
            self._store, purchase_order, tax_id)

    def po_items(self, purchase_order):
        store = self._store
        if not purchase_order:
            return []
        return store.query(
            "qp_SP_PurchaseOrderItem",
            filters={
                "parent": purchase_order,
                "parenttype": "Purchase Order",
            },
            fields=["item_code", "uom", "qty", "qp_unit_cost", "qp_extd_cost"],
        )

    def po_headquarters(self, purchase_orders):
        store = self._store
        orders = [order for order in (purchase_orders or []) if order]
        if not orders:
            return {}
        rows = store.query(
            "qp_SP_PurchaseOrder",
            filters={"name": ["in", orders]},
            fields=["name", "qp_headquarter"],
        ) or []
        return dict(
            (row.get("name"), (row.get("qp_headquarter") or "").strip())
            for row in rows if row.get("name")
        )

    def headquarter_titles(self, codes):
        store = self._store
        wanted = [code for code in (codes or []) if code]
        if not wanted:
            return {}
        rows = store.query(
            "qp_md_headquarter",
            filters={"code": ["in", wanted]},
            fields=["code", "title"],
        ) or []
        return dict(
            (row.get("code"), (row.get("title") or "").strip())
            for row in rows if row.get("code")
        )

    def po_items_many(self, purchase_orders):
        store = self._store
        orders = [order for order in (purchase_orders or []) if order]
        grouped = {}
        if not orders:
            return grouped
        items = store.query(
            "qp_SP_PurchaseOrderItem",
            filters={
                "parent": ["in", orders],
                "parenttype": "Purchase Order",
            },
            fields=["parent", "item_code", "uom", "qty", "qp_unit_cost",
                    "qp_extd_cost"],
        )
        for item in items:
            grouped.setdefault(item.get("parent"), []).append(item)
        return grouped

    def po_belongs_to_supplier_many(self, purchase_orders, tax_id):
        return [
            order for order in (purchase_orders or [])
            if references_memory.memory_po_belongs_to_supplier(
                self._store, order, tax_id)
        ]

    def receipts_for(self, purchase_order, qp_invoice=None):
        store = self._store
        if not purchase_order:
            return []
        filters = {"qp_supplier_oc": purchase_order}
        if qp_invoice is not None:
            filters["qp_invoice"] = qp_invoice
        return store.query(
            "qp_SP_PurchaseReceipt",
            filters=filters,
            fields=["name", "supplier_delivery_note", "posting_date", "total"],
        )

    def receipts_for_many(self, purchase_orders, qp_invoice=None):
        store = self._store
        orders = [order for order in (purchase_orders or []) if order]
        if not orders:
            return []
        filters = {"qp_supplier_oc": ["in", orders]}
        if qp_invoice is not None:
            filters["qp_invoice"] = qp_invoice
        receipts = store.query(
            "qp_SP_PurchaseReceipt",
            filters=filters,
            fields=["name", "supplier_delivery_note", "posting_date", "total",
                    "qp_supplier_oc"],
        )
        for receipt in receipts:
            receipt["oc"] = receipt.get("qp_supplier_oc")
        return receipts

    def receipt_bank_for(self, purchase_order):
        return references_memory.memory_get_receipt_bank(
            self._store, purchase_order)

    def bank_for_invoice(self, purchase_order, invoice_number):
        return references_memory.memory_get_receipt_bank_for_invoice(
            self._store, purchase_order, invoice_number)

    def bank_for_invoice_many(self, purchase_orders, invoice_number):
        rows = []
        for order in (purchase_orders or []):
            for row in references_memory.memory_get_receipt_bank_for_invoice(
                    self._store, order, invoice_number):
                row["oc"] = order
                rows.append(row)
        return rows

    def has_claimed_receipts(self, invoice_number):
        return references_memory.memory_has_claimed_receipts(
            self._store, invoice_number)

    def receipt_items_for(self, receipt_names):
        store = self._store
        if not receipt_names:
            return []
        return store.query(
            "qp_SP_PurchaseReceiptItem",
            filters={
                "parent": ["in", receipt_names],
                "parenttype": "Purchase Receipt",
            },
            fields=["name", "parent", "item_code", "uom", "qty", "rate",
                    "amount", "idx"],
            order_by="parent, idx",
        )

    def supplier_by_tax_id(self, tax_id):
        return references_memory.memory_get_supplier_by_tax_id(
            self._store, tax_id)

    def registered_suppliers(self, tax_ids):
        """NITs (tax_id) con Supplier registrado en el store, en 1 consulta."""
        store = self._store
        ids = []
        for tax_id in (tax_ids or []):
            if tax_id and tax_id not in ids:
                ids.append(tax_id)
        if not ids:
            return set()
        values = store.query(
            "qp_SP_Supplier",
            filters={"tax_id": ["in", ids]},
            pluck="tax_id",
        ) or []
        return set(value for value in values if value)

    def homologation_map(self, supplier):
        return references_memory.memory_get_homologation_map(
            self._store, supplier)