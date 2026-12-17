"""Production Entry: one screen for every department. Pick the department, see the orders waiting for it,
enter what was done, save. It fills and submits the same documents as before (Master Production Tool,
Cutting Entry, bundle scans), so stock, Work Orders and reports work exactly as they do today."""

import json
import math

import frappe
from frappe import _
from frappe.utils import cint, flt, nowdate

from nexo_production.nexo_production.doctype.bundle.bundle import may_scan_all, scan_bundle, user_operations
from nexo_production.nexo_production.doctype.cutting_entry.cutting_entry import cutting_plan
from nexo_production.nexo_production.doctype.plm.plm import operation_stages
from nexo_production.production import BACKGROUND_SUBMIT, submit_in_background
from nexo_production.routing import routing_rows, routings

OPEN = ("Confirmed", "In Production")
BACKGROUND_AFTER = 40  # bookings; larger entries are submitted in the background so the page does not time out
BUNDLE_SIZE = 25  # pieces per bundle suggested on the cutting screen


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
	if may_scan_all():
		return out
	mine = set(user_operations())
	can = {
		"fabric": frappe.has_permission("Master Production Tool", "create"),
		"cutting": frappe.has_permission("Cutting Entry", "create"),
	}
	return [o for o in out if (o["operation"] in mine if o["kind"] == "pieces" else can[o["kind"]])]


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
					plan = cutting_plan(plm.name)
					planned = sum(cint(p.planned_qty) for p in plan)
					cut = sum(cint(p.cut_before) for p in plan)
					if planned <= cut:
						continue
					rows.append({"customer_order": r.customer_order, "plm": plm.name, "style": plm.style,
						"pieces": planned - cut, "detail": _("{0} of {1} pcs to cut").format(planned - cut, planned)})
				else:
					pct = int(flt(r.done) * 100 / flt(r.qty)) if flt(r.qty) else 0
					rows.append({"customer_order": r.customer_order, "plm": None, "style": plm.style,
						"pieces": None, "detail": _("{0}% booked").format(pct)})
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


@frappe.whitelist()
def detail(operation, kind, customer_order, plm=None):
	"""What can be entered for one order: sizes with their pending pieces, or the bundles waiting."""
	if kind == "fabric":
		tool = fabric_tool(operation, customer_order)
		frappe.clear_messages()
		return {
			"rows": [
				{
					"key": f"{r.item}|{r.finished_item or ''}",
					"style": r.style, "color": r.color, "size": r.size, "item": r.item, "uom": r.uom,
					"planned": flt(r.planned_qty), "done": flt(r.produced_qty), "pending": flt(r.qty),
					"per_piece": bool(r.finished_item),
				}
				for r in tool.items
			]
		}
	if kind == "cutting":
		return {
			"bundle_size": BUNDLE_SIZE,
			"rows": [
				{"color": r.color, "team": r.team, "size": r.size, "planned": cint(r.planned_qty),
					"done": cint(r.cut_before), "pending": max(cint(r.planned_qty) - cint(r.cut_before), 0)}
				for r in cutting_plan(plm)
			],
		}
	filters = {"next_operation": operation, "status": ["not in", ["Cancelled", "Completed"]], "customer_order": customer_order}
	if plm:
		filters["plm"] = plm
	return {
		"bundles": frappe.get_all(
			"Bundle",
			filters=filters,
			fields=["name", "color", "team", "size", "qty", "bundle_no", "last_operation"],
			order_by="color, size, bundle_no",
		)
	}


def submit(doc):
	"""Submit now, or in the background when it makes many stock entries."""
	if doc.doctype in BACKGROUND_SUBMIT and len(doc.bookings()) > BACKGROUND_AFTER:
		return {"name": doc.name, "background": True, "message": submit_in_background(doc.doctype, doc.name)}
	doc.submit()
	return {"name": doc.name, "background": False}


@frappe.whitelist()
def book_fabric(operation, customer_order, rows):
	"""Book a fabric department for an order: the quantities entered per color and size."""
	frappe.has_permission("Master Production Tool", "create", throw=True)
	qty = {r["key"]: flt(r["qty"]) for r in json.loads(rows) if flt(r.get("qty")) > 0}
	if not qty:
		frappe.throw(_("Enter the pieces done on at least one size."))
	tool = fabric_tool(operation, customer_order)
	frappe.clear_messages()
	for row in tool.items:
		key = f"{row.item}|{row.finished_item or ''}"
		if qty.get(key, 0) > flt(row.qty) + 0.001:
			frappe.throw(_("{0} {1}: {2} is more than the {3} still to do.").format(row.color, row.size or "", qty[key], flt(row.qty)))
		row.qty = qty.get(key, 0)
	tool.insert()
	return submit(tool)


@frappe.whitelist()
def book_cutting(customer_order, plm, rows):
	"""Save a cutting: per color and size the pieces cut and how many bundles they were tied into."""
	frappe.has_permission("Cutting Entry", "create", throw=True)
	entry = frappe.new_doc("Cutting Entry")
	entry.update({"customer_order": customer_order, "plm": plm, "posting_date": nowdate()})
	for r in json.loads(rows):
		pcs, n = cint(r.get("pcs")), cint(r.get("bundles"))
		if pcs <= 0:
			continue
		n = max(min(n or math.ceil(pcs / BUNDLE_SIZE), pcs), 1)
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
