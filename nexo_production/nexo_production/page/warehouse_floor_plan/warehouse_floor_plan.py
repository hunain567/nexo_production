"""Warehouse Floor Plan: a floor plan of a store where racks, pallet zones, doors and walls are placed by drag and drop.
Each rack gets its own Warehouse as a child of the store, so stock put on a rack shows on the plan.
A store that already has stock cannot become a group in ERPNext, so it is renamed to "<Store> Receiving" and a
group with the store's own name is made above it: Fabric Store - NL > Fabric Store Receiving - NL, A-01, A-02..."""

import json

import frappe
from frappe import _
from frappe.utils import cint, flt

RACK_TYPES = ("rack", "pallet")


@frappe.whitelist()
def get_stores():
	"""Stores that can have a layout: not rack warehouses, not inside a store that has a layout, not a company root."""
	racks = set()
	for layout in frappe.get_all("Warehouse Layout", fields=["layout"]):
		racks |= {o.get("warehouse") for o in objects(layout.layout) if o.get("warehouse")}
	have = set(frappe.get_all("Warehouse Layout", pluck="warehouse"))
	return [
		{"name": w.name, "company": w.company, "has_layout": w.name in have}
		for w in frappe.get_all(
			"Warehouse",
			filters={"disabled": 0},
			fields=["name", "company", "parent_warehouse"],
			order_by="company, lft",
		)
		if w.parent_warehouse and w.name not in racks and w.parent_warehouse not in have
	]


def objects(layout):
	try:
		return (json.loads(layout or "{}") or {}).get("objects") or []
	except ValueError:
		return []


@frappe.whitelist()
def get_layout(warehouse):
	name = frappe.db.exists("Warehouse Layout", {"warehouse": warehouse})
	doc = frappe.get_doc("Warehouse Layout", name) if name else None
	objs = objects(doc.layout) if doc else []
	racks = [o.get("warehouse") for o in objs if o.get("warehouse")]
	loose = loose_warehouses(warehouse, racks)
	stock = rack_stock(racks + loose)
	# everything in the store that is not on a rack, shown together under the store's name
	merged = {"items": [], "qty": 0, "value": 0}
	for w in loose:
		for key in ("qty", "value"):
			merged[key] += stock[w][key]
		merged["items"] += stock.pop(w)["items"]
	merged["items"].sort(key=lambda i: -flt(i.value))
	stock[warehouse] = merged
	return {
		"warehouse": warehouse,
		"saved": bool(doc),
		"floor_width": flt(doc.floor_width) if doc else 30,
		"floor_depth": flt(doc.floor_depth) if doc else 20,
		"objects": objs,
		"stock": stock,
		"receiving": receiving_of(warehouse, racks),
	}


def loose_warehouses(store, racks):
	"""The store itself, or for a group store every warehouse under it that is not a rack."""
	if not frappe.db.get_value("Warehouse", store, "is_group"):
		return [store]
	lft, rgt = frappe.db.get_value("Warehouse", store, ["lft", "rgt"])
	return [
		w
		for w in frappe.get_all("Warehouse", filters={"lft": [">", lft], "rgt": ["<", rgt], "is_group": 0}, pluck="name")
		if w not in racks
	]


def receiving_of(store, racks):
	"""Where stock comes from when it is put on a rack: the store, or its Receiving warehouse."""
	loose = loose_warehouses(store, racks)
	return next((w for w in loose if "receiving" in w.lower()), loose[0] if loose else None)


def rack_stock(warehouses):
	"""Items in each rack warehouse (and in the store itself, shown as 'not on a rack')."""
	out = {w: {"items": [], "qty": 0, "value": 0} for w in warehouses}
	if not warehouses:
		return out
	for b in frappe.db.sql(
		"""select b.warehouse, b.item_code, i.item_name, i.stock_uom as uom, b.actual_qty as qty, b.stock_value as value
		from `tabBin` b join `tabItem` i on i.name = b.item_code
		where b.warehouse in %s and b.actual_qty > 0
		order by b.stock_value desc""",
		[warehouses],
		as_dict=True,
	):
		r = out[b.warehouse]
		r["items"].append(b)
		r["qty"] += flt(b.qty)
		r["value"] += flt(b.value)
	return out


