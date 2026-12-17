"""Production Entry: one screen for every department. Pick the department, see the orders waiting for it,
enter what was done, save. It fills and submits the same documents as before (Master Production Tool,
Cutting Entry, bundle scans), so stock, Work Orders and reports work exactly as they do today."""

import json
import math

import frappe
from frappe import _
from frappe.utils import cint, flt, nowdate

from nexo_production.nexo_production.doctype.bundle.bundle import may_scan_all, scan_bundle, user_operations
from nexo_production.piece_progress import (
	BUNDLES,
	QUANTITY,
	done_by_size,
	piece_route,
	piece_rows,
	pieces_per_bundle,
	planned_by_size,
	settings_mode,
	tracking_mode,
)
from nexo_production.nexo_production.doctype.plm.plm import operation_stages
from nexo_production.production import BACKGROUND_SUBMIT, submit_in_background
from nexo_production.routing import routing_rows, routings

OPEN = ("Confirmed", "In Production")
BACKGROUND_AFTER = 40  # bookings; larger entries are submitted in the background so the page does not time out


@frappe.whitelist()
def operations():
	"""Every department in route order, with what kind of entry it takes: fabric (before Cutting, booked per
	color and size), cutting (bundles are made), pieces (bundles are scanned)."""
	ops = {}
	for route in routings():
		names = [r.operation for r in routing_rows(route)]
		for i, (name, stage) in enumerate(zip(names, operation_stages(names))):
			kind = "cutting" if "cut" in name.lower() else ("fabric" if stage == "fabric" else "pieces")
			if name not in ops:
				ops[name] = {"operation": name, "kind": kind, "order": i}
	out = sorted(ops.values(), key=lambda o: o["order"])
	if not may_scan_all():
		mine = set(user_operations())
		can = {
			"fabric": frappe.has_permission("Master Production Tool", "create"),
			"cutting": frappe.has_permission("Cutting Entry", "create") or frappe.has_permission("Production Booking", "create"),
		}
		out = [o for o in out if (o["operation"] in mine if o["kind"] == "pieces" else can[o["kind"]])]
	return {"operations": out, "mode": settings_mode()}


def order_info(names):
	if not names:
		return {}
	info = {
		o.name: o
		for o in frappe.get_all(
			"Customer Order",
			filters={"name": ["in", list(names)]},
			fields=["name", "customer_po_number", "customer_name", "customer", "ship_date", "status"],
		)
	}
	return info


