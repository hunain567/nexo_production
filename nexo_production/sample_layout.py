"""A ready-made floor plan for Nexolite's Fabric Store: three blocks of fabric roll racks, bulk pallet zones,
fabric inspection, hold area, issue counter, office and gates. Each rack gets its own warehouse and the fabric
in the store is spread over the racks (some stays in the receiving area, not on a rack yet).
	bench --site spry.local execute nexo_production.sample_layout.make
The racks' warehouses and transfers are added to the sample stock records, so
nexo_production.sample_stock.remove takes them out too.
"""

import json
import random

import frappe
from frappe.utils import flt

from nexo_production.nexo_production.page.warehouse_floor_plan import warehouse_floor_plan as floor_plan
from nexo_production.sample_stock import RECORDS_KEY

COMPANY = "Nexolite"
WIDTH, DEPTH = 40, 30
# which block of racks each fabric goes to
BLOCK_OF = {"WHT": "A", "BLK": "B", "NVY": "B"}


def objects():
	objs, n = [], 0

	def add(type, name, x, y, w, d, **extra):
		nonlocal n
		n += 1
		objs.append(dict({"id": f"o{n:03d}", "type": type, "name": name, "x": x, "y": y, "w": w, "d": d, "levels": 0, "bays": 0, "warehouse": None, "color": None}, **extra))

	# fabric roll racks: 3 blocks, each two rows back to back, 6 racks of 3 m per row
	for b, (block, y) in enumerate((("A", 2), ("B", 7), ("C", 12))):
		add("label", f"Block {block}", 1.5, y - 1.3, 4, 1)
		for row in range(2):
			for i in range(6):
				add("rack", f"{block}-{row * 6 + i + 1:02d}", 1.5 + i * 3, y + row * 1.2, 3, 1.2, levels=4, bays=3, color="#2a78d6")
		add("label", f"Aisle {b + 1}", 6, y + 2.6, 8, 1)
	# bulk lots on pallets
	add("label", "Bulk Lots (pallets)", 22, 5.6, 9, 1)
	for i in range(6):
		add("pallet", f"P-{i + 1:02d}", 22 + (i % 3) * 3, 7 + (i // 3) * 3.4, 2.4, 2.4, color="#8b5cf6")
	# inspection, hold, issue, office
	add("office", "Inspection Machine 1", 22, 15, 4, 2)
	add("office", "Inspection Machine 2", 27, 15, 4, 2)
	add("label", "Fabric Inspection", 22, 17.3, 9, 1)
	add("office", "Hold / Rejected", 32.5, 7, 7, 5)
	add("office", "Issue Counter", 32.5, 14, 5, 2)
	add("door", "To Cutting", 39.6, 16.5, 0.4, 4)
	add("office", "Store Office", 31, 0.5, 8.5, 5)
	# receiving
	add("label", "Receiving Area", 4, 21, 8, 1)
	add("office", "Unloading and Counting", 2, 22.5, 14, 5.5)
	add("door", "Receiving Gate", 5, 29.6, 8, 0.4)
	add("wall", "Wall", 18, 19.5, 21.5, 0.25)
	return objs


def make():
	store = frappe.db.get_value("Warehouse", {"company": COMPANY, "warehouse_name": "Fabric Store"})
	if not store:
		frappe.throw("Fabric Store of Nexolite not found. Run nexo_setup_v49.sh (sample stock) first.")
	existing = frappe.db.get_value("Warehouse Layout", {"warehouse": store}, "layout")
	if existing and any(o.get("warehouse") for o in json.loads(existing or "{}").get("objects", [])):
		print(f"{store} already has racks with warehouses. Nothing changed.")
		return
	before = set(frappe.get_all("Warehouse", filters={"company": COMPANY}, pluck="name"))
	result = floor_plan.make_rack_warehouses(store, json.dumps({"objects": objects()}), WIDTH, DEPTH)
	frappe.db.commit()
	racks = {o["name"]: o["warehouse"] for o in result["objects"] if o.get("warehouse")}
	print(f"Layout saved: {len(racks)} racks / zones with their own warehouse.")

	entries = put_fabric_on_racks(floor_plan.receiving_of(store, list(racks.values())), racks)
	made = json.loads(frappe.db.get_default(RECORDS_KEY) or "{}")
	made.setdefault("Warehouse", []).extend(sorted(set(frappe.get_all("Warehouse", filters={"company": COMPANY}, pluck="name")) - before))
	made.setdefault("Stock Entry", []).extend(entries)
	frappe.db.set_default(RECORDS_KEY, json.dumps(made))
	frappe.db.commit()
	print(f"Done: {len(entries)} transfers put the fabric on the racks. Open /app/warehouse-floor-plan.")


def put_fabric_on_racks(store, racks):  # store = where the fabric is now (the Receiving warehouse)
	"""Spread each fabric over 1-3 racks of its block (white = A, black / navy = B, others = C) and big lots
	on pallets. About a tenth stays in the store as just received. Items that have not moved for months
	are left alone, so they still show as dead stock."""
	random.seed(11)
	free = {block: sorted(n for n in racks if n.startswith(block + "-")) for block in "ABC"}
	pallets = sorted(n for n in racks if n.startswith("P-"))
	entries = []
	for b in frappe.db.sql(
		"""select b.item_code, b.actual_qty, i.stock_uom from `tabBin` b join `tabItem` i on i.name = b.item_code
		where b.warehouse = %s and b.actual_qty > 0 order by b.actual_qty desc""",
		store,
		as_dict=True,
	):
		last = frappe.db.sql(
			"""select max(posting_date) from `tabStock Ledger Entry`
			where item_code = %s and warehouse = %s and is_cancelled = 0""",
			(b.item_code, store),
		)[0][0]
		if last and (frappe.utils.date_diff(frappe.utils.nowdate(), last) > 90):
			continue
		block = BLOCK_OF.get(b.item_code.rsplit("-", 1)[-1], "C")
		if "RIB" in b.item_code or "PIQ" in b.item_code or "FLC" in b.item_code:
			block = "C"
		to_place = flt(b.actual_qty) * random.uniform(0.85, 0.95)
		spots = []
		if to_place > 600 and pallets:
			spots.append(pallets.pop(0))
		for _ in range(1 if to_place < 150 else 2 if to_place < 500 else 3):
			if free[block]:
				spots.append(free[block].pop(0))
			elif free["C"]:
				spots.append(free["C"].pop(0))
		if not spots:
			continue
		shares = [random.uniform(0.6, 1.4) for _ in spots]
		lines, left = [], round(to_place, 1)
		for i, (spot, share) in enumerate(zip(spots, shares)):
			qty = left if i == len(spots) - 1 else round(to_place * share / sum(shares), 1)
			left = round(left - qty, 1)
			if qty > 0:
				lines.append({"item_code": b.item_code, "qty": qty, "uom": b.stock_uom, "conversion_factor": 1,
					"s_warehouse": store, "t_warehouse": racks[spot]})
		doc = frappe.get_doc(
			{
				"doctype": "Stock Entry",
				"stock_entry_type": "Material Transfer",
				"company": COMPANY,
				"remarks": f"Put away on racks {', '.join(spots)}",
				"items": lines,
			}
		)
		doc.insert(ignore_permissions=True)
		doc.submit()
		entries.append(doc.name)
	return entries


def regroup():
	"""v55: racks made by v54 sat next to Fabric Store - NL; put them (and the store's stock, as Fabric Store
	Receiving - NL) under it, and add the Receiving warehouse to the sample records."""
	store = frappe.db.get_value("Warehouse", {"company": COMPANY, "warehouse_name": "Fabric Store"})
	if not store:
		frappe.throw("Fabric Store of Nexolite not found.")
	before = set(frappe.get_all("Warehouse", filters={"company": COMPANY}, pluck="name"))
	floor_plan.regroup(store)
	added = sorted(set(frappe.get_all("Warehouse", filters={"company": COMPANY}, pluck="name")) - before)
	made = json.loads(frappe.db.get_default(RECORDS_KEY) or "{}")
	if made:
		made.setdefault("Warehouse", []).extend(w for w in added if w not in made["Warehouse"])
		frappe.db.set_default(RECORDS_KEY, json.dumps(made))
	frappe.db.commit()
