import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from nexo_production.production import (
	allocate,
	book_work_order,
	cancel_stock_entries,
	check_work_order_inputs,
	work_orders_for,
)


class MasterProductionTool(Document):
	"""Book production of a pre-cutting operation (Designing, Printing, Heat Transfer...) for a whole
	Customer Order in one go: one Manufacture Stock Entry per Work Order on submit."""

	def validate(self):
		self.set("items", [row for row in self.items if flt(row.qty) > 0])
		if not self.items:
			frappe.throw(_("Enter Qty to Book on at least one row."))
		for row in self.items:
			if not row.work_order:
				frappe.throw(_("Row {0}: no Work Order. Click Fetch Items again.").format(row.idx))
		self.total_qty = sum(flt(row.qty) for row in self.items)

	@frappe.whitelist()
	def fetch_items(self):
		"""The operation's SKUs across the order's PLMs, with what is still pending on their Work Orders.
		Designing, Printing and Heat Transfer are booked per finished item (color and size) in pieces."""
		filters = {"customer_order": self.customer_order}
		if self.style:
			filters["style"] = self.style
		per_size = size_wise(self.operation)
		rows = {}
		size_rows = []
		for name in frappe.get_all("PLM", filters=filters, pluck="name"):
			plm = frappe.get_doc("PLM", name)
			ops = {op.operation: (op, stage) for op, stage in zip(plm.operations, plm.sku_stages())}
			if self.operation not in ops:
				continue
			op, stage = ops[self.operation]
			if stage != "fabric":
				frappe.throw(
					_("{0} is not before Cutting in {1}. Book it from its Work Orders.").format(self.operation, plm.name)
				)
			if op.operation_type == "Outsourced":
				frappe.throw(
					_("{0} is outsourced in {1}. Book it with a Subcontracting Receipt.").format(self.operation, plm.name)
				)

			pieces = {}
			for q in plm.quantities:
				pieces[q.color] = pieces.get(q.color, 0) + q.planned_qty
			for sku in plm.skus:
				if sku.operation != self.operation:
					continue
				# A fabric SKU can serve several styles of the order; it has one Work Order.
				row = rows.setdefault(
					sku.item,
					{
						"style": plm.style,
						"plm": plm.name,
						"item": sku.item,
						"item_name": sku.item_name,
						"fabric": sku.fabric,
						"fabric_color": sku.fabric_color,
						"color": sku.color,
						"uom": sku.uom,
						"pieces": 0,
					},
				)
				row["pieces"] += pieces.get(sku.color, 0)
			if per_size:
				size_rows += self.size_rows_for(plm)

		if not rows:
			frappe.throw(_("No {0} SKUs in the PLMs of {1}.").format(self.operation, self.customer_order))

		self.set("items", [])
		missing = []
		work_orders = {}
		for row in rows.values():
			wos = work_orders_for(row["item"], self.customer_order)
			if not wos:
				missing.append(row["item"])
				continue
			work_orders[row["item"]] = wos
			if per_size:
				continue
			planned = sum(flt(wo.qty) for wo in wos)
			produced = sum(flt(wo.produced_qty) for wo in wos)
			self.append(
				"items",
				{
					**row,
					"work_order": wos[0].name,
					"planned_qty": planned,
					"produced_qty": produced,
					"qty": max(planned - produced, 0),
				},
			)
		for row in size_rows:
			wos = work_orders.get(row["item"])
			if not wos:
				continue
			booked = booked_pieces(self.customer_order, row["item"], row["finished_item"], self.name)
			self.append(
				"items",
				{
					**row,
					"work_order": wos[0].name,
					"planned_qty": row["pieces"],
					"produced_qty": booked,
					"qty": max(row["pieces"] - booked, 0),
				},
			)
		if missing:
			frappe.msgprint(
				_("No Work Order for: {0}. Make Work Orders from the Customer Order (Create > Work Orders).").format(
					", ".join(missing)
				),
				indicator="orange",
			)

	def size_rows_for(self, plm):
		"""One row per finished item (color, team and size) for each of the operation's fabric SKUs."""
		finished = {}
		for sku in plm.finished_rows():
			item = frappe.db.get_value("Item", {"sku_key": "FG-" + sku.item})
			if item:
				finished[(sku.color, sku.team, sku.size)] = (item, sku.uom)
		out = []
		for sku in plm.skus:
			if sku.operation != self.operation:
				continue
			qty = {}
			for q in plm.quantities:
				if q.color == sku.color:
					key = (q.color, q.team, q.size)
					qty[key] = qty.get(key, 0) + flt(q.planned_qty)
			for key, pcs in qty.items():
				if key not in finished:
					continue
				item, uom = finished[key]
				out.append(
					{
						"style": plm.style,
						"plm": plm.name,
						"item": sku.item,
						"item_name": sku.item_name,
						"fabric": sku.fabric,
						"fabric_color": sku.fabric_color,
						"color": sku.color,
						"finished_item": item,
						"size": key[2],
						"uom": uom,
						"pieces": pcs,
					}
				)
		return out

	def before_submit(self):
		self.check_input_stock()

	def bookings(self):
		"""(row, work order, qty) per row: a SKU's qty is spread over all its Work Orders.
		Rows booked per size are entered in pieces and turned into the SKU's own unit here."""
		result = []
		for row in self.items:
			qty = flt(row.qty) * qty_per_piece(row) if row.finished_item else flt(row.qty)
			for wo, wo_qty in allocate(row.item, self.customer_order, qty):
				result.append((row, wo, wo_qty))
		return result

	def check_input_stock(self):
		check_work_order_inputs([(wo, qty) for _row, wo, qty in self.bookings()])

	def on_submit(self):
		entries = {}
		for row, wo, qty in self.bookings():
			se = book_work_order(wo, qty, self.posting_date, master_production_tool=self.name)
			entries.setdefault(row.name, []).append(se)
		for row in self.items:
			row.db_set("stock_entry", (entries.get(row.name) or [None])[0])

	def on_cancel(self):
		cancel_stock_entries(
			frappe.get_all("Stock Entry", filters={"master_production_tool": self.name, "docstatus": 1}, pluck="name", order_by="creation asc")
		)