@frappe.whitelist()
def waiting(operation, kind):
	"""The orders with work waiting for this department, most urgent ship date first."""
	rows = []
	if kind == "pieces":
		for r in frappe.db.sql(
			"""select customer_order, plm, style, count(*) as bundles, sum(qty) as pieces
			from `tabBundle` where next_operation = %s and status not in ('Cancelled', 'Completed')
			group by customer_order, plm, style""",
			operation,
			as_dict=True,
		):
			rows.append({**r, "detail": _("{0} bundles, {1} pcs").format(r.bundles, cint(r.pieces)), "pieces": cint(r.pieces)})
		# orders booked by quantity: what the step before has done and this one has not
		for r in frappe.db.sql(
			"""select distinct pb.customer_order, pb.plm, pb.style from `tabProduction Booking` pb
			join `tabCustomer Order` co on co.name = pb.customer_order
			where pb.docstatus = 1 and co.status in %s""",
			[OPEN],
			as_dict=True,
		):
			ready = sum(l["pending"] for l in piece_rows(r.plm, operation))
			if ready > 0:
				rows.append({**r, "pieces": ready, "detail": _("{0} pcs ready").format(ready)})
	else:
		# orders whose Work Orders for this department are not finished yet
		for r in frappe.db.sql(
			"""select wo.customer_order, sum(wo.qty) as qty, sum(wo.produced_qty) as done
			from `tabWork Order` wo join `tabCustomer Order` co on co.name = wo.customer_order
			where wo.docstatus = 1 and wo.production_operation = %s and co.status in %s
			group by wo.customer_order having sum(wo.produced_qty) < sum(wo.qty)""",
			(operation, OPEN),
			as_dict=True,
		):
			for plm in frappe.get_all("PLM", filters={"customer_order": r.customer_order}, fields=["name", "style"]):
				if kind == "cutting":
					lines, _before = cutting_rows(r.customer_order, plm.name)
					ready = sum(l["pending"] for l in lines)
					if ready <= 0:
						continue  # nothing has come from the step before yet
					rows.append({"customer_order": r.customer_order, "plm": plm.name, "style": plm.style, "pieces": ready,
						"detail": _("{0} pcs ready to cut").format(ready)})
				else:
					try:
						lines, _before = fabric_rows(operation, r.customer_order)
					except frappe.ValidationError:
						frappe.clear_messages()
						break
					ready = sum(l["pending"] for l in lines)
					if ready <= 0:
						break
					per_piece = all(l["per_piece"] for l in lines)
					rows.append({"customer_order": r.customer_order, "plm": None, "style": plm.style, "pieces": ready,
						"detail": _("{0} pcs ready").format(cint(ready)) if per_piece else _("{0} ready").format(flt(ready, 2))})
					break  # one line per order: fabric steps are booked for the whole order
	info = order_info({r["customer_order"] for r in rows})
	for r in rows:
		o = info.get(r["customer_order"]) or {}
		r.update(po=o.get("customer_po_number"), customer=o.get("customer_name") or o.get("customer"),
			ship_date=str(o.get("ship_date") or ""))
	rows.sort(key=lambda r: (not r["ship_date"], r["ship_date"], r["customer_order"]))
	return rows


def fabric_tool(operation, customer_order):
	tool = frappe.new_doc("Master Production Tool")
	tool.update({"customer_order": customer_order, "operation": operation, "posting_date": nowdate()})
	tool.fetch_items()
	return tool


def step_before(customer_order, operation):
	"""The fabric step right before this one in the order's PLM route, or None (first step, or Cutting
	with no fabric steps before it). Work can only be booked here once that step has booked it."""
	for name in frappe.get_all("PLM", filters={"customer_order": customer_order}, pluck="name"):
		plm = frappe.get_cached_doc("PLM", name)
		ops = [op.operation for op in plm.operations]
		if operation not in ops:
			continue
		stages = operation_stages(ops)
		# walk back over fabric steps this order has no Work Orders for (no part goes through them)
		for j in range(ops.index(operation) - 1, -1, -1):
			if stages[j] != "fabric":
				break
			if frappe.db.exists("Work Order", {"customer_order": customer_order, "production_operation": ops[j], "docstatus": 1}):
				return ops[j], plm
		return None, None
	return None, None


def step_done(customer_order, operation):
	"""What a fabric step has booked: pieces per finished item (color, team and size), and the share of
	its Work Orders done (for steps booked per fabric rather than per size)."""
	pieces = {}
	try:
		for r in fabric_tool(operation, customer_order).items:
			if r.finished_item:
				pieces[r.finished_item] = pieces.get(r.finished_item, 0) + flt(r.produced_qty)
	except frappe.ValidationError:
		pass  # e.g. an outsourced step: only its Work Orders tell how far it is
	frappe.clear_messages()
	qty, done = frappe.db.sql(
		"""select sum(qty), sum(produced_qty) from `tabWork Order`
		where docstatus = 1 and customer_order = %s and production_operation = %s""",
		(customer_order, operation),
	)[0]
	done = flt(done) + flt(frappe.db.sql(
		"""select sum(qty) from `tabPending Stock Entry` where status = 'Pending' and customer_order = %s and operation = %s""",
		(customer_order, operation))[0][0])
	return pieces, (flt(done) / flt(qty) if flt(qty) else 0)


