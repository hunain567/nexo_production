"""Daily Production Report: one day of production per department, compared with the day before and the
last 7 days, hour by hour, per order and style (with picture), per operator, plus the fabric steps (kg)
and a 14-day trend. Garment operations come from bundle scans; fabric steps from Work Order Manufacture entries."""

import frappe
from frappe.utils import add_days, flt, get_datetime, getdate, nowdate

from nexo_production.nexo_production.page.owner_dashboard.owner_dashboard import route_order

TREND_DAYS = 14


@frappe.whitelist()
def get_data(date=None, customer=None):
	day = getdate(date or nowdate())
	start = add_days(day, -(TREND_DAYS - 1))
	values = {"start": start, "end": day}
	customer_condition = ""
	if customer:
		customer_condition = " and co.customer = %(customer)s"
		values["customer"] = customer

	scans = frappe.db.sql(
		f"""select bo.operation, bo.qty, bo.scanned_on, bo.scanned_by, b.name as bundle, b.customer_order, b.style,
			co.customer, co.customer_name, co.customer_po_number as po
		from `tabBundle Operation` bo
		join `tabBundle` b on b.name = bo.parent
		left join `tabCustomer Order` co on co.name = b.customer_order
		where b.status != 'Cancelled' and date(bo.scanned_on) between %(start)s and %(end)s{customer_condition}""",
		values,
		as_dict=True,
	)
	for s in scans:
		s.date = getdate(s.scanned_on)
	today = [s for s in scans if s.date == day]
	yesterday = [s for s in scans if s.date == add_days(day, -1)]
	week = [s for s in scans if add_days(day, -7) <= s.date < day]

	route = route_order()
	fabric = fabric_today(day, customer)
	used = {s.operation for s in scans}
	ops = [op for op in route if op in used] + sorted(used - set(route))

	def total(rows, op):
		return sum(flt(r.qty) for r in rows if r.operation == op)

	departments = []
	for op in ops:
		mine = [r for r in today if r.operation == op]
		departments.append(
			{
				"operation": op,
				"today": total(today, op),
				"yesterday": total(yesterday, op),
				"avg7": round(total(week, op) / 7, 1),
				"bundles": len(mine),
				"operators": len({r.scanned_by for r in mine if r.scanned_by}),
				"orders": len({r.customer_order for r in mine}),
			}
		)

	hourly = {op: [0] * 24 for op in ops}
	for r in today:
		hourly[r.operation][get_datetime(r.scanned_on).hour] += flt(r.qty)
	hours = [h for h in range(24) if any(hourly[op][h] for op in ops)]
	first, last = (min(hours), max(hours)) if hours else (8, 18)
	hour_range = list(range(min(first, 8), max(last, 18) + 1))

	trend_labels, trend = [], {op: [] for op in ops}
	for i in range(TREND_DAYS):
		d = add_days(start, i)
		trend_labels.append(getdate(d).strftime("%d %b"))
		for op in ops:
			trend[op].append(sum(flt(r.qty) for r in scans if r.date == getdate(d) and r.operation == op))

	fabric_ops = sorted({r.operation for r in fabric}, key=lambda o: route.index(o) if o in route else 99)
	fabric_cards = []
	for op in fabric_ops:
		styles = {}
		for r in fabric:
			if r.operation == op:
				st = styles.setdefault((r.customer_order, r.style), {"style": r.style, "po": r.po, "colors": []})
				if r.color and r.color not in st["colors"]:
					st["colors"].append(r.color)
		fabric_cards.append({"operation": op, "styles": list(styles.values())})

	return {
		"date": str(day),
		"operations": ops,
		"fabric_cards": fabric_cards,
		"departments": departments,
		"total_today": sum(flt(r.qty) for r in today),
		"hourly": {"hours": hour_range, "series": [{"name": op, "values": [hourly[op][h] for h in hour_range]} for op in ops]},
		"orders": order_rows(today, ops, day, fabric),
		"operators": operator_rows(today),
		"trend": {"labels": trend_labels, "series": [{"name": op, "values": trend[op]} for op in ops]},
	}


