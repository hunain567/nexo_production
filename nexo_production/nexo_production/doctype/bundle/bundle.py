import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime, nowdate

from nexo_production.production import (
	allocate,
	book_work_order,
	cancel_stock_entries,
	check_work_order_inputs,
	operation_skus,
	plm_route,
)


class Bundle(Document):
	"""Cut pieces of one color, team and size, with all their parts, that move through production together."""

	def route(self):
		"""Operations from Cutting on, in order."""
		ops = plm_route(frappe.get_cached_doc("PLM", self.plm))
		start = next(i for i, r in enumerate(ops) if r.stage == "part")
		return ops[start:]

	def set_next_operation(self):
		done = {r.operation for r in self.operations}
		nxt = next((r.operation for r in self.route() if r.operation not in done), None)
		self.next_operation = nxt
		if self.operations:
			self.last_operation = self.operations[-1].operation
		if self.status != "Cancelled":
			self.status = "Completed" if not nxt else ("Cut" if len(self.operations) <= 1 else "In Production")

	def scan(self, operation, posting_date=None):
		"""Book this bundle's pieces for an operation: every part's SKU before Stitching, the garment after."""
		if self.status == "Cancelled":
			frappe.throw(_("Bundle {0} is cancelled.").format(self.name))
		done = next((r for r in self.operations if r.operation == operation), None)
		if done:
			frappe.throw(_("Bundle {0} was already scanned for {1} on {2}.").format(self.name, operation, frappe.format(done.scanned_on, "Datetime")))
		route = {r.operation: r for r in self.route()}
		if operation not in route:
			frappe.throw(_("{0} is not in the route of {1}.").format(operation, self.style))
		if operation != self.next_operation:
			frappe.throw(_("Bundle {0} is not ready for {1}: next is {2}.").format(self.name, operation, self.next_operation or _("nothing (completed)")))

		entries = []
		if route[operation].operation_type != "Outsourced":
			plm = frappe.get_doc("PLM", self.plm)
			bookings = []
			for item in operation_skus(plm, operation, self.color, self.team, self.size):
				allocations = allocate(item, self.customer_order, self.qty)
				if not allocations:
					frappe.throw(_("No Work Order for {0}. Make Work Orders from the Customer Order.").format(item))
				bookings += allocations
			if not bookings:
				frappe.throw(_("No {0} SKUs for this bundle in {1}.").format(operation, self.plm))
			check_work_order_inputs(bookings)
			entries = [book_work_order(wo, qty, posting_date or nowdate(), bundle=self.name) for wo, qty in bookings]

		self.append(
			"operations",
			{
				"operation": operation,
				"scanned_on": now_datetime(),
				"scanned_by": frappe.session.user,
				"qty": self.qty,
				"stock_entries": "\n".join(entries),
			},
		)
		self.set_next_operation()
		self.save(ignore_permissions=True)

	@frappe.whitelist()
	def undo_last_scan(self):
		frappe.only_for(("Manufacturing Manager", "System Manager"))
		if len(self.operations) <= 1:
			frappe.throw(_("Only the Cutting is booked. Cancel the Cutting Entry to undo it."))
		last = self.operations[-1]
		cancel_stock_entries([s for s in (last.stock_entries or "").split("\n") if s])
		self.remove(last)
		self.set_next_operation()
		self.save(ignore_permissions=True)
		frappe.msgprint(_("{0} scan undone.").format(last.operation), alert=True, indicator="green")


SCAN_ALL_ROLES = ("Manufacturing Manager", "System Manager")


def may_scan_all(user=None):
	return bool(set(SCAN_ALL_ROLES) & set(frappe.get_roles(user or frappe.session.user)))


def user_operations(user=None):
	"""Operations whose Scan Users list has this user (Operation > Scan Users)."""
	return frappe.get_all(
		"Operation Scan User",
		filters={"user": user or frappe.session.user, "parenttype": "Operation"},
		pluck="parent",
	)


@frappe.whitelist()
def scan_bundle(bundle, operation):
	"""Called by the Bundle Scan page. Errors come back as a message so scanning can go on.
	Each department scans only its own operation, so nobody books a step that has not happened."""
	frappe.has_permission("Bundle", "write", throw=True)
	if not may_scan_all() and operation not in user_operations():
		return {"ok": False, "bundle": bundle, "message": _("You are not a Scan User of {0}. Ask your manager to add you in Operation {0} > Scan Users.").format(operation)}
	bundle = (bundle or "").strip().upper()
	if not frappe.db.exists("Bundle", bundle):
		return {"ok": False, "bundle": bundle, "message": _("No bundle {0}.").format(bundle)}
	frappe.db.savepoint("bundle_scan")
	try:
		doc = frappe.get_doc("Bundle", bundle)
		doc.scan(operation)
	except frappe.ValidationError as e:
		frappe.db.rollback(save_point="bundle_scan")
		frappe.clear_messages()
		info = frappe.db.get_value("Bundle", bundle, ["style", "color", "size", "team", "qty"], as_dict=True) or {}
		return {"ok": False, "bundle": bundle, **info, "message": str(e) or _("Could not book this bundle.")}
	frappe.clear_messages()
	return {
		"ok": True,
		"bundle": doc.name,
		"style": doc.style,
		"color": doc.color,
		"team": doc.team,
		"size": doc.size,
		"qty": doc.qty,
		"next_operation": doc.next_operation,
	}


@frappe.whitelist()
def scan_operations():
	"""Operations this user may scan, in route order: those after Cutting in the Routes, limited to the
	user's departments (Operation > Scan Users); managers get all."""
	ops = []
	for route in frappe.get_all("Route", filters={"disabled": 0}, pluck="name"):
		rows = frappe.get_all("Route Operation", filters={"parent": route, "parenttype": "Route"}, pluck="operation", order_by="idx asc")
		cut = next((i for i, op in enumerate(rows) if "cut" in op.lower()), None)
		if cut is None:
			continue
		for op in rows[cut + 1 :]:
			if op not in ops:
				ops.append(op)
	if not may_scan_all():
		mine = set(user_operations())
		ops = [op for op in ops if op in mine]
	return ops
