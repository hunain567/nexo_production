import json

import frappe
from frappe import _
from frappe.utils import flt, today


def requirements(production_plan):
	"""Raw material, accessories and packing needed by the Work Orders of a Production Plan,
	with stock and what is already requested. Production SKUs (our own sub-assemblies) are skipped."""
	rows = frappe.db.sql(
		"""
		select woi.item_code, max(woi.item_name) item_name, max(woi.stock_uom) uom,
			max(it.item_group) item_group, max(woi.source_warehouse) source,
			max(wo.wip_warehouse) target, sum(woi.required_qty) needed
		from `tabWork Order Item` woi
		join `tabWork Order` wo on wo.name = woi.parent
		left join `tabItem` it on it.name = woi.item_code
		where wo.production_plan = %s and wo.docstatus < 2
		group by woi.item_code
		order by max(it.item_group), woi.item_code
		""",
		production_plan,
		as_dict=True,
	)
	requested = {}
	for r in frappe.db.sql(
		"""
		select mri.item_code, mr.material_request_type kind, sum(mri.qty) qty
		from `tabMaterial Request Item` mri
		join `tabMaterial Request` mr on mr.name = mri.parent
		where mri.production_plan = %s and mr.docstatus < 2
		group by mri.item_code, mr.material_request_type
		""",
		production_plan,
		as_dict=True,
	):
		requested[(r.item_code, r.kind)] = flt(r.qty)
	# bought straight from the PLM (Create Purchase Order), not through a request of this plan
	customer_order = frappe.db.get_value("Production Plan", production_plan, "customer_order")
	if customer_order:
		for r in frappe.db.sql(
			"""
			select poi.item_code, sum(poi.stock_qty) qty
			from `tabPurchase Order Item` poi join `tabPurchase Order` po on po.name = poi.parent
			where coalesce(nullif(poi.customer_order, ''), po.customer_order) = %s and po.docstatus < 2
				and ifnull(poi.material_request, '') = ''
			group by poi.item_code
			""",
			customer_order,
			as_dict=True,
		):
			key = (r.item_code, "Purchase")
			requested[key] = requested.get(key, 0) + flt(r.qty)

	result = []
	for r in rows:
		if frappe.db.get_value("Item", r.item_code, "production_operation"):
			continue
		stock = 0
		if r.source:
			stock = flt(frappe.db.get_value("Bin", {"item_code": r.item_code, "warehouse": r.source}, "actual_qty"))
		needed = flt(r.needed)
		transfer_done = requested.get((r.item_code, "Material Transfer"), 0)
		purchase_done = requested.get((r.item_code, "Purchase"), 0)
		r.update(
			needed=needed,
			stock=stock,
			source_exists=bool(r.source and frappe.db.exists("Warehouse", r.source)),
			transfer_requested=transfer_done,
			purchase_requested=purchase_done,
			to_transfer=max(min(needed, max(stock, 0)) - transfer_done, 0),
			to_purchase=max(needed - max(stock, 0) - purchase_done, 0),
		)
		result.append(r)
	add_order_level_packing(production_plan, result, requested)
	return result


def add_order_level_packing(production_plan, result, requested):
	"""Cartons and other packing for many pieces are not in the per-SKU BOM: total pieces / pieces per pack."""
	import math

	from nexo_production.production import item_warehouse

	co = frappe.db.get_value("Production Plan", production_plan, "customer_order")
	if not co:
		return
	needed = {}
	for name in frappe.get_all("PLM", filters={"customer_order": co}, pluck="name"):
		plm = frappe.get_doc("PLM", name)
		for pack in plm.packing_items:
			if (pack.pieces_per_pack or 1) > 1:
				qty = math.ceil(plm.planned_qty_for(pack.size) / pack.pieces_per_pack)
				needed[pack.item] = needed.get(pack.item, 0) + qty
	have = {r.item_code for r in result}
	for item, qty in needed.items():
		if item in have:
			continue
		v = frappe.db.get_value("Item", item, ["item_name", "stock_uom", "item_group"], as_dict=True)
		source = item_warehouse(item)
		stock = flt(frappe.db.get_value("Bin", {"item_code": item, "warehouse": source}, "actual_qty")) if source else 0
		transfer_done = requested.get((item, "Material Transfer"), 0)
		purchase_done = requested.get((item, "Purchase"), 0)
		result.append(
			frappe._dict(
				item_code=item,
				item_name=v.item_name,
				uom=v.stock_uom,
				item_group=v.item_group,
				source=source,
				target=None,
				needed=qty,
				stock=stock,
				source_exists=bool(source and frappe.db.exists("Warehouse", source)),
				transfer_requested=transfer_done,
				purchase_requested=purchase_done,
				to_transfer=max(min(qty, max(stock, 0)) - transfer_done, 0),
				to_purchase=max(qty - max(stock, 0) - purchase_done, 0),
			)
		)


