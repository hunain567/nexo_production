import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

from nexo_production.production import (
	allocate,
	book_work_order,
	cancel_stock_entries,
	check_work_order_inputs,
	cutting_operation,
	operation_skus,
)


class CuttingEntry(Document):
	"""Cutting of one style and color: books the Cutting SKUs (every part of each size) and
	makes the bundles, each with all parts of its pieces, that then get scanned through production."""

	def validate(self):
		plm = frappe.get_doc("PLM", self.plm)
		if plm.customer_order != self.customer_order:
			frappe.throw(_("{0} is not a PLM of {1}.").format(self.plm, self.customer_order))
		self.operation = cutting_operation(plm).operation

		self.set_bundle_totals()

	def set_bundle_totals(self):
		"""Sizes Cut is rebuilt from the bundles: one row per color, team and size."""
		plan = {(r.color, r.team or "", r.size): r for r in cutting_plan(self.plm, self.name)}
		rows, count = {}, {}
		for b in self.get("bundles") or []:
			key = (b.color, b.team or "", b.size)
			if cint(b.qty) <= 0:
				frappe.throw(_("Bundles row {0}: enter the pieces.").format(b.idx))
			if key not in plan:
				frappe.throw(_("Bundles row {0}: {1} {2} is not in {3}.").format(b.idx, b.color, b.size, self.plm))
			count[key] = count.get(key, 0) + 1
			b.bundle_no = count[key]
			row = rows.setdefault(key, {**plan[key], "cut_qty": 0, "bundles": 0})
			row["cut_qty"] += cint(b.qty)
			row["bundles"] += 1
		self.set("items", list(rows.values()))
		self.total_cut_qty = sum(cint(row.cut_qty) for row in self.items)
		self.total_bundles = len(self.get("bundles") or [])

	def bookings(self):
		"""(work order, qty) for every part's Cutting SKU of every size row."""
		plm = frappe.get_doc("PLM", self.plm)
		out, missing = [], []
		for row in self.items:
			skus = operation_skus(plm, self.operation, row.color, row.team, row.size)
			if not skus:
				frappe.throw(_("No {0} SKUs for {1} {2}. Click Create > SKUs on {3}.").format(self.operation, row.color, row.size, self.plm))
			for item in skus:
				allocations = allocate(item, self.customer_order, cint(row.cut_qty))
				if not allocations:
					missing.append(item)
				out += [(row, wo, qty) for wo, qty in allocations]
		if missing:
			frappe.throw(_("No Work Order for: {0}. Make Work Orders from the Customer Order (Create > Work Orders).").format(", ".join(missing)))
		return out

	def before_submit(self):
		if not self.get("bundles"):
			frappe.throw(_("Click Enter Bundles and enter at least one bundle."))
		check_work_order_inputs([(wo, qty) for _row, wo, qty in self.bookings()])

	def on_submit(self):
		entries = {}
		for row, wo, qty in self.bookings():
			se = book_work_order(wo, qty, self.posting_date, cutting_entry=self.name)
			entries.setdefault(row.name, []).append(se)

		for b in self.bundles:
			row = next(r for r in self.items if (r.color, r.team or "", r.size) == (b.color, b.team or "", b.size))
			bundle = frappe.get_doc(
				{
					"doctype": "Bundle",
					"status": "Cut",
					"customer_order": self.customer_order,
					"plm": self.plm,
					"style": self.style,
					"cutting_entry": self.name,
					"color": b.color,
					"team": b.team,
					"size": b.size,
					"qty": b.qty,
					"bundle_no": f"{b.bundle_no} / {row.bundles}",
					"last_operation": self.operation,
					"operations": [
						{
							"operation": self.operation,
							"scanned_on": frappe.utils.now_datetime(),
							"scanned_by": frappe.session.user,
							"qty": b.qty,
							"stock_entries": "\n".join(entries.get(row.name, [])),
						}
					],
				}
			)
			bundle.set_next_operation()
			bundle.insert(ignore_permissions=True)
			b.db_set("bundle", bundle.name)
		self.update_cutting_plan()

	def on_cancel(self):
		bundles = frappe.get_all("Bundle", filters={"cutting_entry": self.name, "status": ["!=", "Cancelled"]}, pluck="name")
		scanned = [b for b in bundles if frappe.db.count("Bundle Operation", {"parent": b}) > 1]
		if scanned:
			frappe.throw(_("These bundles are already scanned in later operations; undo those scans first: {0}").format(", ".join(scanned)))
		cancel_stock_entries(frappe.get_all("Stock Entry", filters={"cutting_entry": self.name, "docstatus": 1}, pluck="name"))
		for b in bundles:
			frappe.db.set_value("Bundle", b, {"status": "Cancelled", "next_operation": None})
		self.update_cutting_plan(unlink=True)

	def on_trash(self):
		self.update_cutting_plan(unlink=True)

	def update_cutting_plan(self, unlink=False):
		from nexo_production.nexo_production.doctype.cutting_plan.cutting_plan import update_from_entry

		update_from_entry(self, unlink)


@frappe.whitelist()
def cutting_plan(plm, cutting_entry=None):
	"""Every color, team and size of the PLM with its planned pieces and what other submitted
	Cutting Entries already cut. Feeds the Enter Bundles popup."""
	doc = frappe.get_doc("PLM", plm)
	rows = {}
	for q in doc.quantities:
		row = rows.setdefault(
			(q.color, q.team or "", q.size),
			frappe._dict(color=q.color, team=q.team, size=q.size, planned_qty=0, cut_before=0),
		)
		row.planned_qty += cint(q.planned_qty)

	filters = {"plm": plm, "docstatus": 1}
	if cutting_entry:
		filters["name"] = ["!=", cutting_entry]
	entries = frappe.get_all("Cutting Entry", filters=filters, pluck="name")
	if entries:
		for r in frappe.get_all(
			"Cutting Entry Item",
			filters={"parent": ["in", entries]},
			fields=["color", "team", "size", "cut_qty"],
		):
			row = rows.get((r.color, r.team or "", r.size))
			if row:
				row.cut_before += cint(r.cut_qty)

	order = {s.name: s.sort_order or 0 for s in frappe.get_all("Size", fields=["name", "sort_order"])}
	colors = list(dict.fromkeys(q.color for q in doc.quantities))
	return sorted(rows.values(), key=lambda r: (colors.index(r.color), r.team or "", order.get(r.size, 0)))
