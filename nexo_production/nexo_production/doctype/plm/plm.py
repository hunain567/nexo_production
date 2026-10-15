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
		"""One row per garment color and marker. A new row starts with the garment color; edits are kept."""
		existing = {(row.garment_color, row.marker): row.fabric_color for row in self.marker_colors}
		garment_colors = list(dict.fromkeys(row.color for row in self.quantities))

		self.set("marker_colors", [])
		for color in garment_colors:
			for m in self.markers:
				self.append(
					"marker_colors",
					{
						"garment_color": color,
						"marker": m.marker,
						"fabric": m.fabric,
						"fabric_color": existing.get((color, m.marker)) or color,
					},
				)

	def set_fabric_required(self):
		planned_by_color = {}
		for row in self.quantities:
			planned_by_color[row.color] = planned_by_color.get(row.color, 0) + row.planned_qty
		fabric_color = {(row.garment_color, row.marker): row.fabric_color for row in self.marker_colors}

		totals = {}
		for color, qty in planned_by_color.items():
			for m in self.markers:
				key = (m.fabric, m.fabric_name, fabric_color[(color, m.marker)], m.uom)
				totals[key] = totals.get(key, 0) + qty * flt(m.consumption)

		self.set("fabric_required", [])
		for (fabric, fabric_name, color, uom), qty in totals.items():
			self.append(
				"fabric_required",
				{"fabric": fabric, "fabric_name": fabric_name, "part_color": color, "uom": uom, "required_qty": qty},
			)

		fabric_totals = {}
		for (fabric, fabric_name, color, uom), qty in totals.items():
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

	def set_packing_qty(self):
		for row in self.packing_items:
			if (row.pieces_per_pack or 0) <= 0:
				frappe.throw(_("Packing row {0}: Pieces per Pack must be at least 1.").format(row.idx))
			row.required_qty = math.ceil(self.planned_qty_for(row.size) / row.pieces_per_pack)

	@frappe.whitelist()
	def load_route_operations(self):
		"""Copy the operations of the selected Route."""
		self.set("operations", [])
		if not self.route:
			return
		rows = frappe.get_all(
			"Route Operation",
			filters={"parent": self.route, "parenttype": "Route"},
			fields=["operation", "operation_type", "supplier"],
			order_by="idx",
		)
		for row in rows:
			self.append(
				"operations", {"operation": row.operation, "operation_type": row.operation_type, "supplier": row.supplier}
			)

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
			warehouse = operation_warehouse(op.operation)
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
		self.save()
		frappe.msgprint(_("{0} SKUs ready.").format(len(self.skus)), indicator="green", alert=True)

	def sku_stages(self):
		"""What each operation outputs: "fabric" before Cutting, "part" (cut panels) from Cutting until
		Stitching, "garment" from Stitching on. Without a Cutting operation everything is "garment"."""
		ops = [op.operation.lower() for op in self.operations]
		cutting = next((i for i, op in enumerate(ops) if "cut" in op), None)
		if cutting is None:
			return ["garment"] * len(ops)
		stitching = next((i for i, op in enumerate(ops) if i > cutting and "stitch" in op), cutting + 1)
		return ["fabric" if i < cutting else "part" if i < stitching else "garment" for i in range(len(ops))]

	@frappe.whitelist()
	def create_boms(self):
		"""One BOM per SKU, made for the SKU's planned qty. Each BOM takes the SKU of the step before it:
		fabric -> processed fabric -> cut panels -> stitched garment (+ accessories) -> ... -> packed (+ packing)."""
		if not self.skus:
			frappe.throw(_("Click Create SKUs first."))
		made = 0
		for row, qty, materials in self.bom_plan():
			if not row.bom or not frappe.db.exists("BOM", {"name": row.bom, "docstatus": 1, "is_active": 1}):
				row.bom = self.make_bom(row, qty, materials)
				made += 1
		self.save()
		frappe.msgprint(_("{0} BOMs made, {1} already there.").format(made, len(self.skus) - made), indicator="green", alert=True)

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
			if not (bom_differs(row.bom, qty, items) or any(i["item_code"] in changed_items for i in items)):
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
		fabric_color = {(mc.garment_color, mc.marker): mc.fabric_color for mc in self.marker_colors}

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
						if not pack.size or pack.size == row.size:
							materials.append((pack.item, math.ceil(qty / pack.pieces_per_pack)))
				yield row, qty, materials

	def first_garment_materials(self, row, qty, last_fabric, last_panel, markers, fabric_color):
		"""Stitching: the cut panels of this color, team and size, plus accessories.
		Without a Cutting step the fabric goes in directly."""
		key = (row.color, row.team, row.size)
		materials = [(item, qty) for (part, *rest), item in last_panel.items() if tuple(rest) == key]
		if not materials:
			for m in markers.values():
				fc = fabric_color.get((row.color, m.marker))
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
			uom = frappe.db.get_value("Item", item, "stock_uom")
			if frappe.db.get_value("UOM", uom, "must_be_whole_number"):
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
		bom.insert()
		bom.submit()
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
			frappe.throw(_("Click Create SKUs first."))
		return rows

	def check_ready_for_skus(self):
		if self.is_new():
			frappe.throw(_("Save the PLM before creating SKUs."))
		if not self.operations:
			frappe.throw(_("Add operations in the Operations tab before creating SKUs."))
		missing = [m.marker for m in self.markers if flt(m.consumption) <= 0]
		if missing:
			frappe.throw(_("Enter consumption for marker {0} before creating SKUs.").format(", ".join(missing)))

	def fabric_sku_rows(self, op):
		"""Fabric before cutting: one row per fabric, fabric color and garment color, for the fabrics this operation applies to."""
		checks = process_checks(op.operation)
		fabrics = {p.fabric for p in self.parts if not checks or any(p.get(c) for c in checks)}

		planned_by_color = {}
		colorway = {}
		for row in self.quantities:
			planned_by_color[row.color] = planned_by_color.get(row.color, 0) + row.planned_qty
			colorway.setdefault(row.color, row.colorway)
		markers = {m.marker: m for m in self.markers}
		yields = {r.fabric: flt(r.yield_percent) or 100 for r in self.fabric_calculation}

		rows = {}
		for mc in self.marker_colors:
			if mc.fabric not in fabrics:
				continue
			m = markers[mc.marker]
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
			row["qty"] += planned_by_color.get(mc.garment_color, 0) * flt(m.consumption) * 100 / yields.get(mc.fabric, 100)
		return list(rows.values())

	def part_sku_rows(self, op):
		"""Cut panels: one row per part, garment color, team and size.
		A panel process like Embroidery only takes the parts that have it ticked."""
		fabric_color = {(mc.garment_color, mc.marker): mc.fabric_color for mc in self.marker_colors}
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
						"fabric_color": fabric_color.get((row["color"], part.marker)),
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
