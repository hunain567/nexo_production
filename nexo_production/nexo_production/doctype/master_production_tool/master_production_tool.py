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
		"""The operation's SKUs across the order's PLMs, with what is still pending on their Work Orders."""
		filters = {"customer_order": self.customer_order}
		if self.style:
			filters["style"] = self.style
		rows = {}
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

		if not rows:
			frappe.throw(_("No {0} SKUs in the PLMs of {1}.").format(self.operation, self.customer_order))

		self.set("items", [])
		missing = []
		for row in rows.values():
			wos = work_orders_for(row["item"], self.customer_order)
			if not wos:
				missing.append(row["item"])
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
		if missing:
			frappe.msgprint(
				_("No Work Order for: {0}. Make Work Orders from the Customer Order (Create > Work Orders).").format(
					", ".join(missing)
				),
				indicator="orange",
			)

	def before_submit(self):
		self.check_input_stock()

	def bookings(self):
		"""(work order, qty) per row: a SKU's qty is spread over all its Work Orders."""
		return [
			(row, wo, qty)
			for row in self.items
			for wo, qty in allocate(row.item, self.customer_order, row.qty)
		]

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
