import frappe
from frappe import _
from frappe.model.document import Document


class SizeType(Document):
	def validate(self):
		seen = {}
		for row in self.sizes:
			if row.size in seen:
				frappe.throw(_("Row #{0}: Size {1} is already in row #{2}.").format(row.idx, row.size, seen[row.size]))
			seen[row.size] = row.idx
