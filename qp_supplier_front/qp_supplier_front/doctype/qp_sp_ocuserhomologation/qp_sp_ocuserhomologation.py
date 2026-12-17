# Copyright (c) 2026, Rafael Licett and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class qp_SP_OCUserHomologation(Document):

    def validate(self):
        if self.user_id:
            self.user_id = self.user_id.strip()
