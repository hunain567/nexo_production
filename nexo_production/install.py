import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def after_migrate():
	create_sku_fields()
	link_customer_orders()
	set_default_print_formats()
	create_artwork_types()
	create_routing_fields()


def create_routing_fields():
	"""Operation type and the stores of each step on the lines of a Routing."""
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	from nexo_production.routing import routing_custom_fields

	fields = routing_custom_fields()
	if fields:
		create_custom_fields({"BOM Operation": fields}, update=True)


# the artwork types every PLM starts with; more are added from the Artwork window
ARTWORK_TYPES = ["Chest Logo", "Wordmark", "Sleeve Logo", "Back Logo", "Number", "Name", "Hologram", "Label", "Hang Tag", "Other"]


def create_artwork_types():
	"""The standard types, and every type already used on an Artwork or a PLM, as Artwork Type records."""
	used = set(ARTWORK_TYPES)
	for table in ("tabArtwork", "tabPLM Artwork"):
		used.update(t for (t,) in frappe.db.sql(f"select distinct artwork_type from `{table}` where ifnull(artwork_type, '') != ''"))
	for name in sorted(used, key=lambda t: (t not in ARTWORK_TYPES, ARTWORK_TYPES.index(t) if t in ARTWORK_TYPES else 0, t)):
		if not frappe.db.exists("Artwork Type", name):
			frappe.get_doc({"doctype": "Artwork Type", "artwork_type_name": name}).insert(ignore_permissions=True)


def set_default_print_formats():
	"""The order sheets are what the print button opens, unless another default was chosen."""
	from frappe.custom.doctype.property_setter.property_setter import make_property_setter

	for doctype, print_format in (("PLM", "PLM Order Sheet"), ("Customer Order", "Customer Order Sheet")):
		if frappe.get_meta(doctype).default_print_format or not frappe.db.exists("Print Format", print_format):
			continue
		make_property_setter(doctype, None, "default_print_format", print_format, "Data", for_doctype=True, validate_fields_for_doctype=False)


def create_sku_fields():
	"""Fields that link an Item to the PLM operation it is the SKU of."""
	create_custom_fields(
		{
			"Operation": [
				dict(
					fieldname="sku_code",
					label="SKU Code",
					fieldtype="Data",
					insert_after="workstation",
					description="Prefix of the SKUs made for this operation, e.g. DSG. Left empty, a default is used.",
				),
				dict(
					fieldname="production_warehouse",
					label="Production Warehouse",
					fieldtype="Link",
					options="Warehouse",
					insert_after="sku_code",
					description="Store where this operation's output waits for the next step. Made automatically if empty.",
				),
				dict(
					fieldname="scan_users",
					label="Scan Users",
					fieldtype="Table MultiSelect",
					options="Operation Scan User",
					insert_after="production_warehouse",
					description="Users of this department. On Bundle Scan they can only scan bundles for this operation.",
				),
			],
			"Sales Order": [
				dict(fieldname="customer_order", label="Customer Order", fieldtype="Link", options="Customer Order", insert_after="po_date", read_only=1, in_standard_filter=1),
			],
			"Production Plan": [
				dict(fieldname="customer_order", label="Customer Order", fieldtype="Link", options="Customer Order", insert_after="posting_date", read_only=1, in_standard_filter=1),
			],
			"Stock Entry": [
				dict(fieldname="master_production_tool", label="Master Production Tool", fieldtype="Link", options="Master Production Tool", insert_after="work_order", read_only=1, no_copy=1),
				dict(fieldname="cutting_entry", label="Cutting Entry", fieldtype="Link", options="Cutting Entry", insert_after="master_production_tool", read_only=1, no_copy=1),
				dict(fieldname="bundle", label="Bundle", fieldtype="Link", options="Bundle", insert_after="cutting_entry", read_only=1, no_copy=1, search_index=1),
				dict(fieldname="customer_order", label="Customer Order", fieldtype="Link", options="Customer Order", insert_after="bundle", read_only=1, no_copy=1, search_index=1),
			],
			"Purchase Order": [
				dict(fieldname="customer_order", label="Customer Order", fieldtype="Link", options="Customer Order", insert_after="supplier", read_only=1, no_copy=1, in_standard_filter=1),
			],
			# MRP puts lines of several orders on one Purchase Order: each line keeps its order
			"Purchase Order Item": [
				dict(fieldname="customer_order", label="Customer Order", fieldtype="Link", options="Customer Order", insert_after="item_name", read_only=1, no_copy=1, in_list_view=0),
			],
			"Work Order": [
				dict(fieldname="customer_order", label="Customer Order", fieldtype="Link", options="Customer Order", insert_after="sales_order", read_only=1, in_standard_filter=1),
				dict(fieldname="production_operation", label="Operation", fieldtype="Link", options="Operation", insert_after="customer_order", read_only=1, in_standard_filter=1),
			],
			"BOM": [
				dict(fieldname="style", label="Style", fieldtype="Link", options="Style", insert_after="set_rate_of_sub_assembly_item_based_on_bom", read_only=1, in_standard_filter=1),
				dict(fieldname="plm", label="PLM", fieldtype="Link", options="PLM", insert_after="style", read_only=1, in_standard_filter=1),
			],
			"Item": [
				dict(fieldname="production_sku_section", label="Production SKU", fieldtype="Section Break", insert_after="description", collapsible=1),
				dict(fieldname="sku_key", label="SKU Key", fieldtype="Data", insert_after="production_sku_section", read_only=1, search_index=1, no_copy=1),
				dict(fieldname="production_operation", label="Operation", fieldtype="Link", options="Operation", insert_after="sku_key", read_only=1, in_standard_filter=1),
				dict(fieldname="operation_type", label="Type", fieldtype="Data", insert_after="production_operation", read_only=1),
				dict(fieldname="style", label="Style", fieldtype="Link", options="Style", insert_after="operation_type", read_only=1, in_standard_filter=1),
				dict(fieldname="base_fabric", label="Base Fabric", fieldtype="Link", options="Item", insert_after="style", read_only=1),
				dict(fieldname="garment_part", label="Part", fieldtype="Link", options="Part", insert_after="base_fabric", read_only=1),
				dict(fieldname="fabric_color", label="Fabric Color", fieldtype="Link", options="Color", insert_after="garment_part", read_only=1),
				dict(fieldname="production_sku_column", fieldtype="Column Break", insert_after="fabric_color"),
				dict(fieldname="garment_color", label="Garment Color", fieldtype="Link", options="Color", insert_after="production_sku_column", read_only=1),
				dict(fieldname="colorway", label="Colorway", fieldtype="Data", insert_after="garment_color", read_only=1),
				dict(fieldname="team", label="Team", fieldtype="Link", options="Team", insert_after="colorway", read_only=1),
				dict(fieldname="size", label="Size", fieldtype="Link", options="Size", insert_after="team", read_only=1),
			],
		},
		update=True,
	)


