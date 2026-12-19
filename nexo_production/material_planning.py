"""Raw material of a PLM against the stock: what is in the store, what other orders already hold,
what is on the way, and what is still to be bought. Purchase Orders are made from it per supplier."""

import json

import frappe
from frappe import _
from frappe.utils import add_days, flt, getdate, today

from nexo_production.nexo_production.doctype.customer_order.customer_order import OPEN_STATUSES

# PLM table, item field, qty field, kind shown to the user
NEED_TABLES = (
	("fabric_calculation", "fabric", "qty_with_yield", "Fabric"),
	("accessory_calculation", "item", "qty", "Accessories"),
	("packing_calculation", "item", "qty", "Packing"),
)


def plm_needs(plm):
	"""{item: row} of the raw material, accessories and packing a PLM needs, in the order shown on the PLM."""
	needs = {}
	for table, item_field, qty_field, kind in NEED_TABLES:
		for row in plm.get(table) or []:
			item = row.get(item_field)
			if not item:
				continue
			need = needs.setdefault(
				item,
				frappe._dict(
					item_code=item,
					item_name=row.get("fabric_name") or row.get("item_name") or item,
					uom=row.get("uom"),
					kind=kind,
					required=0,
					rate=flt(row.get("rate")),
				),
			)
			need.required += flt(row.get(qty_field)) or flt(row.get("required_qty"))
	for need in needs.values():
		need.uom = need.uom or frappe.db.get_value("Item", need.item_code, "stock_uom")
	return needs


def needs_of_plms(plms, items):
	"""{plm: {item: qty}} read straight from the PLM tables, without loading each PLM."""
	out = {}
	if not plms or not items:
		return out
	for table, item_field, qty_field, _kind in NEED_TABLES:
		child = frappe.get_meta("PLM").get_field(table).options
		for r in frappe.get_all(
			child,
			filters={"parenttype": "PLM", "parent": ["in", plms], item_field: ["in", items]},
			fields=["parent", f"{item_field} as item", f"{qty_field} as qty"],
		):
			plm = out.setdefault(r.parent, {})
			plm[r.item] = plm.get(r.item, 0) + flt(r.qty)
	return out


def used_by_orders(orders, items):
	"""{(order, item): qty} already taken out of stock for the order (consumed in its production)."""
	if not orders or not items:
		return {}
	rows = frappe.db.sql(
		"""
		select se.customer_order, sed.item_code, sum(sed.transfer_qty) qty
		from `tabStock Entry Detail` sed
		join `tabStock Entry` se on se.name = sed.parent
		where se.docstatus = 1 and se.customer_order in %(orders)s and sed.item_code in %(items)s
			and ifnull(sed.s_warehouse, '') != '' and ifnull(sed.t_warehouse, '') = ''
		group by se.customer_order, sed.item_code
		""",
		{"orders": orders, "items": items},
		as_dict=True,
	)
	return {(r.customer_order, r.item_code): flt(r.qty) for r in rows}


def commitments(items, plm_name, own_order, bought=None, own_needs=None):
	"""What open orders confirmed before this one still need of each item and have not used yet.
	Returns ({item: this PLM's own share}, {item: [orders holding it]}). Orders that are Draft or Cancelled hold nothing.
	bought: on_order(); what an order has bought for itself is taken off what it holds of the stock."""
	orders = frappe.get_all(
		"Customer Order",
		filters={"status": ["in", OPEN_STATUSES]},
		fields=["name", "customer", "customer_po_number", "creation"],
	)
	# the stock goes to the order confirmed first: orders confirmed after this one hold nothing against it
	confirmed = confirmed_on([o.name for o in orders] + [own_order])
	mine = confirmed.get(own_order)
	orders = [o for o in orders if o.name == own_order or not mine or (confirmed.get(o.name), o.name) < (mine, own_order)]
	info = {o.name: o for o in orders}
	if own_order not in info:
		info[own_order] = frappe.db.get_value(
			"Customer Order", own_order, ["name", "customer", "customer_po_number"], as_dict=True
		)
	plms = frappe.get_all("PLM", filters={"customer_order": ["in", list(info)]}, fields=["name", "customer_order"])
	needs = needs_of_plms([p.name for p in plms], items)
	if own_needs is not None:
		# the open form, not what was last saved
		needs[plm_name] = own_needs
	used = used_by_orders(list(info), items)

	order_need, own_need = {}, {}
	for p in plms:
		for item, qty in needs.get(p.name, {}).items():
			key = (p.customer_order, item)
			order_need[key] = order_need.get(key, 0) + qty
			if p.name == plm_name:
				own_need[item] = own_need.get(item, 0) + qty

	own_left = {}
	held = {item: [] for item in items}
	for (order, item), need in order_need.items():
		left = max(need - used.get((order, item), 0), 0)
		if order == own_order:
			# what the order still needs, shared by its PLMs in proportion
			mine = left * own_need.get(item, 0) / need if need else 0
			own_left[item] = mine
			left -= mine
		# what an order bought for itself covers its own need
		left -= min(left, (bought or {}).get((order, item), 0))
		if left > 0.0005:
			o = info[order]
			held[item].append(
				{"customer_order": order, "customer": o.customer, "po": o.customer_po_number, "qty": flt(left, 3)}
			)
	return own_left, held


