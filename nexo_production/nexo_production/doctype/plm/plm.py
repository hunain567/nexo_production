import math

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from nexo_production.production import default_company, ensure_subcontracting_bom, operation_warehouse

# Customer Order statuses a PLM can be made from.
OPEN_ORDER_STATUSES = ("Confirmed", "In Production")

# SKU prefix used when the Operation has no SKU Code of its own.
DEFAULT_SKU_CODES = {
	"Designing": "DSG",
	"Printing": "PRT",
	"Sublimation Printing": "PRT",
	"Bulk Printing": "BPR",
	"Heat Transfer": "HT",
	"Dyeing": "DYE",
	"Embroidery": "EMB",
	"Handwork": "HW",
	"Cutting": "CUT",
	"Stitching": "STH",
	"Finishing": "FIN",
	"Washing": "WSH",
	"Pressing": "PRS",
	"Packing": "PCK",
}

# Operations that only apply to parts (and their fabrics) that have the matching process ticked.
FABRIC_PROCESSES = {
	"design": ("designing",),
	"print": ("printing", "bulk_printing"),
	"heat transfer": ("heat_transfer",),
	"dye": ("dyeing",),
	"embroider": ("embroidery",),
	"handwork": ("handwork",),
}


class PLM(Document):
	def validate(self):
		self.validate_customer_order()
		if not self.quantities:
			self.load_quantities()
		self.set_planned_qty()
		self.load_markers()
		self.set_fabric_required()
		self.set_accessory_qty()
		self.set_packing_qty()
		self.fill_missing_artwork()
		if self.route and not self.operations:
			self.load_route_operations()
		self.set_calculations()
		self.set_costs()
		self.warn_missing_consumption()

	def after_insert(self):
		self.link_to_customer_order(self.name)

	def on_trash(self):
		self.link_to_customer_order(None)

	def validate_customer_order(self):
		status, revision = frappe.db.get_value("Customer Order", self.customer_order, ["status", "revision"])
		if self.is_new():
			self.order_revision = revision or 0
		if self.is_new() and status not in OPEN_ORDER_STATUSES:
			frappe.throw(
				_("Customer Order {0} is {1}. Confirm it before making a PLM.").format(self.customer_order, status)
			)

		if not frappe.db.exists("Customer Order Item", {"parent": self.customer_order, "style": self.style}):
			frappe.throw(_("Style {0} is not in Customer Order {1}.").format(self.style, self.customer_order))

		other = frappe.db.get_value(
			"PLM", {"customer_order": self.customer_order, "style": self.style, "name": ("!=", self.name)}
		)
		if other:
			frappe.throw(_("PLM {0} already exists for this order and style.").format(other))

	@frappe.whitelist()
	def load_quantities(self):
		"""Copy this style's rows from the Customer Order."""
		self.set("quantities", [])
		if not (self.customer_order and self.style):
			return
		rows = frappe.get_all(
			"Customer Order Item",
			filters={"parent": self.customer_order, "parenttype": "Customer Order", "style": self.style},
			fields=["team", "colorway", "color", "size", "qty"],
			order_by="idx",
		)
		for row in rows:
			self.append(
				"quantities",
				{"team": row.team, "colorway": row.colorway, "color": row.color, "size": row.size, "order_qty": row.qty},
			)
		self.set_planned_qty()

	def set_planned_qty(self):
		factor = 1 + flt(self.extra_percent) / 100
		for row in self.quantities:
			# Round half up: 26 + 5% = 27.3 -> 27, 35 + 5% = 36.75 -> 37
			row.planned_qty = math.floor(row.order_qty * factor + 0.5)
		self.total_order_qty = sum(row.order_qty for row in self.quantities)
		self.total_planned_qty = sum(row.planned_qty for row in self.quantities)

	def validate_parts(self):
		seen = set()
		marker_fabric = {}
		for row in self.parts:
			if row.part_name in seen:
				frappe.throw(_("Part {0} is entered twice.").format(row.part_name))
			seen.add(row.part_name)
			fabric = marker_fabric.setdefault(row.marker, row.fabric)
			if fabric != row.fabric:
				frappe.throw(
					_("Marker {0} has parts in two fabrics ({1}, {2}). One marker is cut from one fabric.").format(
						row.marker, fabric, row.fabric
					)
				)

	@frappe.whitelist()
	def load_markers(self):
		"""Build Markers and Marker Colors from Parts, keeping consumption and colors already entered."""
		self.validate_parts()
		self.set_markers()
		self.set_marker_colors()
		self.set_part_colors()

	def set_markers(self):
		existing = {row.marker: row for row in self.markers}
		markers = {}
		for row in self.parts:
			m = markers.setdefault(row.marker, {"marker": row.marker, "fabric": row.fabric, "parts": []})
			m["parts"].append(row.part_name)

		self.set("markers", [])
		for m in markers.values():
			old = existing.get(m["marker"])
			self.append(
				"markers",
				{
					**m,
					"parts": ", ".join(m["parts"]),
					"fabric_name": frappe.db.get_value("Item", m["fabric"], "item_name"),
					"consumption": flt(old.consumption) if old else 0,
					"uom": (old.uom if old else None) or frappe.db.get_value("Item", m["fabric"], "stock_uom"),
				},
			)

	def set_marker_colors(self):
		"""One row per garment color, team and marker. A new row takes the color this team had for the marker
		in the style's last PLM, else the team's color in the style's Standard Colorway, else the style default,
		else the garment color. Colors entered are kept; an empty colorway is taken from the team."""
		existing = {(r.garment_color, r.team or "", r.marker): r.fabric_color for r in self.marker_colors}
		# a team's colors from the style's Standard Colorway, whatever main color it was saved with
		team_colors = {}
		team_colorway = {}
		for r in self.marker_colors:
			if r.team:
				team_colors.setdefault((r.team, r.marker), r.fabric_color)
				if r.colorway:
					team_colorway.setdefault(r.team, r.colorway)
		previous = self.previous_marker_colors()
		combos = list(dict.fromkeys((q.color, q.team or "", q.colorway or "") for q in self.quantities))

		self.set("marker_colors", [])
		for color, team, colorway in combos:
			colorway = colorway or team_colorway.get(team, "")
			for m in self.markers:
				fabric_color = (
					existing.get((color, team, m.marker))
					or previous.get((color, team, m.marker))
					or (team and team_colors.get((team, m.marker)))
					or existing.get((color, "", m.marker))
					or color
				)
				self.append(
					"marker_colors",
					{
						"garment_color": color,
						"team": team or None,
						"colorway": colorway or None,
						"marker": m.marker,
						"fabric": m.fabric,
						"fabric_color": fabric_color,
					},
				)
		self.set_color_combinations()

	def previous_marker_colors(self):
		"""Team colors used for this style in earlier PLMs, newest first, so a reorder needs no new entry."""
		if not self.style:
			return {}
		rows = frappe.db.sql(
			"""select mc.garment_color, mc.team, mc.marker, mc.fabric_color
			from `tabPLM Marker Color` mc join `tabPLM` p on p.name = mc.parent
			where mc.parenttype = 'PLM' and p.style = %s and p.name != %s and ifnull(mc.team, '') != ''
			order by p.creation desc""",
			(self.style, self.name or ""),
			as_dict=True,
		)
		previous = {}
		for r in rows:
			previous.setdefault((r.garment_color, r.team, r.marker), r.fabric_color)
		return previous

	def set_color_combinations(self):
		"""Same letter (A, B, C...) for teams whose parts have the same colors."""
		groups = {}
		for r in self.marker_colors:
			groups.setdefault((r.garment_color, r.team or ""), []).append((r.marker, r.fabric_color or ""))
		letters, combo_of = {}, {}
		for key, colors in groups.items():
			signature = (key[0], tuple(sorted(colors)))
			letters.setdefault(signature, combination_letter(len(letters)))
			combo_of[key] = letters[signature]
		for r in self.marker_colors:
			r.combination = combo_of[(r.garment_color, r.team or "")]

	def marker_color_map(self):
		return {(r.garment_color, r.team or "", r.marker): r.fabric_color for r in self.marker_colors}

	def set_part_colors(self):
		"""One row per part and team: the part's share of its marker and the team's color for that marker."""
		colors = self.marker_color_map()
		markers = {m.marker: m for m in self.markers}
		parts_per_marker = {}
		for part in self.parts:
			parts_per_marker[part.marker] = parts_per_marker.get(part.marker, 0) + 1
		combos = list(dict.fromkeys((q.color, q.team or "") for q in self.quantities))

		self.set("part_colors", [])
		for part in self.parts:
			m = markers.get(part.marker)
			per_piece = flt(m.consumption) / parts_per_marker[part.marker] if m else 0
			for color, team in combos:
				self.append(
					"part_colors",
					{
						"part_name": part.part_name,
						"fabric": part.fabric,
						"consumption": per_piece,
						"marker": part.marker,
						"garment_color": color,
						"part_color": color_of(colors, color, team, part.marker) or color,
						"team": team or None,
						"uom": m.uom if m else None,
					},
				)

	def order_teams(self):
		return list(dict.fromkeys(q.team for q in self.quantities if q.team))

	@frappe.whitelist()
	def add_artwork(self, artwork_type, parts=None, teams=None, artwork=None, placement=None):
		"""One row per team and part. Without a chosen artwork each team gets its own artwork of the type,
		else the common one. No parts means the whole garment. A row for the same team, part and type is replaced."""
		parts = frappe.parse_json(parts) if parts else []
		teams = frappe.parse_json(teams) if teams else []
		teams = teams or self.order_teams() or [None]
		for team in teams:
			for part in parts or [None]:
				chosen = artwork or find_artwork(artwork_type, team)
				row = next(
					(
						r
						for r in self.get("artworks") or []
						if (r.team or None) == team and (r.part or None) == part and r.artwork_type == artwork_type
					),
					None,
				) or self.append("artworks", {})
				row.update(
					{
						"team": team,
						"part": part,
						"artwork_type": artwork_type,
						"artwork": chosen,
						"placement": placement or row.get("placement"),
					}
				)
		self.fill_missing_artwork()

	@frappe.whitelist()
	def load_previous_artwork(self):
		"""Placements of this style's last PLM, for this order's teams, so a reorder needs no new entry."""
		if self.get("artworks") or not self.style:
			return
		previous = frappe.db.sql(
			"""select p.name from `tabPLM` p
			where p.style = %s and p.name != %s
			and exists (select 1 from `tabPLM Artwork` a where a.parent = p.name and a.parenttype = 'PLM')
			order by p.creation desc limit 1""",
			(self.style, self.name or ""),
		)
		if not previous:
			return
		groups = {}
		for r in frappe.get_all(
			"PLM Artwork",
			filters={"parent": previous[0][0], "parenttype": "PLM"},
			fields=["team", "part", "artwork_type", "artwork", "placement"],
			order_by="idx",
		):
			fixed = r.artwork if r.artwork and not frappe.db.get_value("Artwork", r.artwork, "team") else None
			groups.setdefault((r.part or None, r.artwork_type, fixed, r.placement), set()).add(r.team or None)
		current = self.order_teams()
		for (part, artwork_type, fixed, placement), teams in groups.items():
			use = None
			if fixed and None not in teams:
				use = [t for t in current if t in teams]
				if not use:
					continue
			self.add_artwork(artwork_type, [part] if part else None, use, fixed, placement)

	def fill_missing_artwork(self):
		"""Pick up artwork uploaded after the row was added, and keep image and process in step."""
		for r in self.get("artworks") or []:
			if not r.artwork and r.artwork_type:
				r.artwork = find_artwork(r.artwork_type, r.team)
			if r.artwork:
				r.image, r.artwork_process = frappe.db.get_value("Artwork", r.artwork, ["image", "artwork_process"])
			else:
				r.image = r.artwork_process = None

	def set_fabric_required(self):
		"""Fabric per part color and garment color, and the total per fabric."""
		planned = {}
		for row in self.quantities:
			key = (row.color, row.team or "")
			planned[key] = planned.get(key, 0) + row.planned_qty
		colors = self.marker_color_map()

		totals = {}
		for (color, team), qty in planned.items():
			for m in self.markers:
				part_color = color_of(colors, color, team, m.marker) or color
				key = (m.fabric, m.fabric_name, part_color, color, m.uom)
				totals[key] = totals.get(key, 0) + qty * flt(m.consumption)

		self.set("fabric_required", [])
		for (fabric, fabric_name, part_color, garment_color, uom), qty in totals.items():
			self.append(
				"fabric_required",
				{
					"fabric": fabric,
					"fabric_name": fabric_name,
					"part_color": part_color,
					"garment_color": garment_color,
					"uom": uom,
					"required_qty": qty,
				},
			)

		fabric_totals = {}
		for (fabric, fabric_name, _part_color, _garment_color, uom), qty in totals.items():
			key = (fabric, fabric_name, uom)
			fabric_totals[key] = fabric_totals.get(key, 0) + qty

		self.set("fabric_total", [])
		for (fabric, fabric_name, uom), qty in fabric_totals.items():
			self.append("fabric_total", {"fabric": fabric, "fabric_name": fabric_name, "uom": uom, "required_qty": qty})

	def planned_qty_for(self, size=None, team=None):
		return sum(
			row.planned_qty
			for row in self.quantities
			if (not size or row.size == size) and (not team or row.team == team)
		)

	def set_accessory_qty(self):
		for row in self.accessories:
			row.required_qty = flt(row.consumption) * self.planned_qty_for(row.size, row.team)

	@frappe.whitelist()
	def recalculate(self):
		"""Everything that follows from what is entered, worked out for the open form without saving it."""
		self.set_planned_qty()
		self.set_fabric_required()
		self.set_accessory_qty()
		for row in self.packing_items:
			# while a row is being filled in, no error: it is checked on save
			per_pack = row.pieces_per_pack or 0
			row.required_qty = math.ceil(self.planned_qty_for(row.size) / per_pack) if per_pack > 0 else 0
		self.set_calculations()
		self.set_costs()

	def set_packing_qty(self):
		for row in self.packing_items:
			if (row.pieces_per_pack or 0) <= 0:
				frappe.throw(_("Packing row {0}: Pieces per Pack must be at least 1.").format(row.idx))
			row.required_qty = math.ceil(self.planned_qty_for(row.size) / row.pieces_per_pack)

	@frappe.whitelist()
	def load_route_operations(self):
		"""Copy the operations of the selected Routing, with their stores."""
		from nexo_production.routing import routing_rows

		self.set("operations", [])
		for row in routing_rows(self.route):
			self.append("operations", row)

	def part_yield(self, part):
		"""Combined yield of one part: cutting yield x the yield of each process it goes through. 0 means 100%."""
		result = flt(part.cutting_yield) or 100
		for process in ("printing", "designing", "heat_transfer", "handwork"):
			process_yield = flt(part.get(process + "_yield"))
			if part.get(process) and process_yield > 0:
				result = result * process_yield / 100
		return result

	def set_calculations(self):
		self.set_fabric_calculation()
		self.set_accessory_calculation()
		self.set_packing_calculation()

	def item_rate(self, existing, item):
		"""Rate entered earlier on this PLM, else the item's valuation rate."""
		if existing.get(item):
			return existing[item]
		return flt(frappe.db.get_value("Item", item, "valuation_rate"))

	def set_fabric_calculation(self):
		rates = {row.fabric: flt(row.rate) for row in self.fabric_calculation}
		fabric_yield = {}
		for part in self.parts:
			fabric_yield[part.fabric] = min(fabric_yield.get(part.fabric, 100), self.part_yield(part))

		self.set("fabric_calculation", [])
		for row in self.fabric_total:
			yield_percent = fabric_yield.get(row.fabric) or 100
			qty_with_yield = flt(row.required_qty) * 100 / yield_percent
			rate = self.item_rate(rates, row.fabric)
			self.append(
				"fabric_calculation",
				{
					"fabric": row.fabric,
					"fabric_name": row.fabric_name,
					"uom": row.uom,
					"required_qty": row.required_qty,
					"yield_percent": yield_percent,
					"qty_with_yield": qty_with_yield,
					"rate": rate,
					"amount": qty_with_yield * rate,
				},
			)

	def set_accessory_calculation(self):
		rates = {row.item: flt(row.rate) for row in self.accessory_calculation}
		totals = {}
		for row in self.accessories:
			t = totals.setdefault(row.item, {"item": row.item, "item_name": row.item_name, "uom": row.uom, "qty": 0})
			t["qty"] += flt(row.required_qty)

		self.set("accessory_calculation", [])
		for t in totals.values():
			rate = self.item_rate(rates, t["item"])
			self.append("accessory_calculation", {**t, "rate": rate, "amount": t["qty"] * rate})

	def set_packing_calculation(self):
		rates = {row.item: flt(row.rate) for row in self.packing_calculation}
		totals = {}
		for row in self.packing_items:
			t = totals.setdefault(
				row.item, {"item": row.item, "item_name": row.item_name, "item_type": row.item_type, "qty": 0}
			)
			t["qty"] += row.required_qty or 0

		self.set("packing_calculation", [])
		for t in totals.values():
			rate = self.item_rate(rates, t["item"])
			self.append("packing_calculation", {**t, "rate": rate, "amount": t["qty"] * rate})

	def set_costs(self):
		self.fabric_cost = sum(flt(row.amount) for row in self.fabric_calculation)
		self.accessory_cost = sum(flt(row.amount) for row in self.accessory_calculation)
		self.packing_cost = sum(flt(row.amount) for row in self.packing_calculation)
		self.total_material_cost = self.fabric_cost + self.accessory_cost + self.packing_cost
		self.cost_per_piece = self.total_material_cost / self.total_order_qty if self.total_order_qty else 0

	@frappe.whitelist()
	def create_skus(self):
		"""Make an Item for every operation's output. Items made before are reused, so this can be run again."""
		self.check_ready_for_skus()
		boms = {row.item: row.bom for row in self.skus if row.bom}
		self.set("skus", [])
		for op, stage in zip(self.operations, self.sku_stages()):
			code = sku_code(op.operation)
			warehouse = op.fg_warehouse or operation_warehouse(op.operation)
			if stage == "fabric":
				rows = self.fabric_sku_rows(op)
			elif stage == "part":
				rows = self.part_sku_rows(op)
			else:
				rows = self.garment_sku_rows()
			for row in rows:
				if row.get("fabric") and not row.get("part"):
					key = "-".join([code, row["fabric"], row["fabric_color"], row["color"]])
					item_name = "-".join([code, row["fabric_name"], row["fabric_color"], row["color"]])
				else:
					parts = [row.get("part"), row["color"], row["team"], row["size"]]
					key = "-".join(p for p in [code, self.style, *parts] if p)
					item_name = "-".join(p for p in [code, self.style_name or self.style, *parts] if p)
				item = self.get_or_make_sku(op, key, item_name, row)
				self.append(
					"skus",
					{
						**row,
						"operation": op.operation,
						"operation_type": op.operation_type,
						"item": item,
						"item_name": item_name[:140],
						"bom": boms.get(item),
						"warehouse": warehouse,
					},
				)
		self.sync_finished_items()
		self.save()
		frappe.msgprint(_("{0} SKUs ready.").format(len(self.skus)), indicator="green", alert=True)

	def sync_finished_items(self):
		"""The items the customer buys (one per packed SKU), listed in the Finished Items tab."""
		from nexo_production.nexo_production.doctype.customer_order.customer_order import finished_item

		self.set("finished_items", [])
		for sku in self.finished_rows():
			item = finished_item(self, sku)
			self.append(
				"finished_items",
				{
					"item": item,
					"item_name": frappe.db.get_value("Item", item, "item_name"),
					"color": sku.color,
					"team": sku.team,
					"size": sku.size,
					"qty": sku.qty,
					"source_item": sku.item,
					"bom": frappe.db.get_value("BOM", {"item": item, "docstatus": 1, "is_active": 1}),
				},
			)

	def sku_stages(self):
		"""What each operation outputs: "fabric" before Cutting, "part" (cut panels) from Cutting until
		Stitching, "garment" from Stitching on. Without a Cutting operation everything is "garment"."""
		return operation_stages([op.operation for op in self.operations])

	@frappe.whitelist()
	def create_boms(self):
		"""One BOM per SKU, made for the SKU's planned qty. Each BOM takes the SKU of the step before it:
		fabric -> processed fabric -> cut panels -> stitched garment (+ accessories) -> ... -> packed (+ packing)."""
		if not self.skus:
			frappe.throw(_("Click Create > SKUs first."))
		# Forget BOMs that were cancelled or switched off, so they are made again.
		for row in self.skus:
			if row.bom and not frappe.db.exists("BOM", {"name": row.bom, "docstatus": 1, "is_active": 1}):
				row.bom = None
		before = {row.item: row.bom for row in self.skus}
		# Makes missing BOMs and a new version of every BOM whose input changed (e.g. a process added to a part).
		issues = self.update_boms()
		# the Finished Items' BOMs take the packed SKUs' BOMs, so they are made once those exist
		self.sync_finished_items()
		self.save()
		changed = [row.item for row in self.skus if row.bom != before.get(row.item)]
		if issues:
			frappe.msgprint(
				_("{0} BOMs made or updated. These could not be changed:").format(len(changed))
				+ "<br>" + "<br>".join(issues),
				title=_("BOMs"),
				indicator="orange",
			)
		else:
			frappe.msgprint(
				_("{0} BOMs made or updated, {1} unchanged.").format(len(changed), len(self.skus) - len(changed)),
				indicator="green",
				alert=True,
			)

	def update_boms(self, old_boms=()):
		"""New BOM version for every SKU whose material per piece changed, then retire the old versions.
		old_boms: (operation, BOM) of SKUs that are no longer in the PLM. Returns problems that need a person."""
		step = {op.operation: i for i, op in enumerate(self.operations)}
		issues = []
		retire = [(step.get(op, 0), bom) for op, bom in old_boms]
		changed_items = set()
		for row, qty, materials in self.bom_plan():
			if not row.bom:
				row.bom = self.make_bom(row, qty, materials)
				continue
			items = self.bom_items(materials)
			if not (bom_differs(row.bom, qty, items) or any(i["item_code"] in changed_items for i in items) or stale_child_boms(row.bom)):
				continue
			if open_work_orders(row.bom):
				issues.append(_("{0}: Work Order running on {1}, BOM kept").format(row.item, row.bom))
				continue
			retire.append((step[row.operation], row.bom))
			row.bom = self.make_bom(row, qty, materials)
			changed_items.add(row.item)

		# Later steps first, so no active BOM still points at one being retired.
		for _step, bom in sorted(retire, key=lambda x: -x[0]):
			if open_work_orders(bom):
				issues.append(_("{0} has a running Work Order and stays active").format(bom))
				continue
			doc = frappe.get_doc("BOM", bom)
			if doc.docstatus != 1 or not doc.is_active:
				continue
			doc.is_active = 0
			doc.is_default = 0
			frappe.db.savepoint("retire_bom")
			try:
				doc.save()
			except frappe.ValidationError as e:
				frappe.db.rollback(save_point="retire_bom")
				issues.append(_("{0} stays active: {1}").format(bom, frappe.utils.strip_html(str(e))))
		return issues

	def bom_plan(self):
		"""(SKU row, qty, materials) for every SKU, in route order so each step's input comes first."""
		stage = {op.operation: st for op, st in zip(self.operations, self.sku_stages())}
		garment_ops = [op.operation for op in self.operations if stage[op.operation] == "garment"]
		packing_op = {}
		for row in self.packing_items:
			op = row.operation if row.operation in garment_ops else (garment_ops[-1] if garment_ops else None)
			packing_op.setdefault(op, []).append(row)
		markers = {m.marker: m for m in self.markers}
		parts_per_marker = {}
		for part in self.parts:
			parts_per_marker[part.marker] = parts_per_marker.get(part.marker, 0) + 1
		fabric_color = self.marker_color_map()

		last_fabric, last_panel, last_garment = {}, {}, {}
		for op in self.operations:
			st = stage[op.operation]
			for row in [r for r in self.skus if r.operation == op.operation]:
				qty = flt(row.qty)
				if st == "fabric":
					key = (row.fabric, row.fabric_color, row.color)
					materials = [(last_fabric.get(key) or row.fabric, qty)]
					last_fabric[key] = row.item
				elif st == "part":
					key = (row.part, row.color, row.team, row.size)
					if key in last_panel:
						materials = [(last_panel[key], qty)]
					else:
						part = next(p for p in self.parts if p.part_name == row.part)
						# Consumption is entered per marker; the parts cut from it share it equally.
						per_piece = flt(markers[part.marker].consumption) / parts_per_marker[part.marker]
						source = last_fabric.get((row.fabric, row.fabric_color, row.color)) or row.fabric
						materials = [(source, per_piece * qty)]
					last_panel[key] = row.item
				else:
					key = (row.color, row.team, row.size)
					if key in last_garment:
						materials = [(last_garment[key], qty)]
					else:
						materials = self.first_garment_materials(row, qty, last_fabric, last_panel, markers, fabric_color)
					last_garment[key] = row.item
					for pack in packing_op.get(op.operation, []):
						if (not pack.size or pack.size == row.size) and (pack.pieces_per_pack or 1) <= 1:
							materials.append((pack.item, math.ceil(qty / pack.pieces_per_pack)))
				yield row, qty, materials

	def first_garment_materials(self, row, qty, last_fabric, last_panel, markers, fabric_color):
		"""Stitching: the cut panels of this color, team and size, plus accessories.
		Without a Cutting step the fabric goes in directly."""
		key = (row.color, row.team, row.size)
		materials = [(item, qty) for (part, *rest), item in last_panel.items() if tuple(rest) == key]
		if not materials:
			for m in markers.values():
				fc = color_of(fabric_color, row.color, row.team, m.marker)
				materials.append((last_fabric.get((m.fabric, fc, row.color)) or m.fabric, flt(m.consumption) * qty))
		for acc in self.accessories:
			if (not acc.size or acc.size == row.size) and (not acc.team or acc.team == row.team):
				materials.append((acc.item, flt(acc.consumption) * qty))
		return materials

	def bom_items(self, materials):
		merged = {}
		for item, item_qty in materials:
			merged[item] = merged.get(item, 0) + item_qty
		items = []
		for item, item_qty in merged.items():
			uom = frappe.get_cached_value("Item", item, "stock_uom")
			if frappe.get_cached_value("UOM", uom, "must_be_whole_number"):
				item_qty = math.ceil(round(item_qty, 6))
			items.append({"item_code": item, "qty": flt(item_qty, 4), "uom": uom, "stock_uom": uom, "conversion_factor": 1})
		return items

	def make_bom(self, row, qty, materials):
		items = self.bom_items(materials)
		bom = frappe.get_doc(
			{
				"doctype": "BOM",
				"item": row.item,
				"company": default_company(),
				"quantity": flt(qty, 3),
				"is_active": 1,
				"is_default": 1,
				"rm_cost_as_per": "Valuation Rate",
				"set_rate_of_sub_assembly_item_based_on_bom": 1,
				"plm": self.name,
				"style": self.style,
				"items": items,
			}
		)
		# made as submitted in one go: ERPNext's BOM checks run once, not on save and again on submit
		bom.docstatus = 1
		bom.insert()
		if self.operation_type(row.operation) == "Outsourced":
			ensure_subcontracting_bom(row.item, bom.name, row.operation)
		return bom.name

	def operation_type(self, operation):
		return next((op.operation_type for op in self.operations if op.operation == operation), None)

	@frappe.whitelist()
	def sync_from_order(self):
		"""Bring this PLM, its SKUs and BOMs in line with the latest Customer Order revision.
		Returns the status shown on the Customer Order."""
		revision = frappe.db.get_value("Customer Order", self.customer_order, "revision") or 0
		self.load_quantities()
		self.order_revision = revision
		self.save()

		issues = []
		if self.skus:
			old = {row.item: (row.operation, row.bom) for row in self.skus}
			self.create_skus()
			kept = {r.item for r in self.skus}
			removed = {item: v for item, v in old.items() if item not in kept}
			if any(bom for _op, bom in old.values()):
				issues += self.update_boms([v for v in removed.values() if v[1]])
				self.save()
			for item, (_op, bom) in removed.items():
				# A size the customer dropped: its SKU is switched off, never deleted.
				if not (bom and open_work_orders(bom)):
					frappe.db.set_value("Item", item, "disabled", 1)

		status = _("Up to date (Rev {0})").format(revision)
		if issues:
			status = _("Needs attention: {0}").format("; ".join(issues))
		set_plm_status(self, status)
		return status

	def finished_rows(self):
		"""SKUs of the last garment operation: what the customer buys."""
		stages = self.sku_stages()
		last = next((op.operation for op, st in reversed(list(zip(self.operations, stages))) if st == "garment"), None)
		rows = [r for r in self.skus if r.operation == last] if last else []
		if not rows:
			frappe.throw(_("Click Create > SKUs first."))
		return rows

	def check_ready_for_skus(self):
		if self.is_new():
			frappe.throw(_("Save the PLM before creating SKUs."))
		if not self.parts:
			frappe.throw(_("Add Parts before creating SKUs."))
		if not self.operations:
			frappe.throw(_("Add operations in the Operations tab before creating SKUs."))
		missing = [m.marker for m in self.markers if flt(m.consumption) <= 0]
		if missing:
			frappe.throw(_("Enter consumption for marker {0} before creating SKUs.").format(", ".join(missing)))

	def fabric_sku_rows(self, op):
		"""Fabric before cutting: one row per fabric, fabric color and garment color, for the fabrics this
		operation applies to. Teams that share a fabric color share the row."""
		checks = process_checks(op.operation)
		fabrics = {p.fabric for p in self.parts if not checks or any(p.get(c) for c in checks)}

		planned = {}
		colorway = {}
		for row in self.quantities:
			key = (row.color, row.team or "")
			planned[key] = planned.get(key, 0) + row.planned_qty
			colorway.setdefault(row.color, row.colorway)
		markers = {m.marker: m for m in self.markers}
		yields = {r.fabric: flt(r.yield_percent) or 100 for r in self.fabric_calculation}

		rows = {}
		for mc in self.marker_colors:
			m = markers.get(mc.marker)
			if mc.fabric not in fabrics or not m:
				continue
			if mc.team:
				pieces = planned.get((mc.garment_color, mc.team), 0)
			else:
				pieces = sum(q for (color, _team), q in planned.items() if color == mc.garment_color)
			row = rows.setdefault(
				(mc.fabric, mc.fabric_color, mc.garment_color),
				{
					"fabric": mc.fabric,
					"fabric_name": m.fabric_name or mc.fabric,
					"fabric_color": mc.fabric_color,
					"color": mc.garment_color,
					"colorway": colorway.get(mc.garment_color),
					"uom": m.uom,
					"qty": 0,
				},
			)
			row["qty"] += pieces * flt(m.consumption) * 100 / yields.get(mc.fabric, 100)
		return list(rows.values())

	def part_sku_rows(self, op):
		"""Cut panels: one row per part, garment color, team and size, in the team's color of the part.
		A panel process like Embroidery only takes the parts that have it ticked."""
		colors = self.marker_color_map()
		checks = process_checks(op.operation)
		rows = []
		for part in self.parts:
			if checks and not any(part.get(c) for c in checks):
				continue
			for row in self.garment_sku_rows():
				rows.append(
					{
						**row,
						"part": part.part_name,
						"fabric": part.fabric,
						"fabric_color": color_of(colors, row["color"], row["team"], part.marker),
					}
				)
		return rows

	def garment_sku_rows(self):
		"""One row per garment color, team and size."""
		uom = ensure_pcs_uom()
		rows = {}
		for q in self.quantities:
			row = rows.setdefault(
				(q.color, q.team, q.size),
				{"color": q.color, "colorway": q.colorway, "team": q.team, "size": q.size, "uom": uom, "qty": 0},
			)
			row["qty"] += q.planned_qty
		return list(rows.values())

	def get_or_make_sku(self, op, key, item_name, row):
		key = key[:140]
		existing = frappe.db.get_value("Item", {"sku_key": key}) or (key if frappe.db.exists("Item", key) else None)
		if existing:
			if op.operation_type == "Outsourced":
				frappe.db.set_value("Item", existing, "is_sub_contracted_item", 1)
			return existing

		item = frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": key,
				"item_name": item_name[:140],
				"item_group": ensure_item_group(op.operation),
				"stock_uom": row["uom"],
				"is_stock_item": 1,
				"include_item_in_manufacturing": 1,
				"is_sub_contracted_item": 1 if op.operation_type == "Outsourced" else 0,
				"sku_key": key,
				"production_operation": op.operation,
				"operation_type": op.operation_type,
				"style": None if row.get("fabric") and not row.get("part") else self.style,
				"garment_part": row.get("part"),
				"base_fabric": row.get("fabric"),
				"fabric_color": row.get("fabric_color"),
				"garment_color": row.get("color"),
				"colorway": row.get("colorway"),
				"team": row.get("team"),
				"size": row.get("size"),
			}
		)
		item.insert()
		return item.name

	def warn_missing_consumption(self):
		missing = [m.marker for m in self.markers if flt(m.consumption) <= 0]
		if missing:
			frappe.msgprint(
				_("Enter consumption for marker {0} in the Size Wise Consumption tab.").format(", ".join(missing)),
				indicator="orange",
				alert=True,
			)

	def link_to_customer_order(self, plm):
		frappe.db.set_value(
			"Customer Order Style", {"parent": self.customer_order, "style": self.style}, "plm", plm
		)


