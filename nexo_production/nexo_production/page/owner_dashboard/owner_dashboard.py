"""Owner Dashboard: production, money and risk at a glance, from Cutting Entries, bundle scans,
Work Orders and the operation stores. Every number follows the filters (period, customer, order)."""

import frappe
from frappe.utils import add_days, date_diff, flt, get_datetime, getdate, now_datetime, nowdate

OPEN_STATUSES = ("Confirmed", "In Production")
STAGES = ("cut", "stitched", "packed")
AGE_BUCKETS = (("< 1 day", 1), ("1-3 days", 3), ("3-7 days", 7), ("> 7 days", None))


def stage(operation):
	op = (operation or "").lower()
	if "cut" in op:
		return "cut"
	if "stitch" in op:
		return "stitched"
	if "pack" in op:
		return "packed"
	return None


@frappe.whitelist()
def get_filter_options():
	orders = frappe.get_all(
		"Customer Order",
		filters={"status": ["in", OPEN_STATUSES]},
		fields=["name", "customer", "customer_po_number"],
		order_by="ship_date asc",
	)
	return {"customers": sorted({o.customer for o in orders if o.customer}), "orders": orders}


@frappe.whitelist()
def get_data(from_date=None, to_date=None, customer=None, customer_order=None):
	today = getdate(nowdate())
	to_date = getdate(to_date) if to_date else today
	from_date = getdate(from_date) if from_date else add_days(to_date, -13)
	days = date_diff(to_date, from_date) + 1
	prev_to = add_days(from_date, -1)
	prev_from = add_days(prev_to, -(days - 1))

	orders = open_orders(customer, customer_order)
	names = [o.name for o in orders] or [""]
	rates = style_rates(names)
	route = route_order()

	scans = frappe.db.sql(
		"""select b.customer_order, b.style, bo.operation, bo.qty, bo.scanned_on, bo.scanned_by
		from `tabBundle Operation` bo join `tabBundle` b on b.name = bo.parent
		where b.status != 'Cancelled' and b.customer_order in %(names)s""",
		{"names": names},
		as_dict=True,
	)
	in_period = [s for s in scans if from_date <= getdate(s.scanned_on) <= to_date]
	in_prev = [s for s in scans if prev_from <= getdate(s.scanned_on) <= prev_to]

	def stage_total(rows, key):
		return sum(flt(r.qty) for r in rows if stage(r.operation) == key)

	def packed_value(rows):
		return sum(flt(r.qty) * rates.get((r.customer_order, r.style), 0) for r in rows if stage(r.operation) == "packed")

	order_rows = order_progress(orders, scans, rates, today)
	kpis = {
		**{k: {"now": stage_total(in_period, k), "prev": stage_total(in_prev, k)} for k in STAGES},
		"packed_value": {"now": packed_value(in_period), "prev": packed_value(in_prev)},
		"order_value": sum(flt(o["value"]) for o in order_rows),
		"open_value": sum(max(flt(o["value"]) - flt(o["packed_value"]), 0) for o in order_rows),
		"wip_value": operation_store_value(),
		"open_orders": len(order_rows),
		"late": sum(1 for o in order_rows if o["health"] == "Late"),
		"at_risk": sum(1 for o in order_rows if o["health"] == "At risk"),
	}

	return {
		"period": {"from": str(from_date), "to": str(to_date), "days": days},
		"kpis": kpis,
		"orders": order_rows,
		"operations": operation_matrix(names, route, orders, scans),
		"aging": wip_aging(names, route),
		"daily": daily_series(in_period, from_date, days),
		"operators": operators(in_period),
		"heatmap": hour_heatmap(in_period),
		"customers": customer_summary(order_rows),
	}


def open_orders(customer=None, customer_order=None):
	filters = {"status": ["in", OPEN_STATUSES]}
	if customer:
		filters["customer"] = customer
	if customer_order:
		filters["name"] = customer_order
	return frappe.get_all(
		"Customer Order",
		filters=filters,
		fields=["name", "customer", "customer_po_number", "order_qty", "ship_date", "total_amount"],
		order_by="ship_date asc",
	)