def confirmed_on(orders):
	"""{order: when it was last confirmed}, from its status log, else when it was made."""
	when = {
		r.parent: r.changed_on
		for r in frappe.get_all(
			"Customer Order Status Log",
			filters={"parenttype": "Customer Order", "parent": ["in", orders], "status": "Confirmed"},
			fields=["parent", "max(changed_on) as changed_on"],
			group_by="parent",
		)
	}
	for o in frappe.get_all("Customer Order", filters={"name": ["in", orders]}, fields=["name", "creation"]):
		when.setdefault(o.name, o.creation)
	return {k: frappe.utils.get_datetime(v) for k, v in when.items()}


def stock_of(items, company):
	rows = frappe.db.sql(
		"""
		select b.item_code, sum(b.actual_qty) qty
		from `tabBin` b join `tabWarehouse` w on w.name = b.warehouse
		where b.item_code in %(items)s and w.company = %(company)s
		group by b.item_code
		""",
		{"items": items, "company": company},
		as_dict=True,
	)
	return {r.item_code: flt(r.qty) for r in rows}


def on_order(items, company):
	"""Bought but not received yet, as {(customer order or None, item): qty}: open Purchase Orders, and purchase
	requests no Purchase Order covers yet. The order comes from the Purchase Order, or from the Production Plan
	of the request it was made from."""
	out = {}

	def add(order, item, qty):
		key = (order or None, item)
		out[key] = out.get(key, 0) + flt(qty)

	for r in frappe.db.sql(
		"""
		select coalesce(nullif(poi.customer_order, ''), nullif(po.customer_order, ''), pp.customer_order) customer_order, poi.item_code,
			sum((poi.qty - poi.received_qty) * poi.conversion_factor) qty
		from `tabPurchase Order Item` poi join `tabPurchase Order` po on po.name = poi.parent
		left join `tabMaterial Request Item` mri on mri.name = poi.material_request_item
		left join `tabProduction Plan` pp on pp.name = mri.production_plan
		where po.docstatus < 2 and po.company = %(company)s and poi.item_code in %(items)s
			and po.status not in ('Closed', 'Completed', 'Cancelled') and poi.qty > poi.received_qty
		group by 1, poi.item_code
		""",
		{"items": items, "company": company},
		as_dict=True,
	):
		add(r.customer_order, r.item_code, r.qty)
	for r in frappe.db.sql(
		"""
		select pp.customer_order, mri.item_code, sum((mri.qty - mri.ordered_qty) * mri.conversion_factor) qty
		from `tabMaterial Request Item` mri join `tabMaterial Request` mr on mr.name = mri.parent
		left join `tabProduction Plan` pp on pp.name = mri.production_plan
		where mr.docstatus = 1 and mr.material_request_type = 'Purchase' and mr.company = %(company)s
			and mr.status not in ('Stopped', 'Cancelled', 'Ordered', 'Received') and mri.item_code in %(items)s
			and mri.qty > mri.ordered_qty
		group by pp.customer_order, mri.item_code
		""",
		{"items": items, "company": company},
		as_dict=True,
	):
		add(r.customer_order, r.item_code, r.qty)
	return out


def order_purchase_orders(customer_order, items):
	"""{item: [Purchase Orders of this customer order]}, not cancelled, newest first."""
	out = {}
	for r in frappe.db.sql(
		"""
		select po.name, po.supplier, po.status, po.docstatus, poi.item_code,
			sum(poi.stock_qty) qty, sum(poi.received_qty * poi.conversion_factor) received
		from `tabPurchase Order Item` poi join `tabPurchase Order` po on po.name = poi.parent
		where coalesce(nullif(poi.customer_order, ''), po.customer_order) = %(order)s and po.docstatus < 2
			and poi.item_code in %(items)s
		group by po.name, poi.item_code
		order by po.creation desc
		""",
		{"order": customer_order, "items": items},
		as_dict=True,
	):
		out.setdefault(r.item_code, []).append(
			{
				"purchase_order": r.name,
				"supplier": r.supplier,
				"status": r.status if r.docstatus else "Draft",
				"qty": flt(r.qty, 3),
				"received": flt(r.received, 3),
			}
		)
	return out


