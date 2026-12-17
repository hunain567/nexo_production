import frappe
from frappe.model.document import Document


class PendingStockEntry(Document):
	"""Production booked by a department whose Manufacture Stock Entry could not be made yet (the input is not
	in its store, no Work Order yet...). The booking stands; the entry is made as soon as it can be."""

	@frappe.whitelist()
	def post_now(self):
		frappe.only_for(("Manufacturing Manager", "System Manager"))
		from nexo_production.production import post_pending

		post_pending(names=[self.name])
		self.reload()
		return self.status
