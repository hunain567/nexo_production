import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

from nexo_production.piece_progress import BUNDLES, piece_route, piece_rows, tracking_mode
from nexo_production.production import (
	allocate,
	book_work_order,
	cancel_stock_entries,
	check_work_order_inputs,
	operation_skus,
)


class ProductionBooking(Document):
	"""Pieces done at one operation from Cutting on, per color, team and size, for orders booked by quantity
	(Production Settings > Quantity). Books the operation's Work Orders the same way a bundle scan does."""

	def validate(self):
		self.set("items", [row for row in self.items if cint(row.qty) > 0])
		if not self.items:
			frappe.throw(_("Enter the pieces done on at least one size."))
		if self.is_new() and tracking_mode(self.customer_order) == BUNDLES:
			frappe.throw(_("{0} is booked with bundles. Scan its bundle tickets instead.").format(self.customer_order))
		plm = frappe.get_cached_doc("PLM", self.plm)
		if plm.customer_order != self.customer_order:
			frappe.throw(_("{0} is not a PLM of {1}.").format(self.plm, self.customer_order))
		route = piece_route(plm)
		if self.operation not in [r.operation for r in route]:
			frappe.throw(_("{0} is not in the route of {1} from Cutting on.").format(self.operation, self.plm))
		self.total_qty = sum(cint(row.qty) for row in self.items)
		if self.docstatus == 0:
			self.check_ready()

	def ready(self):
		"""Pieces ready per color, team and size: never more than the step before has finished."""
		if self.operation == piece_route(frappe.get_cached_doc("PLM", self.plm))[0].operation:
			from nexo_production.nexo_production.page.production_entry.production_entry import cutting_rows

			rows = cutting_rows(self.customer_order, self.plm)[0]
		else:
			rows = piece_rows(self.plm, self.operation)
		return {(r["color"], r["team"] or "", r["size"]): r["pending"] for r in rows}

	def check_ready(self):
		ready = self.ready()
		for row in self.items:
			left = ready.get((row.color, row.team or "", row.size), 0)
			if cint(row.qty) > left:
				frappe.throw(
					_("Row {0}: {1} {2} {3} pcs is more than the {4} ready for {5}.").format(
						row.idx, row.color, row.size, row.qty, left, self.operation
					)
				)

	def outsourced(self):
		return next(
			(r.operation_type == "Outsourced" for r in piece_route(frappe.get_cached_doc("PLM", self.plm)) if r.operation == self.operation),
			False,
		)

	def bookings(self):
		"""(row, work order, qty) for every SKU the operation makes for each row. None when outsourced:
		an outsourced step is only recorded; its stock moves with the subcontracting documents."""
		if self.outsourced():
			return []
		plm = frappe.get_cached_doc("PLM", self.plm)
		out, missing = [], []
		for row in self.items:
			skus = operation_skus(plm, self.operation, row.color, row.team, row.size)
			if not skus:
				frappe.throw(_("No {0} SKUs for {1} {2} in {3}.").format(self.operation, row.color, row.size, self.plm))
			for item in skus:
				allocations = allocate(item, self.customer_order, cint(row.qty))
				if not allocations:
					missing.append(item)
				out += [(row, wo, qty) for wo, qty in allocations]
		if missing:
			frappe.throw(_("No Work Order for {0}. Make Work Orders from the Customer Order.").format(", ".join(missing)))
		return out

	def before_submit(self):
		check_work_order_inputs([(wo, qty) for _row, wo, qty in self.bookings()])

	def on_submit(self):
		entries = {}
		for row, wo, qty in self.bookings():
			entries.setdefault(row.name, []).append(book_work_order(wo, qty, self.posting_date))
		for row in self.items:
			row.db_set("stock_entries", "\n".join(entries.get(row.name, [])))

	def on_cancel(self):
		names = []
		for row in self.items:
			names += [s for s in (row.stock_entries or "").split("\n") if s]
		cancel_stock_entries(names)