@frappe.whitelist()
def save_layout(warehouse, layout, floor_width=30, floor_depth=20):
	frappe.only_for(("System Manager", "Stock Manager"))
	data = json.loads(layout) if isinstance(layout, str) else layout
	clean = []
	for o in data.get("objects") or []:
		clean.append(
			{
				"id": str(o.get("id") or frappe.generate_hash(length=8)),
				"type": o.get("type") or "rack",
				"name": (o.get("name") or "").strip()[:40],
				"x": flt(o.get("x"), 2),
				"y": flt(o.get("y"), 2),
				"w": max(flt(o.get("w"), 2), 0.2),
				"d": max(flt(o.get("d"), 2), 0.2),
				"levels": cint(o.get("levels")),
				"bays": cint(o.get("bays")),
				"warehouse": o.get("warehouse") or None,
				"color": o.get("color") or None,
			}
		)
	names = [o["name"] for o in clean if o["type"] in RACK_TYPES and o["name"]]
	dupes = {n for n in names if names.count(n) > 1}
	if dupes:
		frappe.throw(_("Two racks have the same name: {0}").format(", ".join(sorted(dupes))))
	name = frappe.db.exists("Warehouse Layout", {"warehouse": warehouse})
	doc = frappe.get_doc("Warehouse Layout", name) if name else frappe.new_doc("Warehouse Layout")
	doc.warehouse = warehouse
	doc.floor_width = flt(floor_width) or 30
	doc.floor_depth = flt(floor_depth) or 20
	doc.layout = json.dumps({"objects": clean}, separators=(",", ":"))
	doc.save(ignore_permissions=True)
	return get_layout(warehouse)


@frappe.whitelist()
def make_rack_warehouses(warehouse, layout, floor_width=30, floor_depth=20):
	"""Give every rack / pallet zone without one its own Warehouse under the store, named '<Store> <Rack>',
	e.g. 'Fabric Store R-01 - NL'. Racks made earlier next to the store are moved under it. Then save the layout."""
	frappe.only_for(("System Manager", "Stock Manager"))
	data = json.loads(layout) if isinstance(layout, str) else layout
	group = group_store(warehouse)
	store = frappe.get_doc("Warehouse", group)
	made = 0
	for o in data.get("objects") or []:
		if o.get("type") not in RACK_TYPES or not o.get("name"):
			continue
		if o.get("warehouse"):
			move_under(o["warehouse"], group)
			continue
		label = f"{store.warehouse_name} {o['name']}"
		existing = frappe.db.get_value("Warehouse", {"warehouse_name": label, "company": store.company})
		if existing:
			o["warehouse"] = existing
			move_under(existing, group)
			continue
		w = frappe.get_doc(
			{
				"doctype": "Warehouse",
				"warehouse_name": label,
				"company": store.company,
				"parent_warehouse": group,
				"warehouse_type": store.warehouse_type,
			}
		).insert()
		o["warehouse"] = w.name
		made += 1
	result = save_layout(group, data, floor_width, floor_depth)
	result["made"] = made
	return result


def move_under(warehouse, group):
	if frappe.db.get_value("Warehouse", warehouse, "parent_warehouse") != group:
		w = frappe.get_doc("Warehouse", warehouse)
		w.parent_warehouse = group
		w.save()


def group_store(store):
	"""Make the store a group so racks can sit inside it. A store with no stock history simply becomes a
	group. A store with stock is renamed '<Store> Receiving' (its stock and history go with it) and a new
	group with the store's name is made above it. Returns the group's name (same as the store's)."""
	w = frappe.get_doc("Warehouse", store)
	if w.is_group:
		return store
	has_history = frappe.db.exists("Stock Ledger Entry", {"warehouse": store}) or frappe.db.exists(
		"Bin", {"warehouse": store, "actual_qty": ["!=", 0]}
	)
	if not has_history:
		frappe.db.delete("Bin", {"warehouse": store})
		w.is_group = 1
		w.save()
		return store
	abbr = frappe.get_cached_value("Company", w.company, "abbr")
	label, parent, wtype = w.warehouse_name, w.parent_warehouse, w.warehouse_type
	receiving = f"{label} Receiving - {abbr}"
	frappe.rename_doc("Warehouse", store, receiving, force=True)
	frappe.db.set_value("Warehouse", receiving, "warehouse_name", f"{label} Receiving")
	frappe.get_doc(
		{
			"doctype": "Warehouse",
			"warehouse_name": label,
			"company": w.company,
			"parent_warehouse": parent,
			"is_group": 1,
			"warehouse_type": wtype,
		}
	).insert()
	move_under(receiving, store)
	# the layout was renamed along with the warehouse link; point it back to the store (now the group)
	frappe.db.set_value("Warehouse Layout", {"warehouse": receiving}, "warehouse", store)
	frappe.msgprint(
		_("{0} is now a group. Its stock moved to {1} under it, and the racks go under it too.").format(store, receiving),
		alert=True,
	)
	return store


@frappe.whitelist()
def regroup(warehouse):
	"""Put the racks of an existing layout under its store (racks made before v55 sat next to the store)."""
	frappe.only_for(("System Manager", "Stock Manager"))
	name = frappe.db.exists("Warehouse Layout", {"warehouse": warehouse})
	if not name:
		frappe.throw(_("No layout for {0}").format(warehouse))
	doc = frappe.get_doc("Warehouse Layout", name)
	result = make_rack_warehouses(warehouse, doc.layout, doc.floor_width, doc.floor_depth)
	frappe.db.commit()
	print(f"{warehouse}: racks are under it now ({result['made']} new rack warehouses).")
	return result
