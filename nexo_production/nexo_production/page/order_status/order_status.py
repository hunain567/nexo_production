"""Order Status: every customer order on one screen, with its production route as defined in its PLMs.

The list is worked out on the server for all open orders at once with a fixed number of queries (no query per
order), then filtered, sorted and sent a page at a time. An order's full detail is read only when it is opened."""

import frappe
from frappe import _
from frappe.utils import cint, date_diff, flt, getdate, nowdate

from nexo_production.nexo_production.doctype.customer_order.customer_order import production_status
from nexo_production.nexo_production.doctype.plm.plm import operation_stages
from nexo_production.piece_progress import done_by_style, waiting_pieces
from nexo_production.production import held_qty

OPEN = ("Draft", "Confirmed", "In Production")
PAGE = 20
PAGE_LENGTHS = (20, 100, 500, 2500)
RISK_DAYS = 7  # an unfinished order shipping within this many days is at risk
RISK_BEHIND = 25  # or one this many % behind where it should be by now (straight line from PO Date to Ship Date)
FIELDS = ["name", "customer", "customer_name", "customer_po_number", "status", "order_date", "ship_date", "order_qty",
	"sales_order", "production_plan", "work_orders", "modified", "creation", "order_category", "urgent"]
# what the list can be sorted by: a Customer Order field, or progress (worked out per order)
SORT_FIELDS = ("ship_date", "modified", "customer_po_number", "name", "creation", "customer_name", "order_date", "status",
	"order_category", "progress")


def sort_orders(orders, raw, field, descending):
	"""Sort the rows by a field of their Customer Order (or by progress). Orders without a value go last
	either way, so blank Ship Dates do not crowd the top."""
	value = (lambda o: o["pct"]) if field == "progress" else (lambda o: raw[o["name"]].get(field))
	filled = [o for o in orders if value(o) not in (None, "")]
	empty = [o for o in orders if value(o) in (None, "")]
	text = lambda v: v.casefold() if isinstance(v, str) else v  # A-Z like the list view, whatever the case
	filled.sort(key=lambda o: (text(value(o)), o["name"]), reverse=descending)
	return filled + empty


@frappe.whitelist()
def get_data(search=None, customer=None, status=None, schedule=None, sort="ship_date", sort_order="asc", filters=None,
	shipped=0, start=0, focus=None, page_length=None):
	start = cint(start)
	# the page lengths of a doctype list: 20, 100, 500 or 2500 orders at a time
	page_size = cint(page_length) if cint(page_length) in PAGE_LENGTHS else PAGE
	sort = sort if sort in SORT_FIELDS else "ship_date"
	descending = sort_order == "desc"
	shipped_order = "{0} {1}".format("ship_date" if sort == "progress" else sort, "desc" if descending else "asc")
	common = base_filters(search, customer)
	# the Filter button: standard [doctype, field, operator, value] filters, checked by get_list
	common["filters"] += [f for f in (frappe.parse_json(filters) or []) if isinstance(f, list | tuple)]

	docs = frappe.get_list("Customer Order", fields=FIELDS, limit=0,
		# "not in" also takes orders whose status was never set (old imports): they are drafts
		filters=[["status", "not in", ("Shipped", "Cancelled")]] + common["filters"], or_filters=common["or_filters"])
	raw = {d.name: d for d in docs}
	opened = rows_for(docs)
	counts = {
		"all": len(opened),
		"draft": sum(o["group"] == "draft" for o in opened),
		"urgent": sum(o["urgent"] for o in opened),
		"not_started": sum(o["group"] == "not_started" for o in opened),
		"production": sum(o["group"] == "production" for o in opened),
		"ready": sum(o["group"] == "ready" for o in opened),
		"late": sum(o["schedule"] == "late" for o in opened),
		"risk": sum(o["schedule"] == "risk" for o in opened),
	}

	only_shipped = status == "shipped"
	shown = [] if only_shipped else [
		o for o in opened
		if (not status or o["group"] == status or (status == "urgent" and o["urgent"]))
		and (not schedule or o["schedule"] == schedule)
	]
	shown = sort_orders(shown, raw, sort, descending)
	if sort == "ship_date" and not descending:
		shown.sort(key=lambda o: -o["urgent"])  # urgent orders on top; the sort keeps the rest in place
	if focus and not start:  # an order just added from this page comes first, so it is seen
		shown.sort(key=lambda o: o["name"] != focus)
	page = shown[start : start + page_size]

	with_shipped = only_shipped or (cint(shipped) and not status and not schedule)
	shipped_total = 0
	if with_shipped:
		shipped_filters = [["status", "=", "Shipped"]] + common["filters"]
		shipped_total = frappe.get_list("Customer Order", fields=["count(name) as n"], filters=shipped_filters,
			or_filters=common["or_filters"])[0].n
		room = page_size - len(page)
		if room > 0:
			page += rows_for(frappe.get_list("Customer Order", fields=FIELDS, filters=shipped_filters,
				or_filters=common["or_filters"], order_by=shipped_order, start=max(start - len(shown), 0), page_length=room))
	counts["shipped"] = shipped_total

	total = len(shown) + shipped_total
	return {"orders": page, "total": total, "more": start + len(page) < total, "counts": counts}


