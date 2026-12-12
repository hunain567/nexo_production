import frappe


def execute():
	"""The app's own Route gives way to ERPNext's Routing: every Route is copied to a Routing of the same
	name, with its operations, In House / Outsourced and each operation's store; then Route is removed.
	PLMs and Styles keep their value, it now names the Routing."""
	if not frappe.db.table_exists("Route"):
		return
	from nexo_production.install import create_routing_fields
	from nexo_production.routing import routing_field

	create_routing_fields()
	frappe.clear_cache(doctype="BOM Operation")
	type_field, fg_field = routing_field("operation_type"), routing_field("fg_warehouse")
	for route in frappe.get_all("Route", fields=["name", "disabled"], order_by="creation asc"):
		if frappe.db.exists("Routing", route.name):
			continue
		lines = []
		for r in frappe.get_all(
			"Route Operation", filters={"parent": route.name, "parenttype": "Route"}, fields=["operation", "operation_type"], order_by="idx asc"
		):
			line = {"operation": r.operation, "time_in_mins": 0}
			if type_field:
				line[type_field] = r.operation_type or "In House"
			store = frappe.db.get_value("Operation", r.operation, "production_warehouse") if frappe.db.has_column("Operation", "production_warehouse") else None
			if fg_field and store:
				line[fg_field] = store
			lines.append(line)
		doc = frappe.get_doc({"doctype": "Routing", "routing_name": route.name, "disabled": route.disabled, "operations": lines})
		doc.flags.ignore_mandatory = True
		doc.insert(ignore_permissions=True)
	for doctype in ("Route Operation", "Route"):
		if frappe.db.exists("DocType", doctype):
			frappe.delete_doc("DocType", doctype, force=True, ignore_permissions=True)