def process_checks(operation):
	"""Part checkboxes for an operation like Printing, or None when it applies to every part."""
	name = operation.lower()
	return next((c for word, c in FABRIC_PROCESSES.items() if word in name), None)


def sku_code(operation):
	code = frappe.db.get_value("Operation", operation, "sku_code")
	return code or DEFAULT_SKU_CODES.get(operation) or operation.replace(" ", "")[:3].upper()


def ensure_pcs_uom():
	"""Cut panels and garments are counted in pieces."""
	if not frappe.db.exists("UOM", "Pcs"):
		frappe.get_doc({"doctype": "UOM", "uom_name": "Pcs", "must_be_whole_number": 1}).insert()
	return "Pcs"


def ensure_item_group(name):
	"""SKUs of an operation go in an Item Group named after it, as in the old ERP."""
	if not frappe.db.exists("Item Group", name):
		frappe.get_doc(
			{"doctype": "Item Group", "item_group_name": name, "parent_item_group": "All Item Groups", "is_group": 0}
		).insert()
	return name


def bom_differs(bom, qty, items):
	"""A BOM is a recipe: it only needs a new version when the material per piece (or per kg) changes,
	not when the order qty alone changes."""
	doc = frappe.get_doc("BOM", bom)

	def per_unit(rows, batch):
		out = {}
		for item_code, item_qty in rows:
			out[item_code] = out.get(item_code, 0) + flt(item_qty) / flt(batch)
		return out

	old = per_unit([(i.item_code, i.qty) for i in doc.items], doc.quantity)
	new = per_unit([(i["item_code"], i["qty"]) for i in items], qty)
	if old.keys() != new.keys():
		return True
	return any(abs(old[k] - new[k]) > 0.001 * max(1, abs(new[k])) for k in new)


