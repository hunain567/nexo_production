"""Fabric, accessory and packing requirements of an import, worked out with the PLM's own calculation.

For every style a PLM is built in memory only (never saved) from the style's production data, the
order rows of the file and the consumption on the Styles tab, and the PLM methods that run when a PLM
is saved are called on it. So the numbers are the ones the real PLM will show; no formula is repeated here.
Nothing is invented: a marker without consumption stays missing until someone enters it.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt

from nexo_production.nexo_production.doctype.plm.style_loader import CHILD_TABLES, STANDARD_KEYS



def previous_plm(style):
	"""The latest PLM of a style: its markers show the consumption used last time."""
	if not style:
		return None
	return frappe.db.get_value("PLM", {"style": style}, "name", order_by="creation desc")


def production_source(style, copy_from_style=None):
	"""Where the parts, markers and accessories come from: the style itself, else the style chosen to
	copy from. Returns (Style doc or None, label)."""
	for name in (style, copy_from_style):
		if name and frappe.db.exists("Style", name):
			doc = frappe.get_doc("Style", name)
			if doc.get("parts"):
				return doc, _("Style {0}").format(name)
	return None, None


def child_rows(doc, table):
	return [{k: v for k, v in row.as_dict().items() if k not in STANDARD_KEYS and v is not None} for row in doc.get(table) or []]


def prepare_styles(imp):
	"""One Styles row per style of the file and one Consumption row per marker. What the user entered
	(Dress Category, Copy From Style, Extra %, consumption, fabric) is kept when the file is read again."""
	old_styles = {row.style_code: row for row in imp.get("style_rows") or []}
	old_markers = {(row.style_code, row.marker): row for row in imp.get("consumption") or []}

	styles = {}
	for row in imp.items:
		code = row.style_code or _("(no style)")
		entry = styles.setdefault(code, {"style": row.style, "qty": 0, "description": row.product_description})
		entry["qty"] += cint(row.qty)
		entry["style"] = entry["style"] or row.style

	default_extra = flt(frappe.get_meta("PLM").get_field("extra_percent").default)
	imp.set("style_rows", [])
	imp.set("consumption", [])
	for code, entry in styles.items():
		old = old_styles.get(code)
		last_plm = previous_plm(entry["style"])
		extra = flt(old.extra_percent) if old and old.extra_percent is not None else (
			flt(frappe.db.get_value("PLM", last_plm, "extra_percent")) if last_plm else default_extra
		)
		copy_from = old.copy_from_style if old else None
		suggested = None
		if not copy_from and not production_source(entry["style"])[0]:
			# A new style, or one without parts: suggest the closest style that has them.
			suggested = suggest_copy_from(imp.customer, code, entry["description"])
			copy_from = suggested[0] if suggested else None
		source, label = production_source(entry["style"], copy_from)
		if suggested and source:
			label = _("Suggested: Style {0} ({1}% alike), check it").format(suggested[0], suggested[1])
		imp.append(
			"style_rows",
			{
				"style_code": code,
				"style": entry["style"],
				"style_status": "Existing" if entry["style"] else "New",
				"product_description": (entry["description"] or "")[:140],
				"dress_category": (old.dress_category if old else None)
				or (frappe.db.get_value("Style", entry["style"], "dress_category") if entry["style"] else None)
				or (frappe.db.get_value("Style", copy_from, "dress_category") if copy_from else None),
				"copy_from_style": copy_from,
				"source": label,
				"previous_plm": last_plm,
				"extra_percent": extra,
				"total_qty": entry["qty"],
			},
		)
		if not source:
			continue

		previous = {}
		if last_plm:
			for m in frappe.get_all(
				"PLM Marker", filters={"parent": last_plm, "parenttype": "PLM"}, fields=["marker", "consumption", "fabric"]
			):
				previous[m.marker] = m
		file_consumption = file_fabric_consumption(imp, code)
		for m in source.get("markers") or []:
			kept = old_markers.get((code, m.marker))
			row = {
				"style_code": code,
				"marker": m.marker,
				"parts": m.parts,
				"fabric": m.fabric,
				"consumption": flt(m.consumption),
				"uom": m.uom,
				"source": label if flt(m.consumption) > 0 else None,
				"previous_consumption": flt(previous[m.marker].consumption) if m.marker in previous else None,
				"previous_plm": last_plm if m.marker in previous else None,
			}
			if kept:
				# The user's own figures win over everything else.
				row.update({"fabric": kept.fabric, "consumption": flt(kept.consumption), "uom": kept.uom, "source": kept.source})
			elif row["consumption"] <= 0 and row["previous_consumption"]:
				row["consumption"] = row["previous_consumption"]
				row["source"] = _("Previous PLM {0}").format(last_plm)
			elif row["consumption"] <= 0 and file_consumption and len(source.markers) == 1:
				row["consumption"] = file_consumption
				row["source"] = _("File")
			imp.append("consumption", row)


def suggest_copy_from(customer, style_code, description):
	"""(style, score) of the existing style closest to a new one: its name and description against the
	file's description, a bonus for the same customer. Only styles with parts are suggested."""
	from .extractor import normalize
	from .matcher import token_score

	with_parts = set(frappe.get_all("PLM Part", filters={"parenttype": "Style"}, pluck="parent", distinct=True))
	if not with_parts:
		return None
	wanted = normalize(" ".join(filter(None, [style_code, description])))
	best = None
	for style in frappe.get_all(
		"Style", filters={"disabled": 0, "name": ["in", list(with_parts)]}, fields=["name", "style_name", "customer", "dress_category"]
	):
		text = normalize(" ".join(filter(None, [style.name, style.style_name])))
		score = token_score(wanted, text) * 0.8 if wanted and text else 0
		if customer and style.customer == customer:
			score += 20
		if not best or score > best[1]:
			best = (style.name, int(min(score, 100)))
	return best if best and best[1] >= 40 else None


