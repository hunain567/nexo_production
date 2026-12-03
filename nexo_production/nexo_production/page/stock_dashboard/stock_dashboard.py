"""Stock Dashboard: stock value and its trend, money in each production store, stock by warehouse and item group,
items to reorder, material short for open Work Orders, slow / dead stock and the latest stock movements."""

import frappe
from frappe import _
from frappe.utils import add_days, date_diff, flt, getdate, nowdate

from nexo_production.nexo_production.page.owner_dashboard.owner_dashboard import route_order

AGE_BUCKETS = ((30, "0-30 days"), (60, "31-60 days"), (90, "61-90 days"), (None, "Over 90 days"))


@frappe.whitelist()
def get_filter_options():
	company = default_company()
	return {
		"company": company,
		"companies": frappe.get_all("Company", pluck="name", order_by="name"),
		"warehouses": frappe.get_all(
			"Warehouse", filters={"company": company, "disabled": 0}, pluck="name", order_by="lft"
		),
		"item_groups": frappe.get_all("Item Group", pluck="name", order_by="lft"),
	}


def default_company():
	return frappe.defaults.get_user_default("Company") or (frappe.get_all("Company", pluck="name", limit=1) or [None])[0]


@frappe.whitelist()
def get_data(company=None, warehouse=None, item_group=None, from_date=None, to_date=None):
	company = company or default_company()
	to_date = getdate(to_date or nowdate())
	from_date = getdate(from_date or add_days(to_date, -29))
	days = date_diff(to_date, from_date) + 1
	scope = Scope(company, warehouse, item_group)

	bins = scope.bins()
	value = sum(flt(b.stock_value) for b in bins)
	moves = movements(scope, from_date, to_date)
	prev = movements(scope, add_days(from_date, -days), add_days(from_date, -1))
	last_moved = last_movement(scope)
	reorder = reorder_alerts(scope, bins)
	ageing, slow = stock_ageing(bins, last_moved, to_date)
	shortage = work_order_shortage(scope, bins)

	return {
		"company": company,
		"currency": frappe.get_cached_value("Company", company, "default_currency"),
		"period": {"from": str(from_date), "to": str(to_date), "days": days},
		"kpis": {
			"value": value,
			"items": len({b.item_code for b in bins if flt(b.actual_qty) > 0}),
			"warehouses": len({b.warehouse for b in bins if flt(b.actual_qty) > 0}),
			"in_value": moves["in"],
			"out_value": moves["out"],
			"prev_in": prev["in"],
			"prev_out": prev["out"],
			"wip_value": sum(r["value"] for r in production_stores(bins)),
			"reorder": len(reorder),
			"out_of_stock": sum(1 for r in reorder if r["qty"] <= 0),
			"dead_value": sum(r["value"] for r in ageing if r["bucket"] == AGE_BUCKETS[-1][1]),
			"negative": sum(1 for b in bins if flt(b.actual_qty) < 0),
			"shortage": len(shortage),
		},
		"trend": value_trend(scope, value, from_date, to_date, days),
		"units": by_unit(bins),
		"pipeline": production_stores(bins),
		"warehouses": by_warehouse(bins),
		"groups": by_group(bins),
		"top_items": top_items(bins),
		"reorder": reorder[:15],
		"shortage": shortage[:15],
		"ageing": age_totals(ageing),
		"slow": slow[:12],
		"recent": recent(scope),
		"item_list": sorted(({"code": c, "name": n} for c, n in {(b.item_code, b.item_name) for b in bins}), key=lambda r: r["code"]),
	}


class Scope:
	"""Company + warehouse (with its children) + item group (with its children) as SQL conditions."""

	def __init__(self, company, warehouse, item_group):
		self.values = {"company": company}
		self.wh = ["w.company = %(company)s"]
		self.item = []
		if warehouse:
			lft, rgt = frappe.db.get_value("Warehouse", warehouse, ["lft", "rgt"]) or (0, 0)
			self.wh.append("w.lft >= %(w_lft)s and w.rgt <= %(w_rgt)s")
			self.values.update(w_lft=lft, w_rgt=rgt)
		if item_group:
			lft, rgt = frappe.db.get_value("Item Group", item_group, ["lft", "rgt"]) or (0, 0)
			self.item.append(
				"i.item_group in (select name from `tabItem Group` where lft >= %(g_lft)s and rgt <= %(g_rgt)s)"
			)
			self.values.update(g_lft=lft, g_rgt=rgt)

	def where(self, *extra):
		return " and ".join(self.wh + self.item + list(extra))

	def bins(self):
		return frappe.db.sql(
			f"""select b.item_code, b.warehouse, b.actual_qty, b.stock_value, b.projected_qty,
				i.item_name, i.item_group, i.stock_uom, i.image
			from `tabBin` b
			join `tabItem` i on i.name = b.item_code
			join `tabWarehouse` w on w.name = b.warehouse
			where {self.where("(b.actual_qty != 0 or b.stock_value != 0 or b.projected_qty != 0)")}""",
			self.values,
			as_dict=True,
		)

	def sle(self, select, extra="", group="", order="", limit="", values=None):
		return frappe.db.sql(
			f"""select {select}
			from `tabStock Ledger Entry` sle
			join `tabItem` i on i.name = sle.item_code
			join `tabWarehouse` w on w.name = sle.warehouse
			where {self.where("sle.is_cancelled = 0", *([extra] if extra else []))}
			{group} {order} {limit}""",
			dict(self.values, **(values or {})),
			as_dict=True,
		)