def open_work_orders(bom):
	return frappe.get_all(
		"Work Order",
		filters={"bom_no": bom, "docstatus": ["<", 2], "status": ["not in", ["Completed", "Stopped", "Closed"]]},
		pluck="name",
	)


def set_plm_status(plm, status):
	frappe.db.set_value(
		"Customer Order Style", {"parent": plm.customer_order, "style": plm.style}, "plm_status", status[:140]
	)


def stale_child_boms(bom):
	"""True when a row of the BOM still points at an older BOM than its item's default one."""
	for r in frappe.get_all("BOM Item", filters={"parent": bom, "parenttype": "BOM"}, fields=["item_code", "bom_no"]):
		default = frappe.db.get_value("Item", r.item_code, "default_bom")
		if default and r.bom_no and r.bom_no != default:
			return True
	return False


def color_of(colors, color, team, marker):
	"""Fabric color of a marker for a garment color and team; a row without team serves every team."""
	return colors.get((color, team or "", marker)) or colors.get((color, "", marker))


def combination_letter(n):
	"""0 -> A, 25 -> Z, 26 -> AA."""
	text = ""
	n += 1
	while n:
		n, r = divmod(n - 1, 26)
		text = chr(65 + r) + text
	return text


def find_artwork(artwork_type, team=None):
	"""The team's own artwork of this type, else the one for every team."""
	if team:
		own = frappe.db.get_value(
			"Artwork", {"artwork_type": artwork_type, "team": team, "disabled": 0}, "name", order_by="modified desc"
		)
		if own:
			return own
	return frappe.db.get_value(
		"Artwork", {"artwork_type": artwork_type, "team": ["is", "not set"], "disabled": 0}, "name", order_by="modified desc"
	)


