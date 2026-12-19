"""MRP: the raw material, accessories and packing of the chosen customer orders, netted against the stock and
what is already bought, and Purchase Orders made from the lines the user picks."""

import json
import math

import frappe
from frappe import _
from frappe.utils import add_days, flt, getdate, today

from nexo_production.material_planning import (
	NEED_TABLES,
	confirmed_on,
	last_purchase,
	on_order,
	stock_of,
	used_by_orders,
)
from nexo_production.nexo_production.doctype.customer_order.customer_order import OPEN_STATUSES
from nexo_production.production import default_company, item_warehouse

ORDER_FIELDS = ["name", "customer", "customer_name", "customer_po_number", "order_category", "ship_date", "order_qty", "status"]


@frappe.whitelist()
def get_orders(search=None, customer=None, category=None, ship_from=None, ship_to=None):
	"""Open orders (Confirmed, In Production) that have PLMs, soonest ship date first."""
	filters = [["status", "in", OPEN_STATUSES]]
	if customer:
		filters.append(["customer", "=", customer])
	if category:
		filters.append(["order_category", "=", category])
	if ship_from:
		filters.append(["ship_date", ">=", ship_from])
	if ship_to:
		filters.append(["ship_date", "<=", ship_to])
	or_filters = []
	if search:
		like = f"%{search}%"
		or_filters = [["customer_po_number", "like", like], ["name", "like", like], ["customer_name", "like", like]]
	orders = frappe.get_list("Customer Order", fields=ORDER_FIELDS, filters=filters, or_filters=or_filters, limit=0)
	plms = {}
	for p in frappe.get_all("PLM", filters={"customer_order": ["in", [o.name for o in orders] or [""]]},
		fields=["customer_order", "style"]):
		plms.setdefault(p.customer_order, []).append(p.style)
	out = []
	for o in orders:
		if o.name not in plms:
			continue
		o.styles = sorted(set(plms[o.name]))
		out.append(o)
	out.sort(key=lambda o: (o.ship_date is None, o.ship_date or getdate("2999-12-31"), o.name))
	return out


def order_needs(orders):
	"""{(order, item): need} from the PLMs of the orders, and {item: (kind, styles)} of what needs it."""
	needs, about = {}, {}
	plms = frappe.get_all("PLM", filters={"customer_order": ["in", orders]}, fields=["name", "customer_order", "style"])
	by_name = {p.name: p for p in plms}
	if not plms:
		return needs, about
	for table, item_field, qty_field, kind in NEED_TABLES:
		child = frappe.get_meta("PLM").get_field(table).options
		for r in frappe.get_all(child, filters={"parenttype": "PLM", "parent": ["in", list(by_name)]},
			fields=["parent", f"{item_field} as item", f"{qty_field} as qty"]):
			if not r.item or flt(r.qty) <= 0:
				continue
			p = by_name[r.parent]
			needs[(p.customer_order, r.item)] = needs.get((p.customer_order, r.item), 0) + flt(r.qty)
			a = about.setdefault((p.customer_order, r.item), {"kind": kind, "styles": set()})
			a["styles"].add(p.style)
	return needs, about


