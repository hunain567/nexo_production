"""Daily Production (department wise): what each department produced in the date range, per production ticket
(Cutting Entry), order, style, color, team and size, against the order's quantities and what is still left.
Garment departments come from bundle scans (pcs); fabric steps before cutting from Master Production Tool (kg)."""

import frappe
from frappe import _
from frappe.utils import flt, getdate, nowdate

from nexo_production.nexo_production.page.owner_dashboard.owner_dashboard import route_order


def execute(filters=None):
	f = frappe._dict(filters or {})
	f.from_date = getdate(f.from_date or nowdate())
	f.to_date = getdate(f.to_date or f.from_date)
	rows = garment_rows(f) + fabric_rows(f)
	return columns(), with_total(rows)


def conditions(f, alias, operation_field):
	cond, values = [], {"from": f.from_date, "to": f.to_date}
	for field, column in (
		("customer", "co.customer"),
		("operation", operation_field),
		("style", f"{alias}.style"),
		("color", f"{alias}.color"),
		("size", f"{alias}.size"),
		("team", f"{alias}.team"),
	):
		if f.get(field):
			cond.append(f"{column} = %({field})s")
			values[field] = f.get(field)
	if f.customer_po:
		cond.append("(co.customer_po_number like %(po)s or co.name like %(po)s)")
		values["po"] = f"%{f.customer_po}%"
	return cond, values


def garment_rows(f):
	cond, values = conditions(f, "b", "bo.operation")
	where = " and ".join(["b.status != 'Cancelled'", "date(bo.scanned_on) between %(from)s and %(to)s"] + cond)
	scans = frappe.db.sql(
		f"""select b.cutting_entry as ticket, b.customer_order, co.customer_po_number as po, co.customer,
			b.style, b.color, b.team, b.size, bo.operation, sum(bo.qty) as qty, count(*) as bundles
		from `tabBundle Operation` bo
		join `tabBundle` b on b.name = bo.parent
		left join `tabCustomer Order` co on co.name = b.customer_order
		where {where}
		group by b.cutting_entry, b.customer_order, b.style, b.color, b.team, b.size, bo.operation""",
		values,
		as_dict=True,
	)
	if not scans:
		return []
	orders = list({s.customer_order for s in scans if s.customer_order}) or [""]
	sizes, articles, styles = {}, {}, {}
	for r in frappe.db.sql(
		"""select parent, style, color, ifnull(team, '') as team, size, qty from `tabCustomer Order Item`
		where parenttype = 'Customer Order' and parent in %s""",
		[orders],
		as_dict=True,
	):
		sizes[(r.parent, r.style, r.color, r.team, r.size)] = sizes.get((r.parent, r.style, r.color, r.team, r.size), 0) + flt(r.qty)
		articles[(r.parent, r.style, r.color, r.team)] = articles.get((r.parent, r.style, r.color, r.team), 0) + flt(r.qty)
		styles[(r.parent, r.style)] = styles.get((r.parent, r.style), 0) + flt(r.qty)
	# everything produced up to the end date, for the balance
	done = {}
	for r in frappe.db.sql(
		"""select b.customer_order, b.style, b.color, ifnull(b.team, '') as team, b.size, bo.operation, sum(bo.qty) as qty
		from `tabBundle Operation` bo join `tabBundle` b on b.name = bo.parent
		where b.status != 'Cancelled' and b.customer_order in %(orders)s and date(bo.scanned_on) <= %(to)s
		group by b.customer_order, b.style, b.color, b.team, b.size, bo.operation""",
		{"orders": orders, "to": f.to_date},
		as_dict=True,
	):
		done[(r.customer_order, r.style, r.color, r.team, r.size, r.operation)] = flt(r.qty)

	out = []
	for s in scans:
		team = s.team or ""
		size_qty = sizes.get((s.customer_order, s.style, s.color, team, s.size), 0)
		out.append(
			{
				"ticket": s.ticket,
				"customer_order": s.customer_order,
				"po": s.po,
				"customer": s.customer,
				"size": s.size,
				"style": s.style,
				"color": s.color,
				"team": s.team,
				"operation": s.operation,
				"order_qty": styles.get((s.customer_order, s.style), 0),
				"article_qty": articles.get((s.customer_order, s.style, s.color, team), 0),
				"size_qty": size_qty,
				"production_qty": flt(s.qty),
				"balance_qty": max(size_qty - done.get((s.customer_order, s.style, s.color, team, s.size, s.operation), 0), 0),
				"bundles": s.bundles,
				"uom": "Pcs",
			}
		)
	return out