@frappe.whitelist()
def start_plm_job(plm, action):
	"""Make SKUs and BOMs in the background, so the page does not freeze on big orders."""
	if action not in ("create_skus", "create_boms"):
		frappe.throw(_("Unknown action."))
	frappe.get_doc("PLM", plm).check_permission("write")
	key = "plm_job:" + plm
	if frappe.cache().get_value(key):
		frappe.throw(_("SKUs and BOMs are already being made for {0}. Please wait.").format(plm))
	frappe.cache().set_value(key, action, expires_in_sec=3600)
	frappe.enqueue(
		"nexo_production.nexo_production.doctype.plm.plm.run_plm_job",
		queue="long",
		timeout=3600,
		enqueue_after_commit=True,
		plm=plm,
		action=action,
	)
	return _("Started in the background. You can keep working; this page refreshes when it is done.")


def run_plm_job(plm, action):
	key = "plm_job:" + plm
	try:
		doc = frappe.get_doc("PLM", plm)
		estimate = max(len(doc.skus), 1)
		frappe.publish_progress(2, title=_("Making SKUs and BOMs"), doctype="PLM", docname=plm)
		if action == "create_skus":
			count_progress(doc, "get_or_make_sku", 2, 30, estimate, _("Making SKUs"))
			doc.create_skus()
			doc.reload()
		count_progress(doc, "make_bom", 32, 66, max(len(doc.skus), 1), _("Making BOMs"))
		doc.create_boms()
		frappe.db.commit()
		frappe.publish_progress(100, title=_("Done"), doctype="PLM", docname=plm)
		frappe.publish_realtime(
			"plm_job",
			{"plm": plm, "ok": 1, "message": job_messages() or _("{0}: SKUs and BOMs are ready.").format(plm)},
			user=frappe.session.user,
		)
	except Exception as e:
		frappe.db.rollback()
		frappe.log_error(title="PLM job failed: " + plm)
		frappe.publish_realtime(
			"plm_job",
			{"plm": plm, "ok": 0, "message": _("{0} failed: {1}").format(plm, frappe.utils.strip_html(str(e)))},
			user=frappe.session.user,
		)
	finally:
		frappe.cache().delete_value(key)