def file_fabric_consumption(imp, style_code):
	values = {flt(m.consumption) for m in imp.materials if m.material_type == "Fabric" and m.style_code == style_code and flt(m.consumption) > 0}
	return values.pop() if len(values) == 1 else None


def calculate(imp):
	"""Run the PLM calculation for every style and fill the Requirements tab and the cost of each style."""
	imp.set("requirements", [])
	imp.set("bom_preview", [])
	warnings = []
	for style_row in imp.get("style_rows") or []:
		missing = []
		source, label = production_source(style_row.style, style_row.copy_from_style)
		if not style_row.style:
			missing.append(
				_("New style: select Dress Category, and Copy From Style to take its parts, markers and accessories.")
				if not (style_row.dress_category and style_row.copy_from_style)
				else _("New style: it is made when the import is approved.")
			)
		if not source:
			missing.append(_("No parts, markers or accessories: enter them on the Style, or select Copy From Style."))
			style_row.missing = "\n".join(missing)
			reset_costs(style_row)
			warnings.append(_("Style {0}: {1}").format(style_row.style_code, " ".join(missing)))
			continue

		markers = [c for c in imp.consumption if c.style_code == style_row.style_code]
		no_consumption = [c.marker for c in markers if flt(c.consumption) <= 0]
		if no_consumption:
			missing.append(_("Consumption missing for marker {0}.").format(", ".join(no_consumption)))
		if not source.get("route"):
			missing.append(_("Style {0} has no Route; operations are needed to make SKUs and BOMs.").format(source.name))

		try:
			plm = build_plm(imp, style_row, source, markers)
		except Exception as e:
			missing.append(_("Calculation failed: {0}").format(frappe.utils.strip_html(str(e))))
			style_row.missing = "\n".join(missing)
			reset_costs(style_row)
			warnings.append(_("Style {0}: {1}").format(style_row.style_code, " ".join(missing)))
			continue

		style_row.planned_qty = plm.total_planned_qty
		style_row.fabric_cost = plm.fabric_cost
		style_row.accessory_cost = plm.accessory_cost
		style_row.packing_cost = plm.packing_cost
		style_row.cost_per_piece = plm.cost_per_piece
		file_fabrics = {
			m.item for m in imp.materials
			if m.material_type == "Fabric" and m.item and m.style_code == style_row.style_code
		}
		plm_fabrics = {m.fabric for m in plm.markers}
		for fabric in sorted(file_fabrics - plm_fabrics):
			missing.append(
				_("The file asks for fabric {0}, but the style uses {1}. If the file is right, change the Fabric of the marker in the Styles tab.").format(
					fabric, ", ".join(sorted(f for f in plm_fabrics if f))
				)
			)
		style_row.missing = "\n".join(missing)
		add_requirements(imp, style_row.style_code, plm)
		add_file_accessories(imp, style_row.style_code, plm)
		if plm.route and not no_consumption:
			try:
				add_bom_preview(imp, style_row.style_code, plm)
			except Exception as e:
				missing.append(_("BOM preview failed: {0}").format(frappe.utils.strip_html(str(e))))
				style_row.missing = "\n".join(missing)
		if missing:
			warnings.append(_("Style {0}: {1}").format(style_row.style_code, " ".join(missing)))
	return warnings