def order_rows(today, ops, day, fabric):
	"""Per order and style worked on today: the fabric steps' status (done or not, and when), pieces per
	operation today, and how far each operation is overall."""
	from nexo_production.nexo_production.doctype.customer_order.customer_order import fabric_progress
	from nexo_production.production import plm_route

	keys = sorted({(r.customer_order, r.style) for r in today + fabric if r.customer_order and r.style})
	if not keys:
		return []
	orders = list({k[0] for k in keys})
	overall = {}
	for r in frappe.db.sql(
		"""select b.customer_order, b.style, bo.operation, sum(bo.qty) as qty
		from `tabBundle Operation` bo join `tabBundle` b on b.name = bo.parent
		where b.status != 'Cancelled' and b.customer_order in %(orders)s and date(bo.scanned_on) <= %(day)s
		group by b.customer_order, b.style, bo.operation""",
		{"orders": orders, "day": day},
		as_dict=True,
	):
		overall[(r.customer_order, r.style, r.operation)] = flt(r.qty)
	qty = {
		(r.parent, r.style): flt(r.total_qty)
		for r in frappe.get_all(
			"Customer Order Style", filters={"parent": ["in", orders], "parenttype": "Customer Order"}, fields=["parent", "style", "total_qty"]
		)
	}
	styles = {
		s.name: s for s in frappe.get_all("Style", filters={"name": ["in", list({k[1] for k in keys})]}, fields=["name", "style_name", "image"])
	}
	info = {r.customer_order: r for r in fabric + today}
	plms = {
		(r.customer_order, r.style): r.name
		for r in frappe.get_all("PLM", filters={"customer_order": ["in", orders]}, fields=["name", "customer_order", "style"])
	}
	out = []
	for co, style in keys:
		mine = [r for r in today if r.customer_order == co and r.style == style]
		st = styles.get(style) or frappe._dict()
		order_qty = qty.get((co, style), 0)
		cells = {}
		for op in ops:
			done = overall.get((co, style, op), 0)
			cells[op] = {
				"today": sum(flt(r.qty) for r in mine if r.operation == op),
				"done": done,
				"pct": min(round(done * 100 / order_qty), 100) if order_qty else 0,
			}
		steps = []
		if plms.get((co, style)):
			plm = frappe.get_doc("PLM", plms[(co, style)])
			for step in plm_route(plm):
				if step.stage != "fabric":
					continue
				w = fabric_progress(co, plm, step.operation)
				pct = min(round(flt(w.produced) * 100 / flt(w.qty)), 100) if w and flt(w.qty) else 0
				steps.append(
					{
						"operation": step.operation,
						"status": "Done" if pct >= 100 else "In Progress" if pct else "Pending",
						"on": str(getdate(w.last_on)) if w and w.last_on else None,
						"today": any(r.operation == step.operation and r.customer_order == co and r.style == style for r in fabric),
					}
				)
		last = next((op for op in reversed(ops) if overall.get((co, style, op))), None)
		out.append(
			{
				"customer_order": co,
				"customer": info[co].customer_name or info[co].customer,
				"po": info[co].po,
				"style": style,
				"style_name": st.style_name,
				"image": st.image,
				"qty": order_qty,
				"today": sum(flt(r.qty) for r in mine),
				"fabric": steps,
				"cells": cells,
				"finished_pct": cells[ops[-1]]["pct"] if ops else 0,
				"latest": last,
			}
		)
	out.sort(key=lambda r: -r["today"])
	return out


def operator_rows(today):
	totals = {}
	for r in today:
		key = (r.scanned_by or "", r.operation)
		t = totals.setdefault(key, {"qty": 0, "bundles": 0, "first": r.scanned_on, "last": r.scanned_on})
		t["qty"] += flt(r.qty)
		t["bundles"] += 1
		t["first"] = min(t["first"], r.scanned_on)
		t["last"] = max(t["last"], r.scanned_on)
	users = list({k[0] for k in totals if k[0]}) or [""]
	names = {u.name: u.full_name for u in frappe.get_all("User", filters={"name": ["in", users]}, fields=["name", "full_name"])}
	return sorted(
		(
			{
				"user": names.get(u) or u or "-",
				"operation": op,
				"qty": t["qty"],
				"bundles": t["bundles"],
				"from": get_datetime(t["first"]).strftime("%H:%M"),
				"to": get_datetime(t["last"]).strftime("%H:%M"),
			}
			for (u, op), t in totals.items()
		),
		key=lambda r: -r["qty"],
	)


def fabric_today(day, customer=None):
	"""Fabric steps (before cutting) booked on the day, per order, style and color. Fabric SKUs carry no style,
	so the style comes from the PLM the SKU belongs to."""
	values = {"day": day}
	condition = ""
	if customer:
		condition = " and co.customer = %(customer)s"
		values["customer"] = customer
	return frappe.db.sql(
		f"""select distinct wo.production_operation as operation, wo.customer_order, p.style, i.fabric_color as color,
			co.customer, co.customer_name, co.customer_po_number as po
		from `tabStock Entry Detail` sed
		join `tabStock Entry` se on se.name = sed.parent
		join `tabWork Order` wo on wo.name = se.work_order
		join `tabItem` i on i.name = sed.item_code
		join `tabPLM SKU` ps on ps.item = sed.item_code and ps.parenttype = 'PLM'
		join `tabPLM` p on p.name = ps.parent and p.customer_order = wo.customer_order
		left join `tabCustomer Order` co on co.name = wo.customer_order
		where se.docstatus = 1 and se.purpose = 'Manufacture' and sed.is_finished_item = 1 and se.posting_date = %(day)s
			and ifnull(wo.production_operation, '') != '' and ifnull(se.bundle, '') = '' and ifnull(se.cutting_entry, '') = ''{condition}""",
		values,
		as_dict=True,
	)