def base_filters(search, customer):
	filters, or_filters = [], []
	if customer:
		filters.append(["customer", "=", customer])
	text = (search or "").strip()
	if text:
		like = f"%{text}%"
		styles = frappe.get_all("Style", filters={"style_name": ["like", like]}, pluck="name", limit=200)
		parents = frappe.get_all(
			"Customer Order Style",
			filters={"parenttype": "Customer Order"},
			or_filters=[["style", "like", like]] + ([["style", "in", styles]] if styles else []),
			pluck="parent",
			limit=1000,
		)
		or_filters = [["customer_po_number", "like", like], ["name", "like", like], ["customer_name", "like", like]]
		if parents:
			or_filters.append(["name", "in", list(set(parents))])
	return {"filters": filters, "or_filters": or_filters}


def rows_for(orders):
	if not orders:
		return []
	look = Lookup(orders)
	return [order_row(o, look) for o in orders]


class Lookup:
	"""Everything the orders' rows need from other documents, read once for all of them."""

	def __init__(self, orders):
		names = [o.name for o in orders]
		self.styles = {}
		for r in frappe.get_all(
			"Customer Order Style",
			filters={"parent": ["in", names], "parenttype": "Customer Order"},
			fields=["parent", "style", "total_qty", "plm"],
			order_by="idx",
		):
			self.styles.setdefault(r.parent, []).append(r)
		self.teams = {}
		for r in frappe.get_all("Customer Order Item", filters={"parent": ["in", names], "parenttype": "Customer Order",
			"team": ["is", "set"], "exclude_team": 0}, fields=["distinct parent", "team"], order_by="team"):
			self.teams.setdefault(r.parent, []).append(r.team)
		rows = [r for group in self.styles.values() for r in group]
		plms = list({r.plm for r in rows if r.plm}) or [""]

		self.style = {
			s.name: s
			for s in frappe.get_all("Style", filters={"name": ["in", list({r.style for r in rows}) or [""]]},
				fields=["name", "style_name", "image"])
		}
		# the route of each PLM: its Operations tab, in order
		self.route = {}
		for r in frappe.get_all("PLM Operation", filters={"parent": ["in", plms], "parenttype": "PLM"},
			fields=["parent", "operation", "operation_type"], order_by="parent, idx"):
			if r.operation:
				self.route.setdefault(r.parent, []).append(r)
		self.with_skus = set(frappe.get_all("PLM SKU", filters={"parent": ["in", plms], "parenttype": "PLM"},
			pluck="parent", distinct=True))

		values = {"names": names}
		# pieces from Cutting on: bundle scans or quantity bookings, whichever way the order is booked
		self.scanned = {key: flt(d.qty) for key, d in done_by_style(names).items()}
		# where the cut pieces are lying now: open bundles by the department they wait for, or for orders
		# booked by quantity what one department has finished and the next has not
		self.lying = {}
		for r in frappe.db.sql(
			"""select customer_order, next_operation as operation, sum(qty) as qty from `tabBundle`
			where customer_order in %(names)s and status not in ('Cancelled', 'Completed')
				and ifnull(next_operation, '') != ''
			group by customer_order, next_operation""",
			values,
			as_dict=True,
		):
			self.lying.setdefault(r.customer_order, {})[r.operation] = flt(r.qty)
		for (co, _style, op), qty in waiting_pieces(names).items():
			ops = self.lying.setdefault(co, {})
			ops[op] = ops.get(op, 0) + qty
		# fabric steps before Cutting (booked in kg, not scanned): their SKUs' in-house Work Orders and
		# outsourced subcontracting POs / orders of the order, as fabric_progress reads them for one order
		fabric_ops = {}
		for plm, route in self.route.items():
			for op, stage in zip(route, operation_stages([x.operation for x in route])):
				if stage == "fabric":
					fabric_ops.setdefault(plm, set()).add(op.operation)
		self.fabric_items = {}
		if fabric_ops:
			for r in frappe.get_all(
				"PLM SKU",
				filters={"parent": ["in", list(fabric_ops)], "parenttype": "PLM",
					"operation": ["in", list({o for ops in fabric_ops.values() for o in ops})]},
				fields=["parent", "operation", "item"],
				distinct=True,
			):
				if r.item and r.operation in fabric_ops[r.parent]:
					self.fabric_items.setdefault((r.parent, r.operation), set()).add(r.item)
		items = list({i for group in self.fabric_items.values() for i in group})
		self.booked = {}
		if items:
			values["items"] = items
			for kind, sql in (
				("wo", """select customer_order, production_item as item, sum(qty) as qty, sum(produced_qty) as done
					from `tabWork Order` where docstatus = 1 and customer_order in %(names)s and production_item in %(items)s
					group by customer_order, production_item"""),
				("sco", """select po.customer_order, sci.item_code as item, sum(sci.qty) as qty, sum(sci.received_qty) as done
					from `tabSubcontracting Order Item` sci
					join `tabSubcontracting Order` sco on sco.name = sci.parent
					join `tabPurchase Order` po on po.name = sco.purchase_order
					where sco.docstatus = 1 and po.customer_order in %(names)s and sci.item_code in %(items)s
					group by po.customer_order, sci.item_code"""),
				("po", """select po.customer_order, poi.fg_item as item, sum(poi.fg_item_qty) as qty, 0 as done
					from `tabPurchase Order Item` poi join `tabPurchase Order` po on po.name = poi.parent
					where po.docstatus = 1 and po.customer_order in %(names)s and poi.fg_item in %(items)s
					group by po.customer_order, poi.fg_item"""),
			):
				for r in frappe.db.sql(sql, values, as_dict=True):
					f = self.booked.setdefault((r.customer_order, r.item), {})
					f[kind] = flt(r.qty)
					f[kind + "_done"] = flt(r.done)
			# booked and waiting for its Stock Entry counts as done
			for (co, item), qty in held_qty(names).items():
				if item in items:
					f = self.booked.setdefault((co, item), {})
					f["wo_done"] = f.get("wo_done", 0) + qty

	def fabric(self, customer_order, plm, operation):
		"""Planned and done qty of a fabric step for the order: in-house qty plus the outsourced qty
		(the PO or its Subcontracting Order, whichever is more)."""
		got = [self.booked.get((customer_order, i)) or {} for i in self.fabric_items.get((plm, operation), ())]
		total = lambda key: sum(g.get(key, 0) for g in got)
		return total("wo") + max(total("po"), total("sco")), total("wo_done") + total("sco_done")


