"""Order Status: where every order is. Per order the steps from confirming it to packing, like the tracking
of a parcel: what is done, what is going on now and what is left; and the same per style."""

import frappe
from frappe import _
from frappe.utils import cint, date_diff, flt, nowdate

from nexo_production.nexo_production.doctype.customer_order.customer_order import production_status

SHIPPED_LIMIT = 30


@frappe.whitelist()
def get_data(shipped=0):
	fields = ["name", "customer", "customer_name", "customer_po_number", "status", "order_date", "ship_date",
		"order_qty", "sales_order", "production_plan", "work_orders"]
	orders = frappe.get_list(
		"Customer Order",
		filters={"status": ["in", ("Draft", "Confirmed", "In Production")]},
		fields=fields,
		order_by="ship_date is null, ship_date asc, order_date asc",
		limit=0,
	)
	if cint(shipped):
		orders += frappe.get_list(
			"Customer Order", filters={"status": "Shipped"}, fields=fields, order_by="ship_date desc", limit=SHIPPED_LIMIT
		)
	look = Lookup(orders)
	return {"orders": [order_row(o, look) for o in orders]}


class Lookup:
	"""What the orders need from other documents, read once for all of them."""

	def __init__(self, orders):
		names = [o.name for o in orders] or [""]
		self.styles = {}
		for r in frappe.get_all(
			"Customer Order Style",
			filters={"parent": ["in", names], "parenttype": "Customer Order"},
			fields=["parent", "style", "total_qty", "plm"],
			order_by="idx",
		):
			self.styles.setdefault(r.parent, []).append(r)
		rows = [r for group in self.styles.values() for r in group]
		self.style = {
			s.name: s
			for s in frappe.get_all(
				"Style", filters={"name": ["in", [r.style for r in rows] or [""]]}, fields=["name", "style_name", "image"]
			)
		}
		self.with_skus = set(
			frappe.get_all(
				"PLM SKU",
				filters={"parent": ["in", [r.plm for r in rows if r.plm] or [""]], "parenttype": "PLM"},
				pluck="parent",
				distinct=True,
			)
		)
		self.docstatus = {}
		for doctype, field in (("Sales Order", "sales_order"), ("Production Plan", "production_plan")):
			made = [o[field] for o in orders if o[field]]
			for d in frappe.get_all(doctype, filters={"name": ["in", made or [""]]}, fields=["name", "docstatus"]):
				self.docstatus[(doctype, d.name)] = d.docstatus


def order_row(o, look):
	rows = look.styles.get(o.name, [])
	styles = [
		{
			"style": r.style,
			"style_name": (look.style.get(r.style) or {}).get("style_name"),
			"image": (look.style.get(r.style) or {}).get("image"),
			"qty": flt(r.total_qty),
			"plm": r.plm,
			"operations": [],
		}
		for r in rows
	]
	totals = {"finished": 0, "cut": 0}
	if o.status != "Draft":
		status = production_status(o.name)
		totals = status["totals"]
		made = {s["style"]: s for s in status["styles"]}
		for s in styles:
			p = made.get(s["style"]) or {}
			s.update(
				operations=p.get("operations") or [], finished=p.get("finished") or 0, not_cut=p.get("not_cut") or 0,
				pct=average([op["pct"] for op in p.get("operations") or []]),
			)

	operations = merge_operations(styles)
	started = any(op["pct"] or op["done"] for op in operations)
	finished = bool(operations) and all(op["state"] == "done" for op in operations)
	steps = planning_steps(o, rows, look, started) + operations
	shipped = o.status == "Shipped"
	if shipped:
		for step in steps:
			step["state"] = "done"
		group, now = "shipped", _("Shipped")
	else:
		group = "ready" if finished else "production" if started else "not_started"
		now = mark_now(steps, finished, started)

	return {
		"name": o.name,
		"po": o.customer_po_number,
		"customer": o.customer_name or o.customer,
		"status": o.status,
		"qty": flt(o.order_qty),
		"finished": flt(totals["finished"]),
		"order_date": str(o.order_date or ""),
		"ship_date": str(o.ship_date or ""),
		"days_left": date_diff(o.ship_date, nowdate()) if o.ship_date else None,
		"late": bool(o.ship_date and not shipped and date_diff(o.ship_date, nowdate()) < 0),
		"group": group,
		"now": now,
		"pct": 100 if shipped else average([op["pct"] for op in operations]),
		"steps": steps,
		"styles": styles,
	}


