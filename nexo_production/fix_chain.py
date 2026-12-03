import inspect

import frappe
from frappe.utils import flt

CO = "CO-2026-00022"
OLD_PP = "MFG-PP-2026-00006"
PLM_NAME = "SUB-JERSEY-01-PLM-0009"


def run():
	from nexo_production.nexo_production.doctype.plm.plm import PLM

	frappe.set_user("Administrator")
	if "update_boms()" not in inspect.getsource(PLM.create_boms):
		print("STOP: create_boms patch is not applied yet")
		return

	pp_status = frappe.db.get_value("Production Plan", OLD_PP, "docstatus")
	wos = frappe.get_all(
		"Work Order",
		filters={"production_plan": OLD_PP, "docstatus": ["<", 2]},
		fields=["name", "docstatus", "material_transferred_for_manufacturing", "produced_qty"],
	)
	print("Current state: old Production Plan docstatus", pp_status, "| open Work Orders", len(wos))

	started = [w.name for w in wos if flt(w.material_transferred_for_manufacturing) or flt(w.produced_qty)]
	if started:
		print("STOP: production already started on", ", ".join(started))
		return
	names = [w.name for w in wos]
	if names and frappe.get_all("Stock Entry", filters={"work_order": ["in", names], "docstatus": 1}, limit=1):
		print("STOP: stock entries exist against these Work Orders")
		return

	try:
		for w in wos:
			doc = frappe.get_doc("Work Order", w.name)
			if doc.docstatus == 1:
				doc.cancel()
			else:
				doc.delete()
		print("Work Orders cancelled:", len(wos))

		if pp_status == 1:
			pp = frappe.get_doc("Production Plan", OLD_PP)
			pp.flags.ignore_links = True
			pp.cancel()
			print("Production Plan cancelled:", OLD_PP)

		plm = frappe.get_doc("PLM", PLM_NAME)
		plm.create_boms()
		plm.reload()
		for prefix in ("PRT-", "CUT-"):
			row = next(r for r in plm.skus if r.item.startswith(prefix))
			print(prefix, "BOM now takes:", [i.item_code for i in frappe.get_doc("BOM", row.bom).items])

		co = frappe.get_doc("Customer Order", CO)
		new_pp = co.create_production_plan()
		frappe.get_doc("Production Plan", new_pp).submit()
		print("New Production Plan submitted:", new_pp)

		co.reload()
		co.create_work_orders()
		rows = frappe.db.sql(
			"""select it.production_operation, count(*) from `tabWork Order` wo
			join `tabItem` it on it.name = wo.production_item
			where wo.production_plan = %s and wo.docstatus < 2 group by it.production_operation""",
			new_pp,
		)
		print("New Work Orders by operation:", rows)
		frappe.db.commit()
		print("DONE")
	except Exception:
		frappe.db.rollback()
		print("ERROR, everything rolled back")
		raise


def check():
	"""Read only: follow one size down the BOM chain and show what the Production Plan used."""
	plm = frappe.get_doc("PLM", PLM_NAME)
	stc = next(r for r in plm.skus if r.operation == "Stitching")
	print("Stitching SKU:", stc.item, "| PLM BOM:", stc.bom, "| Item default BOM:", frappe.db.get_value("Item", stc.item, "default_bom"))
	for i in frappe.get_doc("BOM", stc.bom).items:
		print("   row:", i.item_code, "| row bom_no:", i.bom_no, "| item default BOM:", frappe.db.get_value("Item", i.item_code, "default_bom"))
	for prefix in ("CUT-", "HT-", "PRT-", "DSG-"):
		row = next(r for r in plm.skus if r.item.startswith(prefix))
		boms = frappe.get_all("BOM", filters={"item": row.item, "docstatus": 1}, fields=["name", "is_active", "is_default"])
		print(prefix, row.item, "| PLM BOM:", row.bom, "| all BOMs:", [(b.name, b.is_active, b.is_default) for b in boms])
	print("Plan sub-assemblies:")
	for r in frappe.get_all("Production Plan Sub Assembly Item", filters={"parent": "MFG-PP-2026-00006"},
			fields=["production_item", "bom_no", "parent_item_code"], order_by="idx", limit=8):
		print("   ", r.parent_item_code, "->", r.production_item, "|", r.bom_no)


def check2():
	"""Read only: why Finishing and Packing BOMs were not renewed."""
	from nexo_production.nexo_production.doctype.plm import plm as plm_module

	for code in ("FIN-SUB-JERSEY-01-White-AM", "PCK-SUB-JERSEY-01-White-AM", "SUB-JERSEY-01-White-AM"):
		boms = frappe.get_all("BOM", filters={"item": code, "docstatus": 1}, fields=["name", "is_active", "is_default"])
		print(code, "| BOMs:", [(b.name, b.is_active, b.is_default) for b in boms])
		for b in boms:
			rows = frappe.get_all("BOM Item", filters={"parent": b.name}, fields=["item_code", "bom_no"])
			print("    ", b.name, "rows:", [(r.item_code, r.bom_no) for r in rows if r.bom_no or r.item_code.startswith(("STH", "FIN", "PCK"))])
			print("     stale:", plm_module.stale_child_boms(b.name), "| open WOs:", plm_module.open_work_orders(b.name))
	plm = frappe.get_doc("PLM", PLM_NAME)
	fin = next(r for r in plm.skus if r.item == "FIN-SUB-JERSEY-01-White-AM")
	print("PLM row for FIN:", fin.operation, "| bom:", fin.bom)
