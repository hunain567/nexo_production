"""Bundle Wise Production: one row per bundle, showing where it is now, when it was scanned in each operation
and how long it has been waiting since its last scan."""

import frappe
from frappe import _
from frappe.utils import cint, date_diff, getdate, nowdate

from nexo_production.nexo_production.page.owner_dashboard.owner_dashboard import route_order

LATE_DAYS = 3


def execute(filters=None):
	f = frappe._dict(filters or {})
	bundles = get_bundles(f)
	scans = get_scans([b.name for b in bundles])
	ops = operations(bundles, scans)
	today = getdate(nowdate())
	rows = []
	for b in bundles:
		done = scans.get(b.name, {})
		last_on = max(done.values()) if done else None
		row = dict(b)
		row["bundle_of"] = f"{b.bundle_no or ''} / {b.of or ''}"
		row["now_at"] = _("Completed") if b.status == "Completed" else (b.next_operation or b.last_operation)
		row["last_scan"] = last_on
		row["days_waiting"] = date_diff(today, getdate(last_on)) if last_on and b.status != "Completed" else None
		for i, op in enumerate(ops):
			row[f"op_{i}"] = done.get(op)
		rows.append(row)
	if f.late_only:
		rows = [r for r in rows if (r["days_waiting"] or 0) > LATE_DAYS]
	return columns(ops), rows, None, chart(rows, ops), summary(rows)


def get_bundles(f):
	cond, values = ["b.status != 'Cancelled'"], {}
	for field, column in (
		("customer", "co.customer"),
		("customer_order", "b.customer_order"),
		("style", "b.style"),
		("color", "b.color"),
		("size", "b.size"),
		("team", "b.team"),
		("status", "b.status"),
		("cutting_entry", "b.cutting_entry"),
	):
		if f.get(field):
			cond.append(f"{column} = %({field})s")
			values[field] = f.get(field)
	if f.now_at:
		cond.append("b.next_operation = %(now_at)s and b.status != 'Completed'")
		values["now_at"] = f.now_at
	if f.customer_po:
		cond.append("(co.customer_po_number like %(po)s or co.name like %(po)s)")
		values["po"] = f"%{f.customer_po}%"
	if f.from_date:
		cond.append("date(b.creation) >= %(from)s")
		values["from"] = f.from_date
	if f.to_date:
		cond.append("date(b.creation) <= %(to)s")
		values["to"] = f.to_date
	bundles = frappe.db.sql(
		f"""select b.name as bundle, b.name, b.bundle_no, b.cutting_entry, b.customer_order, co.customer_po_number as po,
			co.customer, b.style, b.color, b.team, b.size, b.qty, b.status, b.last_operation, b.next_operation
		from `tabBundle` b
		left join `tabCustomer Order` co on co.name = b.customer_order
		where {" and ".join(cond)}
		order by b.customer_order, b.style, b.color, b.size, b.creation""",
		values,
		as_dict=True,
	)
	# how many bundles that color / team / size was cut into, for "Bundle 2 / 5"
	counts = {}
	for b in bundles:
		key = (b.cutting_entry or b.customer_order, b.style, b.color, b.team, b.size)
		counts[key] = max(counts.get(key, 0), cint(b.bundle_no))
	for b in bundles:
		b.of = counts[(b.cutting_entry or b.customer_order, b.style, b.color, b.team, b.size)]
	return bundles


def get_scans(names):
	scans = {}
	if not names:
		return scans
	for r in frappe.db.sql(
		"""select parent, operation, min(scanned_on) as scanned_on from `tabBundle Operation`
		where parenttype = 'Bundle' and parent in %s group by parent, operation""",
		[names],
		as_dict=True,
	):
		scans.setdefault(r.parent, {})[r.operation] = r.scanned_on
	return scans


def operations(bundles, scans):
	"""Operation columns in route order, only the ones these bundles go through."""
	used = {op for done in scans.values() for op in done} | {b.next_operation for b in bundles if b.next_operation}
	route = route_order()
	return [op for op in route if op in used] + sorted(op for op in used if op not in route)


def chart(rows, ops):
	waiting = {}
	for r in rows:
		if r["status"] != "Completed" and r["now_at"]:
			waiting[r["now_at"]] = waiting.get(r["now_at"], 0) + 1
	labels = [op for op in ops if op in waiting]
	if not labels:
		return None
	return {
		"data": {"labels": labels, "datasets": [{"name": _("Bundles waiting"), "values": [waiting[op] for op in labels]}]},
		"type": "bar",
		"colors": ["#25826b"],
		"barOptions": {"spaceRatio": 0.4},
	}


def summary(rows):
	if not rows:
		return []
	done = [r for r in rows if r["status"] == "Completed"]
	late = [r for r in rows if (r["days_waiting"] or 0) > LATE_DAYS]
	return [
		{"label": _("Bundles"), "value": len(rows), "indicator": "Blue", "datatype": "Int"},
		{"label": _("Pieces"), "value": sum(cint(r["qty"]) for r in rows), "indicator": "Blue", "datatype": "Int"},
		{"label": _("Completed"), "value": len(done), "indicator": "Green", "datatype": "Int"},
		{"label": _("In Production"), "value": len(rows) - len(done), "indicator": "Orange", "datatype": "Int"},
		{"label": _("Waiting over {0} days").format(LATE_DAYS), "value": len(late), "indicator": "Red" if late else "Green", "datatype": "Int"},
	]


def columns(ops):
	cols = [
		{"fieldname": "bundle", "label": _("Bundle"), "fieldtype": "Link", "options": "Bundle", "width": 115},
		{"fieldname": "bundle_of", "label": _("Bundle #"), "fieldtype": "Data", "width": 75},
		{"fieldname": "po", "label": _("Customer PO"), "fieldtype": "Data", "width": 105},
		{"fieldname": "customer_order", "label": _("Customer Order"), "fieldtype": "Link", "options": "Customer Order", "width": 125},
		{"fieldname": "style", "label": _("Style"), "fieldtype": "Link", "options": "Style", "width": 100},
		{"fieldname": "color", "label": _("Color"), "fieldtype": "Link", "options": "Color", "width": 100},
		{"fieldname": "team", "label": _("Team"), "fieldtype": "Link", "options": "Team", "width": 90},
		{"fieldname": "size", "label": _("Size"), "fieldtype": "Link", "options": "Size", "width": 60},
		{"fieldname": "qty", "label": _("Qty"), "fieldtype": "Int", "width": 55},
		{"fieldname": "status", "label": _("Status"), "fieldtype": "Data", "width": 105},
		{"fieldname": "now_at", "label": _("Now At"), "fieldtype": "Data", "width": 110},
	]
	cols += [{"fieldname": f"op_{i}", "label": op, "fieldtype": "Datetime", "width": 125} for i, op in enumerate(ops)]
	cols += [
		{"fieldname": "days_waiting", "label": _("Days Waiting"), "fieldtype": "Int", "width": 95},
		{"fieldname": "cutting_entry", "label": _("Cutting Entry"), "fieldtype": "Link", "options": "Cutting Entry", "width": 110},
	]
	return cols
