# -*- coding: utf-8 -*-
# Copyright (c) 2026, Rafael Licett and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class qp_SP_ReceiptLineConsumption(Document):
    def validate(self):
        if self.qty is not None and float(self.qty) <= 0:
            frappe.throw("La cantidad consumida debe ser mayor que cero.")