SIZE_WISE_PROCESSES = {"designing", "printing", "heat_transfer"}


def size_wise(operation):
	"""Designing, Printing and Heat Transfer are done per garment color and size."""
	from nexo_production.nexo_production.doctype.plm.plm import process_checks

	checks = process_checks(operation)
	if not checks:
		return False
	if isinstance(checks, str):
		checks = [checks]
	return bool(set(checks) & SIZE_WISE_PROCESSES)


def booked_pieces(customer_order, item, finished_item, current=None):
	"""Pieces of one finished item already booked on submitted tools of the order."""
	return flt(
		frappe.db.sql(
			"select sum(i.qty) from `tabMaster Production Tool Item` i join `tabMaster Production Tool` t on t.name = i.parent where t.docstatus = 1 and t.customer_order = %s and i.item = %s and i.finished_item = %s and t.name != %s",
			(customer_order, item, finished_item, current or ""),
		)[0][0]
	)


def qty_per_piece(row):
	"""The SKU's quantity for one garment piece, from its PLM."""
	plm = frappe.get_doc("PLM", row.plm)
	sku = next((r for r in plm.skus if r.item == row.item), None)
	if not sku:
		frappe.throw(_("Row {0}: {1} is not in {2}. Click Fetch Items again.").format(row.idx, row.item, row.plm))
	pieces = sum(flt(q.planned_qty) for q in plm.quantities if q.color == sku.color)
	if pieces <= 0:
		frappe.throw(_("Row {0}: no planned pieces for color {1} in {2}.").format(row.idx, sku.color, row.plm))
	return flt(sku.qty) / pieces