def style_rates(names):
	return {
		(r.parent, r.style): flt(r.rate)
		for r in frappe.get_all(
			"Customer Order Style",
			filters={"parent": ["in", names], "parenttype": "Customer Order"},
			fields=["parent", "style", "rate"],
		)
	}


def order_progress(orders, scans, rates, today):
	"""Per order: pieces per stage, value packed, and a finish forecast from the last 7 days' packing rate."""
	week_ago = add_days(today, -6)
	out = []
	for co in orders:
		mine = [s for s in scans if s.customer_order == co.name]
		got = {k: sum(flt(s.qty) for s in mine if stage(s.operation) == k) for k in STAGES}
		packed_value = sum(flt(s.qty) * rates.get((co.name, s.style), 0) for s in mine if stage(s.operation) == "packed")
		qty = flt(co.order_qty)
		left = max(qty - got["packed"], 0)
		rate = sum(flt(s.qty) for s in mine if stage(s.operation) == "packed" and getdate(s.scanned_on) >= week_ago) / 7
		days_left = date_diff(co.ship_date, today) if co.ship_date else None
		forecast = add_days(today, int(left / rate + 0.999)) if left and rate > 0 else None
		if not left:
			health = "Done"
		elif days_left is not None and days_left < 0:
			health = "Late"
		elif co.ship_date and forecast and getdate(forecast) > getdate(co.ship_date):
			health = "At risk"
		elif co.ship_date and not forecast and days_left is not None and days_left <= 7:
			# nothing packed this week and shipping within a week
			health = "At risk"
		else:
			health = "On track"
		out.append(
			{
				"name": co.name,
				"customer": co.customer,
				"po": co.customer_po_number,
				"qty": qty,
				**got,
				"complete": min(round(got["packed"] * 100 / qty), 100) if qty else 0,
				"value": flt(co.total_amount),
				"packed_value": packed_value,
				"ship_date": str(co.ship_date) if co.ship_date else None,
				"days_left": days_left,
				"daily_rate": round(rate, 1),
				"forecast": str(forecast) if forecast else None,
				"health": health,
			}
		)
	return out


def operation_matrix(names, route, orders, scans):
	"""Per order and operation: % done. Bundle-scanned operations count scanned pcs against the order qty;
	the fabric steps before cutting (booked in kg) use their Work Orders' produced qty."""
	rows = frappe.db.sql(
		"""select customer_order, production_operation as operation, sum(qty) as qty, sum(produced_qty) as produced
		from `tabWork Order`
		where docstatus = 1 and customer_order in %(names)s and ifnull(production_operation, '') != ''
		group by customer_order, production_operation""",
		{"names": names},
		as_dict=True,
	)
	held = {}
	for h in frappe.db.sql(
		"""select customer_order, operation, sum(qty) as qty from `tabPending Stock Entry`
		where status = 'Pending' and customer_order in %(names)s group by customer_order, operation""",
		{"names": names},
		as_dict=True,
	):
		held[(h.customer_order, h.operation)] = flt(h.qty)
	for r in rows:
		r.produced = flt(r.produced) + held.get((r.customer_order, r.operation), 0)
	cells = {}
	for r in rows:
		cells.setdefault(r.customer_order, {})[r.operation] = (
			min(round(flt(r.produced) * 100 / flt(r.qty)), 100) if flt(r.qty) else 0
		)
	order_qty = {o.name: flt(o.order_qty) for o in orders}
	scanned = {}
	for s in scans:
		key = (s.customer_order, s.operation)
		scanned[key] = scanned.get(key, 0) + flt(s.qty)
	for (co, op), qty in scanned.items():
		if order_qty.get(co):
			cells.setdefault(co, {})[op] = min(round(qty * 100 / order_qty[co]), 100)
	ops = sorted({op for c in cells.values() for op in c}, key=lambda o: route.index(o) if o in route else 99)
	return {"operations": ops, "cells": cells}