def count_progress(doc, method, start, span, estimate, title):
	"""Wrap a PLM method so every tenth call reports progress."""
	original = getattr(doc, method)
	calls = [0]

	def wrapper(*args, **kwargs):
		calls[0] += 1
		if calls[0] % 10 == 1:
			percent = min(start + span * calls[0] / estimate, start + span)
			frappe.publish_progress(percent, title=title, doctype="PLM", docname=doc.name)
		return original(*args, **kwargs)

	setattr(doc, method, wrapper)


def job_messages():
	"""Messages the job printed (e.g. BOMs that could not change), as plain text."""
	out = []
	for m in frappe.local.message_log or []:
		try:
			text = m.get("message") if isinstance(m, dict) else frappe.parse_json(m).get("message")
		except Exception:
			text = None
		if text:
			out.append(frappe.utils.strip_html(text))
	return "<br>".join(out)


def operation_stages(operations):
	"""What each operation of a route outputs (see PLM.sku_stages), from the operation names alone."""
	ops = [(op or "").lower() for op in operations]
	cutting = next((i for i, op in enumerate(ops) if "cut" in op), None)
	if cutting is None:
		return ["garment"] * len(ops)
	stitching = next((i for i, op in enumerate(ops) if i > cutting and "stitch" in op), cutting + 1)
	return ["fabric" if i < cutting else "part" if i < stitching else "garment" for i in range(len(ops))]