def fabric_rows(f):
	if f.size or f.team or f.style:
		return []
	cond, values = conditions(f, "i", "wo.production_operation")
	cond = [c.replace("i.color", "i.fabric_color") for c in cond]
	where = " and ".join(
		[
			"se.docstatus = 1",
			"se.purpose = 'Manufacture'",
			"sed.is_finished_item = 1",
			"se.posting_date between %(from)s and %(to)s",
			"ifnull(wo.production_operation, '') != ''",
			"ifnull(se.bundle, '') = ''",
			"ifnull(se.cutting_entry, '') = ''",
		]
		+ cond
	)
	return [
		dict(r, balance_qty=max(flt(r.order_qty) - flt(r.done_qty), 0), bundles=0, size=None, style=None, team=None, article_qty=None, size_qty=None)
		for r in frappe.db.sql(
			f"""select se.master_production_tool as ticket, wo.customer_order, co.customer_po_number as po, co.customer,
				i.fabric_color as color, wo.production_operation as operation, sum(sed.transfer_qty) as production_qty,
				max(wo.qty) as order_qty, max(wo.produced_qty) as done_qty, max(sed.stock_uom) as uom
			from `tabStock Entry Detail` sed
			join `tabStock Entry` se on se.name = sed.parent
			join `tabWork Order` wo on wo.name = se.work_order
			join `tabItem` i on i.name = sed.item_code
			left join `tabCustomer Order` co on co.name = wo.customer_order
			where {where}
			group by se.master_production_tool, wo.name""",
			values,
			as_dict=True,
		)
	]


def with_total(rows):
	route = route_order()
	rows.sort(
		key=lambda r: (
			route.index(r["operation"]) if r["operation"] in route else 99,
			r.get("po") or "",
			r.get("ticket") or "",
			r.get("style") or "",
			r.get("color") or "",
			r.get("size") or "",
		)
	)
	if not rows:
		return rows
	pcs = [r for r in rows if r.get("uom") == "Pcs"]
	total = {
		"ticket": _("TOTAL"),
		"production_qty": sum(flt(r["production_qty"]) for r in pcs),
		"bundles": sum(r["bundles"] or 0 for r in pcs),
		"uom": "Pcs",
		"is_total": 1,
	}
	return rows + [total]


def columns():
	return [
		{"fieldname": "ticket", "label": _("Production Ticket"), "fieldtype": "Data", "width": 130},
		{"fieldname": "po", "label": _("Customer PO"), "fieldtype": "Data", "width": 110},
		{"fieldname": "customer_order", "label": _("Customer Order"), "fieldtype": "Link", "options": "Customer Order", "width": 130},
		{"fieldname": "size", "label": _("Size"), "fieldtype": "Link", "options": "Size", "width": 70},
		{"fieldname": "style", "label": _("Style"), "fieldtype": "Link", "options": "Style", "width": 120},
		{"fieldname": "color", "label": _("Color"), "fieldtype": "Link", "options": "Color", "width": 130},
		{"fieldname": "team", "label": _("Team"), "fieldtype": "Link", "options": "Team", "width": 100},
		{"fieldname": "operation", "label": _("Operation"), "fieldtype": "Link", "options": "Operation", "width": 120},
		{"fieldname": "order_qty", "label": _("Order Qty"), "fieldtype": "Float", "precision": 2, "width": 95},
		{"fieldname": "article_qty", "label": _("Article Qty"), "fieldtype": "Float", "precision": 2, "width": 95},
		{"fieldname": "size_qty", "label": _("Size Qty"), "fieldtype": "Float", "precision": 2, "width": 90},
		{"fieldname": "production_qty", "label": _("Production Qty"), "fieldtype": "Float", "precision": 2, "width": 115},
		{"fieldname": "balance_qty", "label": _("Balance Qty"), "fieldtype": "Float", "precision": 2, "width": 100},
		{"fieldname": "bundles", "label": _("No of Bundles"), "fieldtype": "Int", "width": 100},
		{"fieldname": "uom", "label": _("Unit"), "fieldtype": "Data", "width": 60},
	]
