# Copyright (c) 2026, Rafael Licett and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document

from qp_supplier_front.uses_cases.collection_invoices.naming import (
    build_collection_account_name,
    normalize_invoice_number,
)


class qp_SP_CollectionAccounts(Document):
    def autoname(self):
        supplier_id = (self.get("supplier_id") or "").strip()
        tax_id = ""
        if supplier_id:
            tax_id = frappe.db.get_value("Supplier", supplier_id, "tax_id") or ""
        nit = (tax_id or "").strip() or supplier_id
        self.name = build_collection_account_name(
            nit, self.get("nvfac_nume")
        )

    def validate(self):
        if not self.is_new():
            return
        self.nvfac_nume = normalize_invoice_number(self.get("nvfac_nume"))
        if not self.nvfac_nume:
            frappe.throw("El número de factura es obligatorio.")
