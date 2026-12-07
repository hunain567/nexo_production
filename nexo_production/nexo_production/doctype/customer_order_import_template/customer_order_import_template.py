from frappe.model.document import Document


class CustomerOrderImportTemplate(Document):
	"""A customer's way of writing its files: column mappings, the worksheets to leave out, the date order.
	A change saved here by a user is recorded as learning events (see learning.py); the import records its
	own changes (Save as Template, a Customer Order made) with the import they came from."""

	def on_update(self):
		if self.flags.from_learning:
			return
		from nexo_production.nexo_production.doctype.customer_order_import import learning

		before = self.get_doc_before_save()
		learning.record_template_changes(self, learning.template_snapshot(before) if before else None, "Template Form")
