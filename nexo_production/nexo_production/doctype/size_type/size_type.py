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


@frappe.whitelist()
def add_size(size, size_type=None):
	"""Make a Size if it is not there yet, and put it in the Size Type. Returns the name of the Size."""
	size = (size or "").strip()
	if not size:
		frappe.throw(_("Enter the Size."))
	existing = frappe.db.get_value("Size", {"size_name": size}, ["name", "disabled"], as_dict=True)
	if existing and existing.disabled:
		frappe.throw(_("Size {0} is disabled.").format(existing.name))
	if existing:
		name = existing.name
	else:
		# after the sizes already there
		last = frappe.db.get_value("Size", {}, "sort_order", order_by="sort_order desc")
		name = frappe.get_doc({"doctype": "Size", "size_name": size, "sort_order": last or 0}).insert().name

	if size_type:
		doc = frappe.get_doc("Size Type", size_type)
		if name not in [row.size for row in doc.sizes]:
			doc.append("sizes", {"size": name})
			doc.save()
	return name