def wip_aging(names, route):
	"""Bundles waiting for their next operation, by how long since their last scan."""
	rows = frappe.db.sql(
		"""select b.name, b.qty, b.next_operation, max(bo.scanned_on) as last_scan
		from `tabBundle` b join `tabBundle Operation` bo on bo.parent = b.name
		where b.status in ('Cut', 'In Production') and ifnull(b.next_operation, '') != ''
			and b.customer_order in %(names)s
		group by b.name, b.qty, b.next_operation""",
		{"names": names},
		as_dict=True,
	)
	now = now_datetime()
	ops = {}
	for r in rows:
		age = (now - get_datetime(r.last_scan)).total_seconds() / 86400
		bucket = next(label for label, limit in AGE_BUCKETS if limit is None or age < limit)
		op = ops.setdefault(
			r.next_operation, {"operation": r.next_operation, "bundles": 0, "qty": 0, **{b[0]: 0 for b in AGE_BUCKETS}}
		)
		op["bundles"] += 1
		op["qty"] += flt(r.qty)
		op[bucket] += flt(r.qty)
	return {
		"buckets": [b[0] for b in AGE_BUCKETS],
		"rows": sorted(ops.values(), key=lambda o: route.index(o["operation"]) if o["operation"] in route else 99),
	}


def daily_series(rows, from_date, days):
	values = {k: [0] * days for k in STAGES}
	for r in rows:
		key = stage(r.operation)
		i = date_diff(getdate(r.scanned_on), from_date)
		if key and 0 <= i < days:
			values[key][i] += flt(r.qty)
	return {
		"labels": [getdate(add_days(from_date, i)).strftime("%d %b") for i in range(days)],
		"series": [{"name": k.title(), "values": values[k]} for k in STAGES],
	}


def operators(rows):
	totals = {}
	for r in rows:
		key = (r.scanned_by, r.operation)
		totals[key] = totals.get(key, 0) + flt(r.qty)
	users = list({k[0] for k in totals if k[0]}) or [""]
	names = {u.name: u.full_name for u in frappe.get_all("User", filters={"name": ["in", users]}, fields=["name", "full_name"])}
	top = sorted(totals.items(), key=lambda kv: -kv[1])[:10]
	return [{"user": names.get(u) or u, "operation": op, "qty": q} for (u, op), q in top]


def hour_heatmap(rows):
	"""Pieces scanned by weekday (Mon=0) and hour."""
	grid = [[0] * 24 for _ in range(7)]
	for r in rows:
		t = get_datetime(r.scanned_on)
		grid[t.weekday()][t.hour] += flt(r.qty)
	return grid


def customer_summary(order_rows):
	out = {}
	for o in order_rows:
		c = out.setdefault(o["customer"], {"customer": o["customer"], "orders": 0, "value": 0, "packed_value": 0, "late": 0})
		c["orders"] += 1
		c["value"] += o["value"]
		c["packed_value"] += o["packed_value"]
		c["late"] += 1 if o["health"] == "Late" else 0
	return sorted(out.values(), key=lambda c: -c["value"])


def operation_store_value():
	"""Money sitting in production: stock value in the operations' stores."""
	stores = frappe.get_all("Operation", filters={"production_warehouse": ["is", "set"]}, pluck="production_warehouse")
	if not stores:
		return 0
	return flt(frappe.db.sql("select sum(stock_value) from `tabBin` where warehouse in %(w)s", {"w": stores})[0][0])


def route_order():
	ops = []
	for row in frappe.get_all(
		"BOM Operation", filters={"parenttype": "Routing"}, fields=["operation"], order_by="parent asc, idx asc"
	):
		if row.operation not in ops:
			ops.append(row.operation)
	return ops