def movements(scope, from_date, to_date):
	r = scope.sle(
		"""sum(case when sle.stock_value_difference > 0 then sle.stock_value_difference else 0 end) as in_value,
		sum(case when sle.stock_value_difference < 0 then -sle.stock_value_difference else 0 end) as out_value""",
		"sle.posting_date between %(f)s and %(t)s",
		values={"f": from_date, "t": to_date},
	)
	r = r[0] if r else {}
	return {"in": flt(r.get("in_value")), "out": flt(r.get("out_value"))}


def value_trend(scope, closing_value, from_date, to_date, days):
	"""Stock value at the end of each day: today's value minus everything that changed after that day."""
	daily = {
		str(r.posting_date): r
		for r in scope.sle(
			"""sle.posting_date, sum(sle.stock_value_difference) as diff,
			sum(case when sle.stock_value_difference > 0 then sle.stock_value_difference else 0 end) as in_value,
			sum(case when sle.stock_value_difference < 0 then -sle.stock_value_difference else 0 end) as out_value""",
			"sle.posting_date >= %(f)s",
			group="group by sle.posting_date",
			values={"f": from_date},
		)
	}
	after = sum(flt(r.diff) for d, r in daily.items() if getdate(d) > to_date)
	labels = [str(add_days(to_date, -i)) for i in range(days - 1, -1, -1)]
	value, running = [], closing_value - after
	for day in reversed(labels):
		value.insert(0, round(running))
		running -= flt((daily.get(day) or {}).get("diff"))
	ins = [flt((daily.get(day) or {}).get("in_value")) for day in labels]
	outs = [flt((daily.get(day) or {}).get("out_value")) for day in labels]
	return {"labels": labels, "value": value, "in": ins, "out": outs}


def by_unit(bins):
	units = {}
	for b in bins:
		if flt(b.actual_qty) > 0:
			units[b.stock_uom] = units.get(b.stock_uom, 0) + flt(b.actual_qty)
	return sorted(({"uom": u, "qty": q} for u, q in units.items()), key=lambda r: -r["qty"])[:6]


def production_stores(bins):
	"""Stock in each operation's production store, in route order: the money sitting at every step."""
	stores = {
		r.production_warehouse: r.name
		for r in frappe.get_all("Operation", filters={"production_warehouse": ["is", "set"]}, fields=["name", "production_warehouse"])
	}
	rows = {}
	for b in bins:
		op = stores.get(b.warehouse)
		if not op:
			continue
		r = rows.setdefault(op, {"operation": op, "warehouse": b.warehouse, "value": 0, "items": 0, "qty": {}})
		r["value"] += flt(b.stock_value)
		if flt(b.actual_qty) > 0:
			r["items"] += 1
			r["qty"][b.stock_uom] = r["qty"].get(b.stock_uom, 0) + flt(b.actual_qty)
	route = route_order()
	out = sorted(rows.values(), key=lambda r: route.index(r["operation"]) if r["operation"] in route else 99)
	for r in out:
		r["qty"] = [{"uom": u, "qty": q} for u, q in r["qty"].items()]
	return out


def by_warehouse(bins):
	rows = {}
	for b in bins:
		r = rows.setdefault(b.warehouse, {"warehouse": b.warehouse, "value": 0, "items": 0})
		r["value"] += flt(b.stock_value)
		r["items"] += 1 if flt(b.actual_qty) > 0 else 0
	return sorted((r for r in rows.values() if r["value"] or r["items"]), key=lambda r: -r["value"])[:12]


def by_group(bins):
	rows = {}
	for b in bins:
		rows[b.item_group] = rows.get(b.item_group, 0) + flt(b.stock_value)
	out = sorted(({"group": g, "value": v} for g, v in rows.items() if v > 0), key=lambda r: -r["value"])
	if len(out) > 8:
		out = out[:7] + [{"group": _("Other"), "value": sum(r["value"] for r in out[7:])}]
	return out


def top_items(bins):
	items = {}
	for b in bins:
		r = items.setdefault(
			b.item_code,
			{"item_code": b.item_code, "item_name": b.item_name, "uom": b.stock_uom, "image": b.image, "qty": 0, "value": 0, "warehouses": 0},
		)
		r["qty"] += flt(b.actual_qty)
		r["value"] += flt(b.stock_value)
		r["warehouses"] += 1 if flt(b.actual_qty) > 0 else 0
	return sorted((r for r in items.values() if r["value"] > 0), key=lambda r: -r["value"])[:10]


