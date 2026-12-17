"""How far the pieces of an order are, from Cutting on, whichever way the factory books them: bundle scans
(Bundle Scanning) or Production Bookings (Quantity). Every screen and report reads progress from here."""

import frappe
from frappe.utils import cint, flt

from nexo_production.production import plm_route

QUANTITY = "Quantity"
BUNDLES = "Bundle Scanning"


def settings_mode():
	try:
		return frappe.db.get_single_value("Production Settings", "production_tracking") or QUANTITY
	except Exception:
		return QUANTITY  # before the settings exist


def pieces_per_bundle():
	try:
		return cint(frappe.db.get_single_value("Production Settings", "pieces_per_bundle")) or 25
	except Exception:
		return 25


def tracking_mode(customer_order=None):
	"""An order keeps the way it was cut: bundles once it has bundles, quantities once it has a booking;
	an order not cut yet follows Production Settings."""
	if customer_order:
		if frappe.db.exists("Bundle", {"customer_order": customer_order, "status": ["!=", "Cancelled"]}):
			return BUNDLES
		if frappe.db.exists("Production Booking", {"customer_order": customer_order, "docstatus": 1}):
			return QUANTITY
	return settings_mode()


def done_by_size(plm):
	"""Pieces done per (operation, color, team, size) for one PLM, from scans and bookings."""
	out = {}

	def add(r):
		key = (r.operation, r.color, r.team or "", r.size)
		d = out.setdefault(key, {"qty": 0, "first_on": None, "last_on": None})
		d["qty"] += flt(r.qty)
		for f, pick in (("first_on", min), ("last_on", max)):
			if r.get(f):
				d[f] = pick(d[f], r[f]) if d[f] else r[f]

	for r in frappe.db.sql(
		"""select bo.operation, b.color, b.team, b.size, sum(bo.qty) as qty,
			min(bo.scanned_on) as first_on, max(bo.scanned_on) as last_on
		from `tabBundle Operation` bo join `tabBundle` b on b.name = bo.parent
		where b.plm = %s and b.status != 'Cancelled'
		group by bo.operation, b.color, b.team, b.size""",
		plm,
		as_dict=True,
	):
		add(r)
	for r in frappe.db.sql(
		"""select pb.operation, i.color, i.team, i.size, sum(i.qty) as qty,
			min(pb.posting_date) as first_on, max(pb.posting_date) as last_on
		from `tabProduction Booking Item` i join `tabProduction Booking` pb on pb.name = i.parent
		where pb.plm = %s and pb.docstatus = 1
		group by pb.operation, i.color, i.team, i.size""",
		plm,
		as_dict=True,
	):
		add(r)
	return out


def done_by_style(customer_orders):
	"""Pieces done per (customer order, style, operation), with the first and last date, from scans and bookings."""
	if not customer_orders:
		return {}
	out = {}
	values = {"names": list(customer_orders)}
	for r in frappe.db.sql(
		"""select b.customer_order, b.style, bo.operation, sum(bo.qty) as qty,
			min(bo.scanned_on) as first_on, max(bo.scanned_on) as last_on
		from `tabBundle Operation` bo join `tabBundle` b on b.name = bo.parent
		where b.customer_order in %(names)s and b.status != 'Cancelled'
		group by b.customer_order, b.style, bo.operation""",
		values,
		as_dict=True,
	) + frappe.db.sql(
		"""select pb.customer_order, pb.style, pb.operation, sum(i.qty) as qty,
			min(pb.posting_date) as first_on, max(pb.posting_date) as last_on
		from `tabProduction Booking Item` i join `tabProduction Booking` pb on pb.name = i.parent
		where pb.customer_order in %(names)s and pb.docstatus = 1
		group by pb.customer_order, pb.style, pb.operation""",
		values,
		as_dict=True,
	):
		key = (r.customer_order, r.style, r.operation)
		d = out.setdefault(key, frappe._dict(qty=0, first_on=None, last_on=None))
		d.qty += flt(r.qty)
		d.first_on = min(d.first_on, r.first_on) if d.first_on and r.first_on else (d.first_on or r.first_on)
		d.last_on = max(d.last_on, r.last_on) if d.last_on and r.last_on else (d.last_on or r.last_on)
	return out


def piece_route(plm_doc):
	"""The PLM's operations from Cutting on, in order."""
	route = plm_route(plm_doc)
	start = next((i for i, r in enumerate(route) if r.stage != "fabric"), len(route))
	return route[start:]


def planned_by_size(plm_doc):
	planned = {}
	for q in plm_doc.quantities:
		key = (q.color, q.team or "", q.size)
		planned[key] = planned.get(key, 0) + cint(q.planned_qty)
	return planned


def piece_rows(plm, operation, done=None):
	"""Per color, team and size of a PLM: planned, done at this operation, and ready for it (what the
	operation before it in the route has done and this one has not). Not for Cutting, whose input is fabric."""
	doc = frappe.get_cached_doc("PLM", plm)
	route = [r.operation for r in piece_route(doc)]
	if operation not in route or route.index(operation) == 0:
		return []
	before = route[route.index(operation) - 1]
	done = done if done is not None else done_by_size(plm)
	rows = []
	for (color, team, size), planned in planned_by_size(doc).items():
		this = cint((done.get((operation, color, team, size)) or {}).get("qty"))
		came = cint((done.get((before, color, team, size)) or {}).get("qty"))
		rows.append({"color": color, "team": team, "size": size, "planned": planned, "done": this,
			"pending": max(min(came, planned) - this, 0), "before": before})
	return rows


def waiting_pieces(customer_orders):
	"""Pieces waiting at each operation (done by the step before, not yet by this one) for orders booked by
	quantity: {(customer order, style, operation): qty}. Bundle orders show their open bundles instead."""
	out = {}
	if not customer_orders:
		return out
	for r in frappe.db.sql(
		"""select distinct customer_order, plm, style from `tabProduction Booking`
		where docstatus = 1 and customer_order in %(names)s""",
		{"names": list(customer_orders)},
		as_dict=True,
	):
		doc = frappe.get_cached_doc("PLM", r.plm)
		route = [x.operation for x in piece_route(doc)]
		done = done_by_size(r.plm)
		for i in range(1, len(route)):
			for key in planned_by_size(doc):
				came = cint((done.get((route[i - 1], *key)) or {}).get("qty"))
				this = cint((done.get((route[i], *key)) or {}).get("qty"))
				if came > this:
					k = (r.customer_order, r.style, route[i])
					out[k] = out.get(k, 0) + came - this
	return out
