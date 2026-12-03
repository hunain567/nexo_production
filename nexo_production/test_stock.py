import math

import frappe

PP = "MFG-PP-2026-00008"


def run():
	"""Test only: receive at zero rate whatever this plan still lacks, into the stores its Work Orders use."""
	from nexo_production.production_demands import requirements

	frappe.set_user("Administrator")
	se = frappe.new_doc("Stock Entry")
	se.stock_entry_type = "Material Receipt"
	se.company = frappe.db.get_value("Production Plan", PP, "company")
	se.remarks = "Test stock for " + PP
	for r in requirements(PP):
		short = round(r.needed - max(r.stock, 0), 3)
		if short <= 0 or not r.source_exists:
			print("skip", r.item_code, "| needed", r.needed, "| in stock", r.stock, "| store", r.source)
			continue
		if frappe.get_cached_value("UOM", r.uom, "must_be_whole_number"):
			short = math.ceil(short)
		se.append(
			"items",
			{"item_code": r.item_code, "qty": short, "uom": r.uom, "t_warehouse": r.source,
			 "basic_rate": 0, "allow_zero_valuation_rate": 1},
		)
		print("receive", r.item_code, short, r.uom, "->", r.source)
	if not se.items:
		print("Nothing to receive")
		return
	se.insert(ignore_permissions=True)
	se.submit()
	frappe.db.commit()
	print("Material Receipt:", se.name)