def fabric_rows(operation, customer_order):
	"""The lines of a fabric step, each with what is ready for it: never more than the step before it has
	booked (Printing waits for Designing, Heat Transfer for Printing)."""
	tool = fabric_tool(operation, customer_order)
	frappe.clear_messages()
	before, _plm = step_before(customer_order, operation)
	pieces, share = step_done(customer_order, before) if before else ({}, 1)
	team = {}
	for plm in {r.plm for r in tool.items if r.plm}:
		for f in frappe.get_cached_doc("PLM", plm).finished_items:
			team[f.item] = f.team
	rows = []
	for r in tool.items:
		planned, done = flt(r.planned_qty), flt(r.produced_qty)
		if not before:
			came = planned
		elif r.finished_item and r.finished_item in pieces:
			came = pieces[r.finished_item]
		else:
			came = planned * share
		rows.append(
			{
				"key": f"{r.item}|{r.finished_item or ''}",
				"style": r.style, "color": r.color, "team": team.get(r.finished_item), "size": r.size, "item": r.item, "uom": r.uom,
				"planned": planned, "done": done, "pending": max(min(came, planned) - done, 0),
				"per_piece": bool(r.finished_item),
			}
		)
	return rows, before


def cut_ready(customer_order, plm):
	"""Pieces per color, team and size that the last fabric step has finished, or None when Cutting comes
	first and everything is ready."""
	before, _plm = step_before(customer_order, cutting_name(plm))
	if not before:
		return None, None
	pieces, share = step_done(customer_order, before)
	doc = frappe.get_cached_doc("PLM", plm)
	ready = {}
	# the pieces are booked per finished item (the customer's item: color, team and size)
	for row in list(doc.finished_items) + list(doc.skus):
		if row.item in pieces:
			key = (row.color, row.team or "", row.size)
			ready[key] = ready.get(key, 0) + pieces.pop(row.item)
	return (ready if ready else share), before


def cutting_name(plm):
	from nexo_production.production import cutting_operation

	return cutting_operation(frappe.get_cached_doc("PLM", plm)).operation


def cutting_rows(customer_order, plm):
	"""Per color, team and size: planned, cut so far (bundles or bookings) and ready to cut (what the last
	fabric step has finished, or everything when Cutting is the first step)."""
	ready, before = cut_ready(customer_order, plm)
	doc = frappe.get_cached_doc("PLM", plm)
	cut_op = piece_route(doc)[0].operation
	done = done_by_size(plm)
	order = {s.name: s.sort_order or 0 for s in frappe.get_all("Size", fields=["name", "sort_order"])}
	rows = []
	for (color, team, size), planned in planned_by_size(doc).items():
		cut = cint((done.get((cut_op, color, team, size)) or {}).get("qty"))
		if ready is None:
			came = planned
		elif isinstance(ready, dict):
			came = cint(ready.get((color, team, size), 0))
		else:
			came = int(planned * ready)
		rows.append({"color": color, "team": team, "size": size, "planned": planned, "done": cut,
			"pending": max(min(came, planned) - cut, 0)})
	rows.sort(key=lambda r: (r["color"], r["team"] or "", order.get(r["size"], 0)))
	return rows, before


@frappe.whitelist()
def detail(operation, kind, customer_order, plm=None):
	"""What can be entered for one order, and how: quantities per color and size, or bundles to scan."""
	mode = tracking_mode(customer_order)
	if kind == "fabric":
		rows, before = fabric_rows(operation, customer_order)
		return {"mode": QUANTITY, "rows": rows, "before": before}
	if kind == "cutting":
		rows, before = cutting_rows(customer_order, plm)
		return {"mode": mode, "bundle_size": pieces_per_bundle(), "rows": rows, "before": before}
	if mode == QUANTITY:
		rows = piece_rows(plm, operation)
		return {"mode": mode, "rows": rows, "before": rows[0]["before"] if rows else None}
	filters = {"next_operation": operation, "status": ["not in", ["Cancelled", "Completed"]], "customer_order": customer_order}
	if plm:
		filters["plm"] = plm
	return {
		"mode": mode,
		"bundles": frappe.get_all(
			"Bundle",
			filters=filters,
			fields=["name", "color", "team", "size", "qty", "bundle_no", "last_operation"],
			order_by="color, size, bundle_no",
		),
	}


