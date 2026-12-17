import frappe


def execute():
	"""The PLM Material Requirement (BOM) print was taken out of the app."""
	if frappe.db.exists("Print Format", "PLM Material Requirement"):
		frappe.delete_doc("Print Format", "PLM Material Requirement", ignore_permissions=True, force=True)
