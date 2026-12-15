# Copyright (c) 2025, Rafael Licett and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document

class qp_SP_MasterSetup(Document):

	def validate(self):
		if self.get("documenteme_simulation") and not frappe.session.user == "Administrator":
			frappe.throw(
				"El modo simulador documenteme solo puede activarse por el Administrador."
			)
		self._validate_purchase_order_autofill()

	def _validate_purchase_order_autofill(self):
		if not self.get("purchase_order_autofill"):
			return

		length = self.get("purchase_order_name_length")
		try:
			length = int(length)
		except (TypeError, ValueError):
			length = 0
		if length <= 0:
			frappe.throw(
				"La longitud del nombre de la orden de compra debe ser mayor a cero."
			)

		fill_char = self.get("purchase_order_fill_char")
		if not fill_char or len(str(fill_char)) != 1:
			frappe.throw(
				"El caracter de relleno de la orden de compra debe ser un solo caracter."
			)
