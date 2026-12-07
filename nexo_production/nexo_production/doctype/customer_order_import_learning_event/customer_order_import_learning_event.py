import frappe
from frappe import _
from frappe.model.document import Document


class CustomerOrderImportLearningEvent(Document):
	"""Written only by the learning service (learning.py), never by a user or a client call; never changed
	after it is written. See learning.py for what each event type means."""

	def before_insert(self):
		if not self.flags.from_learning_service:
			frappe.throw(_("Learning events are written by the system only."), frappe.PermissionError)
		from nexo_production.nexo_production.doctype.customer_order_import import learning

		learning.check_event(self)

	def validate(self):
		if not self.is_new():
			frappe.throw(_("A learning event can't be changed."), frappe.PermissionError)

	def on_trash(self):
		if not self.flags.allow_delete:
			frappe.throw(_("A learning event is part of the learning history and can't be deleted."), frappe.PermissionError)