def last_purchase(item, company):
	"""Supplier and rate of the last submitted Purchase Order of an item, shown as a hint."""
	last = frappe.db.sql(
		"""
		select po.supplier, poi.rate, po.transaction_date from `tabPurchase Order Item` poi
		join `tabPurchase Order` po on po.name = poi.parent
		where po.docstatus = 1 and po.company = %s and poi.item_code = %s
		order by po.transaction_date desc, po.creation desc limit 1
		""",
		(company, item),
		as_dict=True,
	)
	return last[0] if last else {}


def company_of(plm):
	from nexo_production.production import default_company

	return default_company()


@frappe.whitelist()
def get_material_status(plm, doc=None):
	"""doc: the open form with unsaved changes, else the saved PLM is read."""
	saved = frappe.get_doc("PLM", plm)
	saved.check_permission("read")
	doc = frappe.get_doc(frappe.parse_json(doc)) if doc else saved
	if doc.name != saved.name or doc.customer_order != saved.customer_order:
		frappe.throw(_("The form does not match PLM {0}.").format(plm))
	company = company_of(doc)
	needs = plm_needs(doc)
	items = list(needs)
	if not items:
		return []
	coming = on_order(items, company)
	own_left, held = commitments(
		items, doc.name, doc.customer_order, coming, {item: n.required for item, n in needs.items()}
	)
	stock = stock_of(items, company)
	ordered_by = order_purchase_orders(doc.customer_order, items)

	rows = []
	for item, need in needs.items():
		still = own_left.get(item, need.required)
		committed = sum(h["qty"] for h in held[item])
		in_stock = stock.get(item, 0)
		# bought for this order, and bought for no order (free like stock)
		ordered = coming.get((doc.customer_order, item), 0)
		general = coming.get((None, item), 0)
		free = max(in_stock + general - committed, 0)
		to_order = max(still - ordered - free, 0)
		if frappe.db.get_value("UOM", need.uom, "must_be_whole_number"):
			import math

			to_order = math.ceil(round(to_order, 6))
		rows.append(
			{
				**need,
				"required": flt(need.required, 3),
				"still_needed": flt(still, 3),
				"in_stock": flt(in_stock, 3),
				"committed": flt(committed, 3),
				"committed_to": held[item],
				"free": flt(free, 3),
				"on_order": flt(ordered, 3),
				"on_order_general": flt(general, 3),
				"to_order": flt(to_order, 3),
				"last_purchase": last_purchase(item, company),
				"purchase_orders": ordered_by.get(item, []),
				"rate": need.rate or flt(frappe.db.get_value("Item", item, "last_purchase_rate")),
			}
		)
	return rows


@frappe.whitelist()
def create_purchase_orders(plm, rows, schedule_date=None):
	"""Draft Purchase Orders, one per supplier, for the chosen rows ({item_code, qty, supplier, rate})."""
	from nexo_production.production import item_warehouse

	doc = frappe.get_doc("PLM", plm)
	doc.check_permission("read")
	frappe.has_permission("Purchase Order", "create", throw=True)
	rows = json.loads(rows) if isinstance(rows, str) else rows
	company = company_of(doc)
	schedule_date = schedule_date or add_days(today(), 7)
	if getdate(schedule_date) < getdate(today()):
		frappe.throw(_("Required By can not be before today."))

	by_supplier = {}
	for r in rows:
		if flt(r.get("qty")) <= 0:
			continue
		if not r.get("supplier"):
			frappe.throw(_("Select the supplier of {0}.").format(r.get("item_code")))
		by_supplier.setdefault(r["supplier"], []).append(r)
	if not by_supplier:
		frappe.throw(_("Nothing to order. Enter a quantity in To Order."))

	made = []
	for supplier, lines in by_supplier.items():
		po = frappe.new_doc("Purchase Order")
		po.update(
			{
				"supplier": supplier,
				"company": company,
				"transaction_date": today(),
				"schedule_date": schedule_date,
				"customer_order": doc.customer_order,
			}
		)
		for r in lines:
			uom = frappe.db.get_value("Item", r["item_code"], "stock_uom")
			po.append(
				"items",
				{
					"item_code": r["item_code"],
					"qty": flt(r["qty"]),
					"uom": uom,
					"stock_uom": uom,
					"conversion_factor": 1,
					"schedule_date": schedule_date,
					"warehouse": item_warehouse(r["item_code"]),
					"rate": flt(r.get("rate")),
				},
			)
		po.set_missing_values()
		for row in po.items:
			# the rate from the PLM, not the price list
			chosen = next(r for r in lines if r["item_code"] == row.item_code)
			if flt(chosen.get("rate")):
				row.rate = flt(chosen["rate"])
		po.insert()
		made.append(po.name)
	return made