@frappe.whitelist()
def get_material(orders):
	"""Lines still to buy, one per order and item. Stock and what was bought for no order are shared out to the
	open orders in the order they were confirmed: an order confirmed earlier is served first, even when it is
	not chosen here. What an order already has on a Purchase Order (draft or open) covers its own need."""
	chosen = [o for o in (frappe.parse_json(orders) or []) if o]
	if not chosen:
		return []
	for o in chosen:
		frappe.has_permission("Customer Order", "read", o, throw=True)
	company = default_company()
	open_orders = frappe.get_all("Customer Order", filters={"status": ["in", OPEN_STATUSES]}, pluck="name")
	everyone = list(set(open_orders) | set(chosen))

	needs, about = order_needs(everyone)
	items = sorted({item for (order, item) in needs if order in chosen})
	if not items:
		return []
	used = used_by_orders(everyone, items)
	coming = on_order(items, company)
	stock = stock_of(items, company)
	pool = {i: stock.get(i, 0) + coming.get((None, i), 0) for i in items}
	when = confirmed_on(everyone)

	info = {o.name: o for o in frappe.get_all("Customer Order", filters={"name": ["in", chosen]}, fields=ORDER_FIELDS)}
	item_info = {i.name: i for i in frappe.get_all("Item", filters={"name": ["in", items]},
		fields=["name", "item_name", "stock_uom", "item_group"])}
	whole = set(frappe.get_all("UOM", filters={"must_be_whole_number": 1}, pluck="name"))

	lines = []
	for order in sorted(everyone, key=lambda o: (when.get(o) or frappe.utils.now_datetime(), o)):
		for item in items:
			need = needs.get((order, item), 0)
			if not need:
				continue
			left = max(need - used.get((order, item), 0), 0)
			bought = coming.get((order, item), 0)
			after_bought = max(left - bought, 0)
			from_stock = min(after_bought, max(pool[item], 0))
			pool[item] -= from_stock
			short = after_bought - from_stock
			if order not in info or short <= 0.0005:
				continue
			it = item_info.get(item) or frappe._dict(item_name=item, stock_uom=None)
			if it.stock_uom in whole:
				short = math.ceil(round(short, 6))
			o = info[order]
			last = last_purchase(item, company)
			lines.append({
				"key": f"{order}::{item}",
				"customer_order": order,
				"po": o.customer_po_number,
				"customer": o.customer_name or o.customer,
				"ship_date": o.ship_date,
				"item_code": item,
				"item_name": it.item_name,
				"item_group": it.item_group,
				"uom": it.stock_uom,
				"kind": about[(order, item)]["kind"],
				"styles": sorted(about[(order, item)]["styles"]),
				"required": flt(need, 3),
				"used": flt(used.get((order, item), 0), 3),
				"on_order": flt(bought, 3),
				"from_stock": flt(from_stock, 3),
				"to_order": flt(short, 3),
				"supplier": last.get("supplier") or default_supplier(item, company),
				"rate": flt(last.get("rate")) or flt(frappe.db.get_value("Item", item, "last_purchase_rate")),
			})
	lines.sort(key=lambda l: (l["kind"], l["item_name"] or l["item_code"], l["po"] or ""))
	return lines


def default_supplier(item, company):
	return frappe.db.get_value("Item Default", {"parent": item, "company": company}, "default_supplier")


@frappe.whitelist()
def create_purchase_order(supplier, lines, schedule_date=None):
	"""One draft Purchase Order for the supplier; each line keeps its customer order. lines: [{customer_order,
	item_code, qty, rate}]."""
	frappe.has_permission("Purchase Order", "create", throw=True)
	lines = [l for l in (json.loads(lines) if isinstance(lines, str) else lines) if flt(l.get("qty")) > 0]
	if not supplier:
		frappe.throw(_("Select the Supplier."))
	if not lines:
		frappe.throw(_("Add at least one item with a quantity."))
	schedule_date = schedule_date or add_days(today(), 7)
	if getdate(schedule_date) < getdate(today()):
		frappe.throw(_("Required By can not be before today."))
	orders = {l.get("customer_order") for l in lines}
	for o in orders:
		if o:
			frappe.has_permission("Customer Order", "read", o, throw=True)

	po = frappe.new_doc("Purchase Order")
	po.update({
		"supplier": supplier,
		"company": default_company(),
		"transaction_date": today(),
		"schedule_date": schedule_date,
		# the order of the whole Purchase Order when all its lines are for one order
		"customer_order": next(iter(orders)) if len(orders) == 1 else None,
	})
	for l in lines:
		uom = frappe.db.get_value("Item", l["item_code"], "stock_uom")
		po.append("items", {
			"item_code": l["item_code"],
			"qty": flt(l["qty"]),
			"uom": uom,
			"stock_uom": uom,
			"conversion_factor": 1,
			"schedule_date": schedule_date,
			"warehouse": item_warehouse(l["item_code"]),
			"customer_order": l.get("customer_order"),
		})
	po.set_missing_values()
	for row, l in zip(po.items, lines):
		if flt(l.get("rate")):
			row.rate = flt(l["rate"])
	po.insert()
	return po.name
