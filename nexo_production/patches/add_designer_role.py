import frappe


def execute():
	"""The Designer field of the Customer Order lists the users who have this role."""
	if not frappe.db.exists("Role", "Designer"):
		frappe.get_doc({"doctype": "Role", "role_name": "Designer", "desk_access": 1}).insert(ignore_permissions=True)