def reorder_alerts(scope, bins):
	have = {(b.item_code, b.warehouse): b for b in bins}
	rows = []
	for r in frappe.db.sql(
		f"""select ir.parent as item_code, ir.warehouse, ir.warehouse_reorder_level as level, ir.warehouse_reorder_qty as reorder_qty,
			ir.material_request_type, i.item_name, i.stock_uom
		from `tabItem Reorder` ir
		join `tabItem` i on i.name = ir.parent
		join `tabWarehouse` w on w.name = ir.warehouse
		where ir.parenttype = 'Item' and i.disabled = 0 and {scope.where()}""",
		scope.values,
		as_dict=True,
	):
		b = have.get((r.item_code, r.warehouse))
		qty = flt(b.actual_qty) if b else 0
		projected = flt(b.projected_qty) if b else 0
		if min(qty, projected) <= flt(r.level):
			rows.append(dict(r, qty=qty, projected=projected, level=flt(r.level), reorder_qty=flt(r.reorder_qty)))
	return sorted(rows, key=lambda r: (r["qty"] > 0, r["qty"] - r["level"]))


def work_order_shortage(scope, bins):
	"""Material still to be consumed by open Work Orders against what is in stock."""
	need = frappe.db.sql(
		f"""select woi.item_code, i.item_name, i.stock_uom, sum(woi.required_qty - woi.consumed_qty) as needed,
			count(distinct wo.name) as work_orders
		from `tabWork Order Item` woi
		join `tabWork Order` wo on wo.name = woi.parent
		join `tabItem` i on i.name = woi.item_code
		where wo.docstatus = 1 and wo.company = %(company)s and wo.status not in ('Completed', 'Stopped', 'Closed', 'Cancelled')
			and woi.required_qty > woi.consumed_qty {("and " + " and ".join(scope.item)) if scope.item else ""}
		group by woi.item_code""",
		scope.values,
		as_dict=True,
	)
	stock = {}
	for b in bins:
		stock[b.item_code] = stock.get(b.item_code, 0) + max(flt(b.actual_qty), 0)
	rows = []
	for r in need:
		available = stock.get(r.item_code, 0)
		if flt(r.needed) > available + 0.0001:
			rows.append(dict(r, needed=flt(r.needed), available=available, short=flt(r.needed) - available))
	return sorted(rows, key=lambda r: -r["short"])


def last_movement(scope):
	return {
		(r.item_code, r.warehouse): r.last_on
		for r in scope.sle(
			"sle.item_code, sle.warehouse, max(sle.posting_date) as last_on", group="group by sle.item_code, sle.warehouse"
		)
	}


def stock_ageing(bins, last_moved, today):
	rows = []
	for b in bins:
		if flt(b.actual_qty) <= 0 or flt(b.stock_value) <= 0:
			continue
		last_on = last_moved.get((b.item_code, b.warehouse))
		age = date_diff(today, getdate(last_on)) if last_on else 999
		bucket = next(label for limit, label in AGE_BUCKETS if limit is None or age <= limit)
		rows.append(
			{
				"item_code": b.item_code,
				"item_name": b.item_name,
				"warehouse": b.warehouse,
				"qty": flt(b.actual_qty),
				"uom": b.stock_uom,
				"value": flt(b.stock_value),
				"last_on": str(last_on) if last_on else None,
				"age": age,
				"bucket": bucket,
			}
		)
	slow = sorted((r for r in rows if r["age"] > 60), key=lambda r: -r["value"])
	return rows, slow


def age_totals(rows):
	return [
		{"bucket": label, "value": sum(r["value"] for r in rows if r["bucket"] == label), "items": sum(1 for r in rows if r["bucket"] == label)}
		for _limit, label in AGE_BUCKETS
	]


@frappe.whitelist()
def get_movements(company=None, warehouse=None, item_group=None, item_code=None):
	return recent(Scope(company or default_company(), warehouse, item_group), item_code)


def recent(scope, item_code=None, limit=25):
	"""Latest stock movements, one line per item and warehouse."""
	rows = scope.sle(
		"""sle.posting_date, sle.posting_time, sle.item_code, i.item_name, i.stock_uom as uom, sle.warehouse,
		sle.actual_qty, sle.qty_after_transaction as balance, sle.stock_value_difference as value,
		sle.voucher_type, sle.voucher_no""",
		"sle.item_code = %(item_code)s" if item_code else "",
		order="order by sle.posting_date desc, sle.posting_time desc, sle.creation desc",
		limit=f"limit {int(limit)}",
		values={"item_code": item_code},
	)
	entries = list({r.voucher_no for r in rows if r.voucher_type == "Stock Entry"})
	purposes = (
		dict(frappe.get_all("Stock Entry", filters={"name": ["in", entries]}, fields=["name", "purpose"], as_list=True))
		if entries
		else {}
	)
	for r in rows:
		r["purpose"] = purposes.get(r.voucher_no) or r.voucher_type
		r["posting_date"] = str(r.posting_date)
		r["posting_time"] = str(r.posting_time or "")[:5]
	return rows