def build_plm(imp, style_row, source, markers):
	"""A PLM in memory with the file's quantities and the style's production data. Never saved."""
	plm = frappe.new_doc("PLM")
	plm.style = style_row.style or source.name
	plm.style_name = source.get("style_name")
	plm.extra_percent = flt(style_row.extra_percent)
	plm.route = source.get("route")
	for row in imp.items:
		if (row.style_code or _("(no style)")) != style_row.style_code:
			continue
		plm.append(
			"quantities",
			{
				"team": row.team or row.team_text,
				"colorway": row.colorway,
				"color": row.color or row.color_text,
				"size": row.size or row.size_text,
				"order_qty": cint(row.qty),
			},
		)
	for table in CHILD_TABLES:
		for values in child_rows(source, table):
			plm.append(table, values)

	# The consumption (and fabric, if the user changed it) entered on the Styles tab.
	by_marker = {c.marker: c for c in markers}
	for part in plm.parts:
		chosen = by_marker.get(part.marker)
		if chosen and chosen.fabric:
			part.fabric = chosen.fabric
	for m in plm.markers:
		chosen = by_marker.get(m.marker)
		if chosen:
			m.consumption = flt(chosen.consumption)
			m.uom = chosen.uom or m.uom

	# The same steps the PLM runs when it is saved.
	plm.set_planned_qty()
	plm.load_markers()
	plm.set_fabric_required()
	plm.set_accessory_qty()
	plm.set_packing_qty()
	plm.set_calculations()
	plm.set_costs()
	return plm


def add_requirements(imp, style_code, plm):
	for row in plm.fabric_calculation:
		imp.append(
			"requirements",
			{
				"style_code": style_code,
				"requirement_type": "Fabric",
				"item": row.fabric,
				"item_name": row.fabric_name,
				"required_qty": row.required_qty,
				"yield_percent": row.yield_percent,
				"total_qty": row.qty_with_yield,
				"uom": row.uom,
				"rate": row.rate,
				"amount": row.amount,
				"source": _("PLM calculation"),
			},
		)
	for row in plm.fabric_required:
		imp.append(
			"requirements",
			{
				"style_code": style_code,
				"requirement_type": "Fabric by Color",
				"item": row.fabric,
				"item_name": row.fabric_name,
				"color": row.part_color,
				"garment_color": row.garment_color,
				"required_qty": row.required_qty,
				"total_qty": row.required_qty,
				"uom": row.uom,
				"source": _("PLM calculation"),
			},
		)
	for row in plm.accessory_calculation:
		imp.append(
			"requirements",
			{
				"style_code": style_code,
				"requirement_type": "Accessory",
				"item": row.item,
				"item_name": row.item_name,
				"required_qty": row.qty,
				"total_qty": row.qty,
				"uom": row.uom,
				"rate": row.rate,
				"amount": row.amount,
				"source": _("PLM calculation"),
			},
		)
	for row in plm.packing_calculation:
		imp.append(
			"requirements",
			{
				"style_code": style_code,
				"requirement_type": "Packing",
				"item": row.item,
				"item_name": row.item_name,
				"required_qty": row.qty,
				"total_qty": row.qty,
				"uom": frappe.db.get_value("Item", row.item, "stock_uom"),
				"rate": row.rate,
				"amount": row.amount,
				"source": _("PLM calculation"),
			},
		)


