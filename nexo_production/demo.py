"""Sample orders for the Owner Dashboard: customers, styles, Customer Orders and scanned bundles at different stages.

The records look like real ones (normal naming series, real-looking customers and POs). What was made is listed
in a hidden default, so it can be removed exactly:
	bench --site spry.local execute nexo_production.demo.make
	bench --site spry.local execute nexo_production.demo.remove
No stock, Work Orders or accounting entries are made.
"""

import json
import random
from datetime import datetime, time, timedelta

import frappe
from frappe.utils import add_days, getdate, now_datetime, nowdate

RECORDS_KEY = "nexo_sample_records"

# (customer, PO prefix)
CUSTOMERS = (
	("Al Noor Sports LLC", "ANS-"),
	("Kingsway Athletics Ltd", "KWA/"),
	("Velocity Teamwear GmbH", "4500"),
	("Harbour City Netball Association", "HCN-"),
	("Peak Performance Sportswear", "PPS"),
	("Crescent Cricket Club", "CCC-"),
)
STYLES = (
	("FJ-2611", "Pro Fit Football Jersey"),
	("RJ-2604", "Rugby Match Jersey"),
	("CJ-2618", "Aero Cycling Jersey"),
	("SH-2620", "Match Shorts"),
	("TS-2609", "Training Track Suit"),
	("TT-2615", "Dry Fit Training Tee"),
)
SIZES = ("S", "M", "L", "XL")
COLORS = ("Red", "Navy Blue", "Black", "White", "Green")
BUNDLE_PCS = 20

# (customer index, style indexes, pcs per color/size, ship in days, how far along: share of pcs past each stage)
# progress = fraction of the route each bundle has reached: 0 = only cut, 1 = fully packed, None = not cut yet.
ORDERS = (
	(0, (0,), 15, 3, 0.95),
	(0, (0, 3), 10, 18, 0.55),
	(0, (5,), 12, 40, None),
	(1, (1,), 14, -4, 0.7),
	(1, (1, 3), 8, 9, 0.3),
	(1, (4,), 10, 30, 0.05),
	(2, (2,), 12, 6, 0.85),
	(2, (2, 5), 10, 25, 0.4),
	(3, (5,), 15, -2, 0.6),
	(3, (0,), 9, 14, 0.2),
	(3, (3,), 12, 45, None),
	(4, (5, 3), 10, 4, 1.0),
	(4, (4,), 8, 20, 0.5),
	(4, (2,), 10, 35, 0.0),
	(5, (0, 4), 9, 11, 0.65),
	(5, (5,), 14, 7, 0.45),
	(5, (1,), 10, 28, 0.15),
	(5, (3,), 16, 50, None),
)


def make():
	if frappe.db.exists("Customer Order", "DEMO-CO-001"):
		remove_old_demo()
	if frappe.db.get_default(RECORDS_KEY):
		print("Sample orders are already there. Run nexo_production.demo.remove first to make them again.")
		return
	random.seed(42)
	made = {"Customer": [], "Style": [], "Customer Order": [], "Bundle": []}
	route = garment_route()
	users = scan_users()
	category = demo_category()
	customers = [sample_customer(name, made) for name, _ in CUSTOMERS]
	sizes = pick("Size", SIZES, "sort_order asc")
	colors_all = pick("Color", COLORS, "creation asc")
	for code, title in STYLES:
		if not frappe.db.exists("Style", code):
			frappe.get_doc(
				{"doctype": "Style", "style_code": code, "style_name": title, "dress_category": category}
			).insert(ignore_permissions=True)

	today = getdate(nowdate())
	bundle_no = 0
	for i, (cust, styles, pcs, ship_in, progress) in enumerate(ORDERS, start=1):
		colors = random.sample(colors_all, 2)
		items = [
			{"style": STYLES[s][0], "color": c, "size": z, "qty": pcs + random.randint(-3, 6)}
			for s in styles
			for c in colors
			for z in sizes
		]
		order_date = add_days(today, -random.randint(22, 35))
		co = frappe.get_doc(
			{
				"doctype": "Customer Order",
				"customer": customers[cust],
				"customer_po_number": CUSTOMERS[cust][1] + str(random.randint(10000, 99999) if CUSTOMERS[cust][1] != "4500" else random.randint(100000, 999999)),
				"order_type": "Export",
				"order_category": random.choice(("Club", "Bulk")),
				"status": "Confirmed" if progress is None else "In Production",
				"order_date": order_date,
				"ship_date": add_days(today, ship_in),
				"items": items,
				"styles": [{"style": STYLES[s][0], "rate": random.choice((1450, 1800, 2200, 2650, 3400))} for s in styles],
			}
		)
		co.insert(ignore_permissions=True)
		made["Customer Order"].append(co.name)
		if progress is None:
			continue
		for row in items:
			left = row["qty"]
			n = 0
			while left > 0:
				qty = min(BUNDLE_PCS, left)
				left -= qty
				n += 1
				bundle_no += 1
				made["Bundle"].append(make_bundle(co, row, qty, n, route, progress, users, today))
	frappe.db.set_default(RECORDS_KEY, json.dumps(made))
	frappe.db.commit()
	print(f"Made {len(ORDERS)} orders and {bundle_no} bundles. Open /app/owner-dashboard.")


