from frappe.model.document import Document

from nexo_production.sizes import size_rank


class Size(Document):
	def validate(self):
		# a new size takes its natural place (XS before S, 36 before 38) unless a Sort Order is entered
		if not self.sort_order:
			self.sort_order = size_rank(self.size_name or self.name)
