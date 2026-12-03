import re

import frappe
from frappe.utils import strip_html

SIDE_TYPES = ("Hologram", "Label", "Hang Tag")


def plm_order_sheet(plm):
	"""Everything the PLM Order Sheet print needs, worked out once."""
	doc = frappe.get_doc("PLM", plm)
	co = frappe.get_doc("Customer Order", doc.customer_order) if doc.customer_order else frappe._dict()
	style = frappe.db.get_value("Style", doc.style, ["style_name", "description", "image"], as_dict=True) or frappe._dict()

	sizes = list(dict.fromkeys(q.size for q in doc.quantities))
	rows = {}
	for q in doc.quantities:
		key = (q.color, q.colorway or "", q.team or "")
		row = rows.setdefault(
			key, {"color": q.color, "colorway": q.colorway or q.color, "team": q.team or "", "qty": {}, "total": 0}
		)
		row["qty"][q.size] = row["qty"].get(q.size, 0) + (q.order_qty or 0)
		row["total"] += q.order_qty or 0
	rows = list(rows.values())
	size_totals = {s: sum(r["qty"].get(s, 0) for r in rows) for s in sizes}

	names = {}

	def artwork_name(name):
		if name and name not in names:
			names[name] = frappe.db.get_value("Artwork", name, "artwork_name") or name
		return names.get(name, "")

	cells, columns, groups = {}, [], {}
	for a in doc.get("artworks") or []:
		cells[(a.team or "", a.artwork_type, a.part or "")] = frappe._dict(
			image=a.image, process=a.artwork_process, name=artwork_name(a.artwork)
		)
		if a.artwork_type not in SIDE_TYPES and (a.artwork_type, a.part or "") not in columns:
			columns.append((a.artwork_type, a.part or ""))
		if a.artwork_type in ("Label", "Hang Tag") and a.artwork:
			g = groups.setdefault(
				a.artwork, {"name": artwork_name(a.artwork), "type": a.artwork_type, "image": a.image, "teams": []}
			)
			if a.team and a.team not in g["teams"]:
				g["teams"].append(a.team)

	all_teams = [r["team"] for r in rows if r["team"]]
	by_teams = {}
	for g in groups.values():
		by_teams.setdefault(tuple(g["teams"]), []).append(g)
	accessory_groups = [
		{"teams": list(t), "all": not t or set(t) == set(all_teams), "items": items} for t, items in by_teams.items()
	]

	marker_parts = {m.marker: m.parts for m in doc.markers}
	combos = {}
	for mc in doc.marker_colors:
		c = combos.setdefault(mc.combination or "-", {"teams": [], "colors": {}})
		if mc.team and mc.team not in c["teams"]:
			c["teams"].append(mc.team)
		c["colors"][mc.marker] = mc.fabric_color

	fabrics = list(dict.fromkeys(m.fabric_name or m.fabric for m in doc.markers))
	gsm = list(dict.fromkeys(g for f in fabrics for g in re.findall(r"(\d+)\s*GSM", f or "", re.I)))

	return frappe._dict(
		company=frappe.db.get_single_value("Global Defaults", "default_company"),
		customer=co.get("customer_name") or co.get("customer") or doc.customer,
		po_no=co.get("customer_po_number") or doc.customer_po_number,
		po_date=co.get("order_date"),
		ship_date=co.get("ship_date"),
		sales_order=doc.sales_order,
		so_date=frappe.db.get_value("Sales Order", doc.sales_order, "transaction_date") if doc.sales_order else None,
		total=sum(r["total"] for r in rows),
		fabrics=fabrics,
		gsm=[g + "g" for g in gsm],
		style_name=style.get("style_name") or doc.style_name,
		description=strip_html(style.get("description") or doc.description or ""),
		image=doc.image or style.get("image"),
		sizes=sizes,
		rows=rows,
		size_totals=size_totals,
		columns=columns,
		cells=cells,
		accessory_groups=accessory_groups,
		combos=combos,
		marker_parts=marker_parts,
		accessories=[
			frappe._dict(
				name=a.item_name or a.item,
				qty=a.consumption,
				uom=a.uom,
				image=frappe.db.get_value("Item", a.item, "image"),
			)
			for a in doc.accessories
		],
		packing=[(p.item_name or p.item, p.pieces_per_pack) for p in doc.packing_items],
		notes=[line.strip() for line in (doc.instructions or "").splitlines() if line.strip()],
	)