def link_customer_orders():
	"""Stock Entries and subcontracting Purchase Orders made before these fields existed: take the Customer Order
	from their Work Order / Production Plan, so they show under the order's Connections."""
	frappe.db.sql(
		"""update `tabStock Entry` se join `tabWork Order` wo on wo.name = se.work_order
		set se.customer_order = wo.customer_order
		where ifnull(se.customer_order, '') = '' and ifnull(wo.customer_order, '') != ''"""
	)
	frappe.db.sql(
		"""update `tabPurchase Order` po
		join (select poi.parent, max(pp.customer_order) as customer_order
			from `tabPurchase Order Item` poi join `tabProduction Plan` pp on pp.name = poi.production_plan
			where ifnull(pp.customer_order, '') != '' group by poi.parent) x on x.parent = po.name
		set po.customer_order = x.customer_order
		where ifnull(po.customer_order, '') = ''"""
	)
	frappe.db.commit()


def switch_sku_uom_to_pcs():
	"""One-off: SKUs made before the switch from Nos to Pcs. Items with stock entries are left as they are."""
	from nexo_production.nexo_production.doctype.plm.plm import ensure_pcs_uom

	ensure_pcs_uom()
	for name in frappe.get_all("Item", filters={"sku_key": ["is", "set"], "stock_uom": "Nos"}, pluck="name"):
		if frappe.db.exists("Stock Ledger Entry", {"item_code": name}):
			print("skipped, has stock entries:", name)
			continue
		item = frappe.get_doc("Item", name)
		item.stock_uom = "Pcs"
		item.set("uoms", [])
		item.save()
		print("Pcs:", name)
	frappe.db.commit()


def setup_operations():
	"""Give every Operation its SKU code and its store, and print what each one got."""
	from nexo_production.nexo_production.doctype.plm.plm import sku_code
	from nexo_production.production import operation_warehouse, raw_material_warehouse

	create_sku_fields()
	for name in frappe.get_all("Operation", pluck="name", order_by="name"):
		code = sku_code(name)
		frappe.db.set_value("Operation", name, "sku_code", code)
		print(f"{name:<30} {code:<6} {operation_warehouse(name)}")
	frappe.db.commit()
	try:
		print("Raw materials from:", raw_material_warehouse())
	except frappe.ValidationError:
		print("WARNING: set Default Warehouse in Stock Settings (raw materials are issued from it)")