def average(values):
	# rounded down: 100% only when everything is done
	return int(sum(values) / len(values)) if values else 0


def merge_operations(styles):
	"""The operations of all the order's styles as one line of steps, each as far as its styles are on average."""
	merged = {}
	for s in styles:
		before = None
		for op in s["operations"]:
			name = op["operation"]
			if name not in merged:
				merged[name] = {"label": name, "rows": [], "after": before}
			merged[name]["rows"].append((op, s["qty"] or 1))
			before = name

	# an operation only a later style has goes right after the one it follows in that style
	names = []
	for name, m in merged.items():
		at = names.index(m["after"]) + 1 if m["after"] in names else (0 if m["after"] is None and names else len(names))
		names.insert(at, name)

	out = []
	for name in names:
		rows = merged[name]["rows"]
		weight = sum(qty for _op, qty in rows)
		all_done = all(op["pct"] >= 100 for op, _qty in rows)
		pct = 100 if all_done else min(int(sum(op["pct"] * qty for op, qty in rows) / weight), 99)
		pieces = all(op["stage"] != "fabric" for op, _qty in rows)
		done = sum(flt(op["done"]) for op, _qty in rows)
		dates = sorted(op["last_on"] for op, _qty in rows if op.get("last_on"))
		started = sorted(op["first_on"] for op, _qty in rows if op.get("first_on"))
		out.append(
			{
				"label": name,
				"kind": "operation",
				"pct": pct,
				"done": done,
				"state": "done" if all_done else "now" if pct or done else "todo",
				# fabric is in kg: a percentage says more than the weight
				"note": f"{done:g} / {sum(flt(op['of']) for op, _qty in rows):g}" if pieces else f"{pct}%",
				"date": dates[-1] if all_done and dates else started[0] if started else None,
				"outsourced": all(op["type"] == "Outsourced" for op, _qty in rows),
			}
		)
	return out


def planning_steps(o, rows, look, started):
	"""Confirm, PLM, Sales Order, Production Plan and Work Orders. Once production has started, one that was
	never made is only left out, not something to wait for."""

	def step(label, done, action, note=None):
		state = "done" if done else "skip" if started else "todo"
		return {"label": label, "kind": "planning", "note": note, "state": state, "action": action}

	def document(doctype, name):
		docstatus = look.docstatus.get((doctype, name)) if name else None
		draft = docstatus == 0
		action = _("Submit {0}") if draft else _("Create {0}")
		return step(_(doctype), docstatus == 1, action.format(_(doctype)), _("Draft") if draft else None)

	plms = [r for r in rows if r.plm]
	with_skus = [r for r in plms if r.plm in look.with_skus]
	if rows and len(plms) < len(rows):
		plm_action, plm_note = _("Create PLM"), f"{len(plms)} / {len(rows)}"
	else:
		plm_action = _("Create > SKUs in PLM")
		plm_note = f"{len(with_skus)} / {len(rows)}" if len(with_skus) < len(rows) else None
	return [
		step(_("Confirmed"), o.status != "Draft", _("Confirm Order")),
		step(_("PLM"), rows and len(with_skus) == len(rows), plm_action, plm_note),
		document("Sales Order", o.sales_order),
		document("Production Plan", o.production_plan),
		step(_("Work Orders"), cint(o.work_orders) > 0, _("Create Work Orders")),
	]


def mark_now(steps, finished, started):
	"""The steps going on now, in words. When nothing is, the first one left becomes the step of now."""
	if finished:
		return _("Ready to Ship")
	going = [s["label"] for s in steps if s["state"] == "now"]  # more than one can go on at a time
	if going:
		return ", ".join(going)
	left = next((s for s in steps if s["state"] == "todo"), None)
	if not left:
		return _("In Production") if started else _("Add operations in the PLM")
	left["state"] = "now"
	return left.get("action") or _("Waiting for {0}").format(left["label"])