@frappe.whitelist()
def get_material_demands(production_plan):
	pp = frappe.get_doc("Production Plan", production_plan)
	pp.check_permission("read")
	mrs = frappe.db.sql(
		"""
		select distinct mr.name, mr.material_request_type kind, mr.status
		from `tabMaterial Request` mr
		join `tabMaterial Request Item` mri on mri.parent = mr.name
		where mri.production_plan = %s and mr.docstatus < 2
		""",
		production_plan,
		as_dict=True,
	)
	return {"items": requirements(production_plan), "requests": mrs}


@frappe.whitelist()
def raise_material_demands(production_plan, selected=None):
	"""selected: JSON list of {item_code, issue, purchase}. Without it, everything that is pending is raised."""
	pp = frappe.get_doc("Production Plan", production_plan)
	pp.check_permission("write")
	if not pp.get("customer_order"):
		frappe.throw(_("This Production Plan does not belong to a Customer Order."))

	chosen = None
	if selected:
		chosen = {row["item_code"]: row for row in json.loads(selected)}
		if not chosen:
			frappe.throw(_("Select at least one item."))

	transfer, purchase = [], []
	for r in requirements(production_plan):
		if chosen is not None and r.item_code not in chosen:
			continue
		issue_qty = flt(chosen[r.item_code].get("issue")) if chosen else r.to_transfer
		buy_qty = flt(chosen[r.item_code].get("purchase")) if chosen else r.to_purchase
		if issue_qty < 0 or buy_qty < 0:
			frappe.throw(_("Item {0}: quantity cannot be negative.").format(r.item_code))
		if (issue_qty > 0 or buy_qty > 0) and not r.source_exists:
			frappe.throw(_("Store {0} of item {1} does not exist. Fix the store first.").format(r.source or "-", r.item_code))
		base = {"item_code": r.item_code, "uom": r.uom, "schedule_date": today(), "production_plan": production_plan}
		if issue_qty > 0:
			target = r.target or default_wip_warehouse(pp.company)
			if not target:
				frappe.throw(_("No WIP Warehouse found for item {0}. Set a Work In Progress warehouse first.").format(r.item_code))
			transfer.append({**base, "qty": issue_qty, "from_warehouse": r.source, "warehouse": target})
		if buy_qty > 0:
			purchase.append({**base, "qty": buy_qty, "warehouse": r.source})

	made = []
	for kind, items in (("Material Transfer", transfer), ("Purchase", purchase)):
		if not items:
			continue
		mr = frappe.get_doc(
			{
				"doctype": "Material Request",
				"material_request_type": kind,
				"company": pp.company,
				"schedule_date": today(),
				"items": items,
			}
		)
		mr.insert()
		made.append(mr.name)
	if not made:
		frappe.throw(_("Nothing to request."))
	return made


def default_wip_warehouse(company):
	"""Where issued material waits for production: the company's WIP store from Manufacturing Settings, else any WIP store."""
	return (
		frappe.db.get_single_value("Manufacturing Settings", "default_wip_warehouse")
		or frappe.db.get_value("Warehouse", {"company": company, "is_group": 0, "name": ["like", "Work In Progress%"]})
	)