def style_operations(o, r, look):
	"""The style's PLM route, each operation with how far it is (as production_status works it out)."""
	route = look.route.get(r.plm) or []
	qty = flt(r.total_qty)
	ops = []
	for op, stage in zip(route, operation_stages([x.operation for x in route])):
		if stage == "fabric":
			planned, done = look.fabric(o.name, r.plm, op.operation)
			pct = min(round(done * 100 / planned), 100) if planned else 0
			ops.append({"operation": op.operation, "stage": stage, "type": op.operation_type, "done": done,
				"of": planned, "pct": pct})
		else:
			done = look.scanned.get((o.name, r.style, op.operation), 0)
			ops.append({"operation": op.operation, "stage": stage, "type": op.operation_type, "done": done,
				"of": qty, "pct": min(round(done * 100 / qty), 100) if qty else 0})
	cut = next((x["done"] for x in ops if x["stage"] != "fabric"), 0)
	for x in ops:
		# a fabric step with nothing booked: cutting can't start before it, so it is at least as far
		if x["stage"] == "fabric" and not x["of"] and cut and qty:
			x["pct"] = min(round(cut * 100 / qty), 100)
	return ops


def order_row(o, look):
	o.status = o.status or "Draft"
	rows = look.styles.get(o.name, [])
	shipped = o.status == "Shipped"
	styles = []
	for r in rows:
		ops = style_operations(o, r, look)
		if o.status == "Draft":  # nothing counts before the order is confirmed
			ops = [dict(x, pct=0, done=0) for x in ops]
		styles.append({"qty": flt(r.total_qty) or 1, "operations": ops})
	operations = merge_operations(styles)
	if shipped:
		for op in operations:
			op.update(state="done", pct=100)
	started = any(op["pct"] or op["done"] for op in operations)
	finished = bool(operations) and all(op["state"] == "done" for op in operations)
	pct = 100 if shipped else average([op["pct"] for op in operations])
	confirmed = o.status != "Draft"
	route = [{"label": _("Confirmed") if confirmed else _("Draft"), "state": "done" if confirmed else "now" if not operations else "todo"}]
	route += [{k: op[k] for k in ("label", "state", "pct", "note", "outsourced")} for op in operations]

	if shipped:
		group, now = "shipped", _("Shipped")
	elif not confirmed:
		group, now = "draft", _("Draft")
	elif finished:
		group, now = "ready", _("Ready to Ship")
	elif started:
		group = "production"
		now = ", ".join(op["label"] for op in operations if op["state"] == "now")
	else:
		group, now = "not_started", _("Not Started")
	if not shipped and not finished and not any(r["state"] == "now" for r in route):
		nxt = next((r for r in route if r["state"] == "todo"), None)
		if nxt and confirmed:
			nxt["state"] = "next"
			if started:  # between departments: the last one is done, the next has not begun
				now = _("Next: {0}").format(nxt["label"])

	# the production column: the last department that has finished and the one working now
	done_op = None
	for op in operations:
		if op["state"] != "done":
			break
		done_op = op
	wip_op = None if shipped or finished else next((op for op in operations if op["state"] != "done"), None)
	if not confirmed:
		done_op = wip_op = None
	last = operations[-1] if operations else None
	ready = flt(last["done"]) if last and "/" in (last.get("note") or "") else 0

	days_left = date_diff(o.ship_date, nowdate()) if o.ship_date else None
	main = look.style.get(rows[0].style) if rows else None
	return {
		"name": o.name,
		"po": o.customer_po_number,
		"customer": o.customer_name or o.customer,
		"status": o.status,
		"styles": [r.style for r in rows],
		"style_name": (main or {}).get("style_name"),
		"image": next((look.style[r.style].image for r in rows if look.style.get(r.style) and look.style[r.style].image), None),
		"qty": flt(o.order_qty),
		"po_date": str(o.order_date or ""),
		"ship_date": str(o.ship_date or ""),
		"days_left": days_left,
		"schedule": schedule_of(o, pct, days_left, shipped, finished),
		"group": group,
		"now": now,
		"hint": None if started or shipped else next_action(o, rows, look),
		"pct": pct,
		"wip": None if shipped else wip_stage(look.lying.get(o.name), operations, finished),
		"route": route,
		"has_route": bool(operations),
		"urgent": cint(o.urgent),
		"teams": look.teams.get(o.name, []),
		"done_step": done_op and {"label": done_op["label"], "note": done_op["note"]},
		"wip_step": wip_op and {"label": wip_op["label"], "note": wip_op["note"], "started": wip_op["state"] == "now",
			"outsourced": wip_op["outsourced"]},
		"ready": ready,
	}


