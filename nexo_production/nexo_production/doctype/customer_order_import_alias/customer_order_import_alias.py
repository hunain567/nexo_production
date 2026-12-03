import frappe
from frappe import _
from frappe.model.document import Document

from nexo_production.nexo_production.doctype.customer_order_import.extractor import normalize


class CustomerOrderImportAlias(Document):
	def validate(self):
		self.normalized_text = normalize(self.text_in_file)
		if not self.normalized_text:
			frappe.throw(_("Text in File can't be empty."))
		other = frappe.db.get_value(
			"Customer Order Import Alias",
			{
				"alias_for": self.alias_for,
				"normalized_text": self.normalized_text,
				"customer": self.customer or ("is", "not set"),
				"name": ("!=", self.name),
			},
			"link_name",
		)
		if other:
			frappe.throw(
				_("{0} '{1}' already links to {2}.").format(_(self.alias_for), self.text_in_file, other)
			)