def add_file_accessories(imp, style_code, plm):
	"""Accessories the customer listed that the style does not have yet: shown with the file's consumption,
	or as missing when the file gives none."""
	in_plm = {row.item for row in plm.accessories} | {row.item for row in plm.packing_items}
	for m in imp.materials:
		if m.material_type != "Accessory" or (m.style_code and m.style_code != style_code):
			continue
		if m.item and m.item in in_plm:
			continue
		consumption = flt(m.consumption)
		qty = consumption * flt(plm.total_planned_qty) if consumption else 0
		imp.append(
			"requirements",
			{
				"style_code": style_code,
				"requirement_type": "Accessory",
				"item": m.item,
				"item_name": frappe.db.get_value("Item", m.item, "item_name") if m.item else m.excel_description[:140],
				"required_qty": qty,
				"total_qty": qty,
				"uom": (frappe.db.get_value("Item", m.item, "stock_uom") if m.item else None),
				"source": _("File, consumption {0} per piece").format(consumption) if consumption else _("File, consumption missing"),
			},
		)


def reset_costs(style_row):
	for field in ("planned_qty", "fabric_cost", "accessory_cost", "packing_cost", "cost_per_piece"):
		style_row.set(field, 0)


@frappe.whitelist()
def use_previous_consumption(name, style_code=None):
	"""Copy the consumption of each style's last PLM into markers that have none."""
	imp = frappe.get_doc("Customer Order Import", name)
	imp.check_permission("write")
	changed = 0
	for row in imp.consumption:
		if (style_code and row.style_code != style_code) or flt(row.consumption) > 0 or not row.previous_consumption:
			continue
		row.consumption = row.previous_consumption
		row.source = _("Previous PLM {0}").format(row.previous_plm)
		changed += 1
	imp.save()
	return changed


def add_bom_preview(imp, style_code, plm):
	"""The SKUs and BOMs the PLM will make, one row per operation, worked out with the PLM's own
	sku_stages, *_sku_rows and bom_plan. No Item or BOM is made: SKU codes are only computed, and an
	SKU that already exists (a reorder) is counted as existing."""
	from nexo_production.nexo_production.doctype.plm.plm import sku_code

	plm.load_route_operations()
	plm.set("skus", [])
	for op, stage in zip(plm.operations, plm.sku_stages()):
		code = sku_code(op.operation)
		if stage == "fabric":
			rows = plm.fabric_sku_rows(op)
		elif stage == "part":
			rows = plm.part_sku_rows(op)
		else:
			rows = plm.garment_sku_rows()
		for row in rows:
			# The same SKU code create_skus gives the Item.
			if row.get("fabric") and not row.get("part"):
				key = "-".join([code, row["fabric"], row["fabric_color"] or "", row["color"] or ""])
			else:
				parts = [row.get("part"), row["color"], row["team"], row["size"]]
				key = "-".join(p for p in [code, plm.style, *parts] if p)
			plm.append("skus", {**row, "operation": op.operation, "operation_type": op.operation_type, "item": key[:140]})

	summary = {}
	for row, qty, materials in plm.bom_plan():
		entry = summary.setdefault(
			row.operation,
			{"count": 0, "existing": 0, "qty": 0, "uom": row.get("uom"), "example": row.item, "inputs": materials, "example_qty": qty},
		)
		entry["count"] += 1
		entry["qty"] += flt(qty)
		if frappe.db.get_value("Item", {"sku_key": row.item}) or frappe.db.exists("Item", row.item):
			entry["existing"] += 1

	stages = dict(zip([op.operation for op in plm.operations], plm.sku_stages()))
	for op in plm.operations:
		entry = summary.get(op.operation)
		if not entry:
			continue
		per_unit = {}
		for item, item_qty in entry["inputs"]:
			per_unit[item] = per_unit.get(item, 0) + flt(item_qty) / (flt(entry["example_qty"]) or 1)
		imp.append(
			"bom_preview",
			{
				"style_code": style_code,
				"operation": op.operation,
				"operation_type": op.operation_type,
				"stage": stages.get(op.operation, "").title(),
				"sku_count": entry["count"],
				"existing_skus": entry["existing"],
				"total_qty": entry["qty"],
				"uom": entry["uom"],
				"example_sku": entry["example"],
				"inputs_per_unit": "\n".join(f"{item}: {round(q, 4)}" for item, q in per_unit.items())[:1000],
			},
		)
