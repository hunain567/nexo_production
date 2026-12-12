"""ERPNext Routing as the order of the production operations, with the stores of each step on its lines."""

import frappe

# fields kept on each Routing line (BOM Operation); a site that already has such a field under one of
# these labels keeps using its own field
FIELDS = {
	"operation_type": ["Operation Type", "Type"],
	"source_warehouse": ["Source Warehouse"],
	"wip_warehouse": ["WIP Warehouse", "Wip Warehouse", "Work In Progress Warehouse"],
	"fg_warehouse": ["Finished Goods Warehouse", "Finish Good Warehouse", "Finished Good Warehouse", "Target Warehouse"],
}


def routing_field(key):
	"""The fieldname on BOM Operation that holds this value, or None when there is none."""
	meta = frappe.get_meta("BOM Operation")
	if meta.has_field(key):
		return key
	labels = {label.lower() for label in FIELDS[key]}
	for df in meta.fields:
		if (df.label or "").strip().lower() in labels and df.fieldtype in ("Link", "Select", "Data"):
			return df.fieldname


def routing_rows(routing):
	"""The lines of a Routing in order: operation, In House / Outsourced, and the stores."""
	if not routing:
		return []
	fields = {key: routing_field(key) for key in FIELDS}
	rows = frappe.get_all(
		"BOM Operation",
		filters={"parent": routing, "parenttype": "Routing"},
		fields=["operation", *[f for f in fields.values() if f]],
		order_by="idx asc",
	)
	out = []
	for r in rows:
		row = frappe._dict(operation=r.operation)
		for key, field in fields.items():
			row[key] = r.get(field) if field else None
		row.operation_type = row.operation_type if row.operation_type in ("In House", "Outsourced") else "In House"
		out.append(row)
	return out


def routings():
	return frappe.get_all("Routing", filters={"disabled": 0}, pluck="name", order_by="creation asc")


def routing_custom_fields():
	"""Fields to add to BOM Operation for the stores of each step, only those the site has none of."""
	wanted = {
		"operation_type": dict(label="Operation Type", fieldtype="Select", options="In House\nOutsourced", default="In House"),
		"source_warehouse": dict(label="Source Warehouse", fieldtype="Link", options="Warehouse",
			description="Raw materials and fabric of this step come from here."),
		"wip_warehouse": dict(label="WIP Warehouse", fieldtype="Link", options="Warehouse"),
		"fg_warehouse": dict(label="Finished Goods Warehouse", fieldtype="Link", options="Warehouse",
			description="The output of this step waits here for the next step."),
	}
	fields = []
	for key, df in wanted.items():
		if routing_field(key) and routing_field(key) != key:
			continue
		fields.append(dict(fieldname=key, insert_after=(fields[-1]["fieldname"] if fields else "production_section"), **df))
	if not fields:
		return []
	section = dict(fieldname="production_section", label="Production", fieldtype="Section Break", insert_after="workstation")
	return [section, *fields]


def sku_of(item_code):
	"""The PLM SKU an item stands for: itself, or for a finished item the last SKU it is made from."""
	if frappe.db.exists("PLM SKU", {"item": item_code}):
		return item_code
	return frappe.db.get_value("PLM Finished Item", {"item": item_code}, "source_item", order_by="modified desc") or item_code


def plm_operation(item_code):
	"""The PLM operation line an item is the SKU of, with its stores."""
	sku = frappe.db.get_value("PLM SKU", {"item": sku_of(item_code)}, ["parent", "operation"], as_dict=True, order_by="modified desc")
	if not sku:
		return None
	return frappe.db.get_value(
		"PLM Operation",
		{"parent": sku.parent, "parenttype": "PLM", "operation": sku.operation},
		["operation", "operation_type", "source_warehouse", "wip_warehouse", "fg_warehouse"],
		as_dict=True,
	)


def cutting_operation(plm):
	"""The PLM's first operation from Cutting on, with its stores."""
	rows = frappe.get_all(
		"PLM Operation",
		filters={"parent": plm, "parenttype": "PLM"},
		fields=["operation", "source_warehouse", "wip_warehouse", "fg_warehouse"],
		order_by="idx asc",
	)
	return next((r for r in rows if "cut" in (r.operation or "").lower()), None)
