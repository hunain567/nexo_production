import frappe
from frappe import _
from frappe.model.document import Document


class Style(Document):
	pass


@frappe.whitelist()
def create_style(style_code, customer, dress_category=None, style_name=None, gender=None, image=None, copy_from=None):
	"""Make a Style from the Add Style window of the Customer Order. With Copy From, the parts, markers,
	accessories, packing and route of that style are taken over. Returns the name of the Style."""
	style_code = (style_code or "").strip()
	if not style_code:
		frappe.throw(_("Enter the Style Code."))
	if frappe.db.exists("Style", style_code):
		frappe.throw(_("Style {0} already exists.").format(style_code))
	if copy_from:
		source = frappe.get_doc("Style", copy_from)
		source.check_permission("read")
		doc = frappe.copy_doc(source)
	else:
		doc = frappe.new_doc("Style")
	doc.update(
		{
			"style_code": style_code,
			"style_name": style_name,
			"customer": customer,
			"dress_category": dress_category,
			"gender": gender,
			"image": image,
			"disabled": 0,
		}
	)
	doc.insert()
	return doc.name