def make_bundle(co, row, qty, n, route, progress, users, today):
	# each bundle gets a little ahead of or behind the order's average
	reach = min(max(progress + random.uniform(-0.25, 0.2), 0), 1)
	steps = 1 + round(reach * (len(route) - 1))
	# the latest scan is recent (a few bundles sit for longer, so the aging chart has something to show);
	# the earlier operations go back 1-3 working days each, between 8 am and 7 pm
	ago = random.choice((0, 0, 1, 1, 2, 2, 3, 4, 5, 6, 8, 10, 13, 16, 19))
	when = datetime.combine(add_days(today, -ago), time(random.randint(8, 18), random.randint(0, 59)))
	when = min(when, now_datetime() - timedelta(minutes=random.randint(5, 90)))
	stamps = []
	for _ in range(steps):
		while when.weekday() == 6:  # Sunday off
			when -= timedelta(days=1)
		stamps.insert(0, when)
		when = datetime.combine(when.date() - timedelta(days=random.choice((1, 1, 2, 3))), time(random.randint(8, 18), random.randint(0, 59)))
	ops = [
		{"operation": op, "scanned_on": t, "scanned_by": random.choice(users), "qty": qty}
		for op, t in zip(route[:steps], stamps)
	]
	last = ops[-1]["operation"]
	nxt = route[len(ops)] if len(ops) < len(route) else None
	doc = frappe.get_doc(
		{
			"doctype": "Bundle",
			"status": "Completed" if not nxt else ("Cut" if len(ops) == 1 else "In Production"),
			"customer_order": co.name,
			"style": row["style"],
			"color": row["color"],
			"size": row["size"],
			"qty": qty,
			"bundle_no": str(n),
			"last_operation": last,
			"next_operation": nxt,
			"operations": ops,
		}
	)
	doc.flags.ignore_links = True
	doc.insert(ignore_permissions=True)
	return doc.name


def remove():
	made = json.loads(frappe.db.get_default(RECORDS_KEY) or "{}")
	for doctype in ("Bundle", "Customer Order", "Style", "Customer"):
		for name in reversed(made.get(doctype, [])):
			if not frappe.db.exists(doctype, name):
				continue
			try:
				frappe.delete_doc(doctype, name, force=doctype in ("Bundle", "Customer Order"), ignore_permissions=True)
			except Exception:
				print(f"Kept {doctype} {name}: it is used somewhere else.")
	frappe.db.set_default(RECORDS_KEY, "")
	frappe.db.commit()
	print(f"Removed {len(made.get('Customer Order', []))} sample orders and {len(made.get('Bundle', []))} bundles.")


def remove_old_demo():
	"""The first version (v33) named everything DEMO-...; clear it before making the new samples."""
	for name in frappe.get_all("Bundle", filters={"name": ["like", "DEMO-BND-%"]}, pluck="name"):
		frappe.delete_doc("Bundle", name, force=True, ignore_permissions=True)
	for name in frappe.get_all("Customer Order", filters={"name": ["like", "DEMO-CO-%"]}, pluck="name"):
		frappe.delete_doc("Customer Order", name, force=True, ignore_permissions=True)
	for code in frappe.get_all("Style", filters={"name": ["like", "DEMO-%"]}, pluck="name"):
		frappe.delete_doc("Style", code, ignore_permissions=True)
	for name in frappe.get_all("Customer", filters={"customer_name": ["like", "Demo - %"]}, pluck="name"):
		frappe.delete_doc("Customer", name, ignore_permissions=True)
	frappe.db.commit()


def garment_route():
	"""The operations from Cutting to the end, taken from a Routing that has Cutting in it."""
	from nexo_production.routing import routing_rows, routings

	for route in routings():
		ops = [r.operation for r in routing_rows(route)]
		cut = next((i for i, op in enumerate(ops) if "cut" in op.lower()), None)
		if cut is not None and len(ops) - cut >= 3:
			return ops[cut:]
	frappe.throw("No Routing with Cutting and at least two operations after it was found.")


def scan_users():
	users = frappe.get_all(
		"User", filters={"enabled": 1, "user_type": "System User", "name": ["not in", ("Guest",)]}, pluck="name", limit=6
	)
	return users or ["Administrator"]


def demo_category():
	category = frappe.get_all("Dress Category", pluck="name", limit=1)
	if category:
		return category[0]
	frappe.get_doc({"doctype": "Dress Category", "category_name": "Jersey"}).insert(ignore_permissions=True)
	return "Jersey"


def pick(doctype, wanted, order_by):
	"""Use the masters already there (up to 4 sizes / 5 colors); make these only when too few exist."""
	have = frappe.get_all(doctype, filters={"disabled": 0} if doctype == "Size" else {}, pluck="name", order_by=order_by)
	if len(have) >= 2:
		return have[: len(wanted)]
	for name in wanted:
		if not frappe.db.exists(doctype, name):
			doc = frappe.get_doc({"doctype": doctype, "size_name": name} if doctype == "Size" else {"doctype": doctype, "color": "#888888"})
			doc.insert(ignore_permissions=True, set_name=name)
	return list(wanted)


def sample_customer(name, made):
	existing = frappe.db.get_value("Customer", {"customer_name": name})
	if existing:
		return existing
	doc = frappe.get_doc(
		{
			"doctype": "Customer",
			"customer_name": name,
			"customer_type": "Company",
			"customer_group": frappe.db.get_single_value("Selling Settings", "customer_group")
			or frappe.get_all("Customer Group", filters={"is_group": 0}, pluck="name", limit=1)[0],
			"territory": frappe.db.get_single_value("Selling Settings", "territory")
			or frappe.get_all("Territory", filters={"is_group": 0}, pluck="name", limit=1)[0],
		}
	).insert(ignore_permissions=True)
	made["Customer"].append(doc.name)
	return doc.name
