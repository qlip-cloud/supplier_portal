# -*- coding: utf-8 -*-
import frappe
from frappe.model.document import Document


class qp_SP_Region(Document):

    def validate(self):
        self._validate_required_fields()
        self._validate_unique_managers()

    def _validate_required_fields(self):
        if self.code:
            self.code = self.code.strip()
        if self.region_name:
            self.region_name = self.region_name.strip()
        if not self.code:
            frappe.throw("El código de la región es obligatorio.")
        if not self.region_name:
            frappe.throw("El nombre de la región es obligatorio.")

    def _validate_unique_managers(self):
        seen = set()
        for row in (self.managers or []):
            user = (row.user or "").strip()
            if not user:
                continue
            if user in seen:
                frappe.throw(
                    "El usuario {} está repetido en la región.".format(user)
                )
            seen.add(user)
