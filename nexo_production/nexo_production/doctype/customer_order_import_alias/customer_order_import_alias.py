import frappe
from frappe import _
from frappe.model.document import Document

from nexo_production.nexo_production.doctype.customer_order_import.extractor import normalize

# Set by the system only (learning.py and the import): a user never sets them on the form.
SYSTEM_FIELDS = ("source", "confirmed_by", "confirmed_on", "source_import", "confidence", "times_confirmed",
	"usage_count", "last_used_on", "replaces", "replaced_by")
# What the mapping is: changed only through Correct on the Import Learning page, which keeps the old one.
MAPPING_FIELDS = ("alias_for", "text_in_file", "link_name", "customer")


class CustomerOrderImportAlias(Document):
	"""An approved mapping of a text in customers' files to a record (see learning.py). Saved by the import
	from a user's decision, or entered here by hand. Once saved, what it links is changed only through
	Correct on the Import Learning page, which keeps the old alias and its history."""

	def validate(self):
		from nexo_production.nexo_production.doctype.customer_order_import import learning

		self.normalized_text = normalize(self.text_in_file)
		if not self.normalized_text:
			frappe.throw(_("Text in File can't be empty."))
		from_learning = bool(self.flags.from_learning)
		if self.is_new() and not from_learning:
			# Entered here: approved by the user who enters it; the learning fields start empty.
			self.source = "Entered by Hand"
			self.confirmed_by = frappe.session.user
			self.confirmed_on = frappe.utils.now_datetime()
			for field in ("source_import", "replaces", "replaced_by", "last_used_on"):
				self.set(field, None)
			self.times_confirmed = 0
			self.usage_count = 0
		elif self.is_new() and not self.confirmed_by:
			self.confirmed_by = frappe.session.user
			self.confirmed_on = frappe.utils.now_datetime()
		elif not self.is_new() and not from_learning:
			self.check_form_change()
		if learning.has_learning_fields():
			self.confidence = learning.classify(self.source, self.times_confirmed)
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

	def check_form_change(self):
		"""A change made on the form: disabling is allowed; enabling needs a manager; what the mapping links
		and the fields the system keeps can't be changed here."""
		from nexo_production.nexo_production.doctype.customer_order_import import learning

		before = self.get_doc_before_save()
		if not before:
			return
		changed = [f for f in MAPPING_FIELDS if (before.get(f) or None) != (self.get(f) or None)]
		if changed:
			frappe.throw(
				_("What an alias links can't be changed here. Use Correct on the Import Learning page: the old alias is kept with its history."),
				frappe.PermissionError,
			)
		for field in SYSTEM_FIELDS:
			if self.meta.has_field(field) and str(before.get(field) or "") != str(self.get(field) or ""):
				self.set(field, before.get(field))  # set by the system only; the form's value is ignored
		if before.status != "Approved" and self.status == "Approved":
			if not learning.is_manager():
				frappe.throw(_("Only a Sales Manager or System Manager can enable an alias again."), frappe.PermissionError)
			if before.get("replaced_by"):
				frappe.throw(_("This alias was replaced by {0}.").format(before.replaced_by))

	def after_insert(self):
		if self.flags.from_learning:
			return
		from nexo_production.nexo_production.doctype.customer_order_import import learning

		learning.record("Mapping Entered by Hand", "Alias Form", mapping_type=self.alias_for, customer=self.customer,
			text=self.text_in_file, chosen=self.link_name, link_doctype=self.alias_for, record_name=self.link_name,
			alias=self.name, key=(self.name,))

	def on_update(self):
		if self.flags.from_learning or self.flags.in_insert:
			return
		before = self.get_doc_before_save()
		if not before or before.status == self.status:
			return
		from nexo_production.nexo_production.doctype.customer_order_import import learning

		event = "Mapping Enabled" if self.status == "Approved" else "Mapping Disabled"
		learning.record(event, "Alias Form", mapping_type=self.alias_for, customer=self.customer, text=self.text_in_file,
			suggested=None if event == "Mapping Enabled" else self.link_name, chosen=self.link_name if event == "Mapping Enabled" else None,
			link_doctype=self.alias_for, record_name=self.link_name, alias=self.name, key=(self.name, str(before.modified)))

	def on_trash(self):
		if frappe.db.exists("Customer Order Import Learning Event", {"alias": self.name}):
			frappe.throw(
				_("Alias {0} has a learning history. Disable it instead of deleting it.").format(self.name), frappe.PermissionError
			)