def wip_stage(lying, operations, finished):
	"""The stage the goods are in: the department of the order's PLM route that most of its open bundles wait
	for (pieces per department in the tooltip); before cutting, the fabric step going on."""
	# no route in the PLM yet, or nothing started: there is no stage to show
	if not operations or not any(op["pct"] or op["done"] for op in operations):
		return None
	order = [op["label"] for op in operations]
	lying = {op: qty for op, qty in (lying or {}).items() if op in order and qty}
	if lying:
		stages = sorted(lying.items(), key=lambda kv: order.index(kv[0]))
		main = max(stages, key=lambda kv: kv[1])[0]
		return {"stage": main, "more": len(stages) - 1,
			"tip": ", ".join(f"{op}: {qty:g}" for op, qty in stages)}
	if finished:
		return {"stage": _("Ready to Ship")}
	going = [op["label"] for op in operations if op["state"] == "now"]
	return {"stage": going[0], "more": len(going) - 1, "tip": ", ".join(going)} if going else None


def schedule_of(o, pct, days_left, shipped, finished):
	if shipped:
		return "shipped"
	if days_left is None:
		return "none"
	if finished:
		return "ontime"
	if days_left < 0:
		return "late"
	if days_left <= RISK_DAYS:
		return "risk"
	span = date_diff(o.ship_date, o.order_date) if o.order_date else 0
	if span > 0:
		expected = min(max(date_diff(nowdate(), o.order_date), 0) * 100 / span, 100)
		if pct + RISK_BEHIND < expected:
			return "risk"
	return "ontime"


