import frappe
from frappe import _
from frappe.model.document import Document

from nexo_production.nexo_production.doctype.customer_order_import.extractor import normalize


class CustomerOrderImportAlias(Document):
	def validate(self):
		self.normalized_text = normalize(self.text_in_file)
		if not self.normalized_text:
			frappe.throw(_("Text in File can't be empty."))
		if self.is_new() and not self.confirmed_by:
			# An alias entered here is approved by the user who enters it.
			self.confirmed_by = frappe.session.user
			self.confirmed_on = frappe.utils.now_datetime()
		if (self.status or "Approved") != "Approved":
			return  # a Disabled alias is kept for its history and never used
		# One approved alias per text: a second one that links elsewhere is refused, never overwritten.
		# This customer's alias and a general one may differ: the customer's is used for its files.
		other = frappe.db.get_value(
			"Customer Order Import Alias",
			{
				"alias_for": self.alias_for,
				"normalized_text": self.normalized_text,
				"customer": self.customer or ("is", "not set"),
				"status": "Approved",
				"name": ("!=", self.name),
			},
			["name", "link_name"],
			as_dict=True,
		)
		if other:
			frappe.throw(
				_("{0} '{1}' already links to {2} in the approved alias {3}. Disable or correct that alias first.").format(
					_(self.alias_for), self.text_in_file, other.link_name, other.name
				)
			)