def submit(doc):
	"""Submit now, or in the background when it makes many stock entries."""
	if doc.doctype in BACKGROUND_SUBMIT and len(doc.bookings()) > BACKGROUND_AFTER:
		return {"name": doc.name, "background": True, "message": submit_in_background(doc.doctype, doc.name)}
	frappe.flags.nexo_held = 0
	doc.submit()
	return {"name": doc.name, "background": False, "held": cint(frappe.flags.nexo_held)}


@frappe.whitelist()
def book_fabric(operation, customer_order, rows):
	"""Book a fabric department for an order: the quantities entered per color and size."""
	frappe.has_permission("Master Production Tool", "create", throw=True)
	qty = {r["key"]: flt(r["qty"]) for r in json.loads(rows) if flt(r.get("qty")) > 0}
	if not qty:
		frappe.throw(_("Enter the pieces done on at least one size."))
	ready = {r["key"]: r for r in fabric_rows(operation, customer_order)[0]}
	tool = fabric_tool(operation, customer_order)
	frappe.clear_messages()
	for row in tool.items:
		key = f"{row.item}|{row.finished_item or ''}"
		if qty.get(key, 0) > flt(ready[key]["pending"]) + 0.001:
			frappe.throw(_("{0} {1}: {2} is more than the {3} ready for {4}.").format(
				row.color, row.size or "", qty[key], flt(ready[key]["pending"]), operation))
		row.qty = qty.get(key, 0)
	tool.insert()
	return submit(tool)


@frappe.whitelist()
def book_pieces(operation, customer_order, plm, rows):
	"""Quantity mode: the pieces done per color, team and size at Cutting or any later operation."""
	frappe.has_permission("Production Booking", "create", throw=True)
	booking = frappe.new_doc("Production Booking")
	booking.update({"customer_order": customer_order, "plm": plm, "operation": operation, "posting_date": nowdate()})
	for r in json.loads(rows):
		if cint(r.get("qty")) > 0:
			booking.append("items", {"color": r["color"], "team": r.get("team"), "size": r["size"], "qty": cint(r["qty"])})
	booking.insert()
	return submit(booking)


@frappe.whitelist()
def book_cutting(customer_order, plm, rows):
	"""Bundle Scanning mode: per color and size the pieces cut and how many bundles they were tied into."""
	frappe.has_permission("Cutting Entry", "create", throw=True)
	if tracking_mode(customer_order) != BUNDLES:
		frappe.throw(_("{0} is booked by quantity: enter the pieces cut, no bundles.").format(customer_order))
	ready = {(r["color"], r["team"] or "", r["size"]): r["pending"] for r in cutting_rows(customer_order, plm)[0]}
	entry = frappe.new_doc("Cutting Entry")
	entry.update({"customer_order": customer_order, "plm": plm, "posting_date": nowdate()})
	for r in json.loads(rows):
		pcs, n = cint(r.get("pcs")), cint(r.get("bundles"))
		if pcs <= 0:
			continue
		if pcs > ready.get((r["color"], r.get("team") or "", r["size"]), 0):
			frappe.throw(_("{0} {1}: {2} pcs is more than the {3} ready to cut.").format(
				r["color"], r["size"], pcs, ready.get((r["color"], r.get("team") or "", r["size"]), 0)))
		n = max(min(n or math.ceil(pcs / pieces_per_bundle()), pcs), 1)
		base, extra = divmod(pcs, n)
		for i in range(n):
			entry.append("bundles", {"color": r["color"], "team": r.get("team"), "size": r["size"], "qty": base + (1 if i < extra else 0)})
	if not entry.bundles:
		frappe.throw(_("Enter the pieces cut on at least one size."))
	entry.insert()
	return submit(entry)


@frappe.whitelist()
def book_bundles(operation, bundles):
	"""Book the selected bundles for a department, as the Bundle Scan page does."""
	results = [scan_bundle(b, operation) for b in json.loads(bundles)]
	return {"ok": sum(1 for r in results if r["ok"]), "failed": [r for r in results if not r["ok"]]}