def next_action(o, rows, look):
	"""Before production starts: the one thing that has to be done next (shown as a hint, not as a stage)."""
	if o.status == "Draft":
		return _("Confirm the order")
	if not rows or any(not r.plm for r in rows):
		return _("Create PLM")
	if any(not look.route.get(r.plm) for r in rows):
		return _("Add operations in the PLM")
	if any(r.plm not in look.with_skus for r in rows):
		return _("Create SKUs in the PLM")
	return None


def average(values):
	# rounded down: 100% only when everything is done
	return int(sum(values) / len(values)) if values else 0


def merge_operations(styles):
	"""The operations of all the order's styles as one route, each as far as its styles are, weighted by qty."""
	merged = {}
	for s in styles:
		before = None
		for op in s["operations"]:
			name = op["operation"]
			if name not in merged:
				merged[name] = {"rows": [], "after": before}
			merged[name]["rows"].append((op, s["qty"]))
			before = name

	# an operation only a later style has goes right after the one it follows in that style
	names = []
	for name, m in merged.items():
		at = names.index(m["after"]) + 1 if m["after"] in names else (0 if m["after"] is None and names else len(names))
		names.insert(at, name)

	out = []
	for name in names:
		rows = merged[name]["rows"]
		weight = sum(qty for _op, qty in rows) or 1
		all_done = all(op["pct"] >= 100 for op, _qty in rows)
		pct = 100 if all_done else min(int(sum(op["pct"] * qty for op, qty in rows) / weight), 99)
		done = sum(flt(op["done"]) for op, _qty in rows)
		pieces = all(op["stage"] != "fabric" for op, _qty in rows)
		of = sum(flt(op["of"]) for op, _qty in rows)
		out.append(
			{
				"label": name,
				"pct": pct,
				"done": done,
				"state": "done" if all_done else "now" if pct or done else "todo",
				"note": f"{done:g} / {of:g}" if pieces else f"{pct}%",
				"outsourced": all(op["type"] == "Outsourced" for op, _qty in rows),
			}
		)
	return out


@frappe.whitelist()
def get_order_detail(name):
	"""One order opened in the list: each style's PLM route, department by department."""
	co = frappe.get_doc("Customer Order", name)
	co.check_permission("read")
	status = production_status(name) if co.status != "Draft" else {"styles": []}
	made = {s["style"]: s for s in status["styles"]}
	plms = {r.plm: r for r in co.styles if r.plm}
	plm_info = {
		p.name: p
		for p in frappe.get_all("PLM", filters={"name": ["in", list(plms) or [""]]},
			fields=["name", "route", "dress_category", "modified"])
	}
	styles = []
	for r in co.styles:
		s = made.get(r.style) or {}
		ops = s.get("operations") or [] if r.plm else []  # without a PLM there is no route yet
		for op in ops:
			op["pending"] = max(flt(op["of"]) - flt(op["done"]), 0)
			op["state"] = "done" if op["pct"] >= 100 else "now" if op["pct"] or op["done"] else "todo"
			if co.status == "Shipped":
				op.update(state="done", pct=100)
		info = plm_info.get(r.plm) or {}
		styles.append(
			{
				"style": r.style,
				"style_name": frappe.db.get_value("Style", r.style, "style_name"),
				"qty": flt(r.total_qty),
				"plm": r.plm,
				"routing": info.get("route"),
				"operations": ops,
				"finished": (s.get("finished") or 0) if r.plm else 0,
				"not_cut": s.get("not_cut") if r.plm else None,
			}
		)
	return {
		"name": co.name,
		"order_type": co.order_type,
		"order_category": co.order_category,
		"mode_of_delivery": co.mode_of_delivery,
		"port": co.port,
		"incoterm": co.incoterm,
		"merchandiser": co.merchandiser and frappe.utils.get_fullname(co.merchandiser),
		"comments": co.comments,
		"revision": co.revision,
		"delivered_qty": co.delivered_qty,
		"documents": [
			{"doctype": "Sales Order", "name": co.sales_order},
			{"doctype": "Production Plan", "name": co.production_plan},
		],
		"work_orders": cint(co.work_orders),
		"styles": styles,
		"confirmed_on": next((str(getdate(l.changed_on)) for l in co.status_log if l.status == "Confirmed" and l.changed_on), None),
	}


@frappe.whitelist()
def set_urgent(name, urgent):
	"""Mark or clear an order as urgent from the list."""
	frappe.has_permission("Customer Order", "write", name, throw=True)
	frappe.db.set_value("Customer Order", name, "urgent", cint(urgent))
	return cint(urgent)
