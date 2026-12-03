import frappe
from frappe import _
from frappe.model.document import Document


class Artwork(Document):
	def validate(self):
		if not self.artwork_name:
			self.artwork_name = " ".join([self.team or _("All Teams"), self.artwork_type or ""]).strip()
