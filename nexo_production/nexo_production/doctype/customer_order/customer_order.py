import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, getdate, now_datetime

from nexo_production.production import default_company, item_warehouse, set_work_order_stores

# Statuses in which a change to Style Detail is a revision that flows to the PLMs.
OPEN_STATUSES = ("Confirmed", "In Production")

# Which status each status may move to.
NEXT_STATUS = {
	"Draft": ("Confirmed", "Cancelled"),
	"Confirmed": ("Draft", "In Production", "Cancelled"),
	"In Production": ("Shipped",),
	"Shipped": (),
	"Cancelled": ("Draft",),
}


class CustomerOrder(Document):
	def validate(self):
		self.validate_dates()
		self.validate_items()
		self.set_styles()
		self.set_totals()
		self.validate_status()
		self.track_revision()

	def on_update(self):
		if self.flags.revised_styles:
			self.sync_plms(self.flags.revised_styles)

	def validate_dates(self):
		if self.ship_date and getdate(self.ship_date) < getdate(self.order_date):
			frappe.throw(_("Ship Date can't be before Order Date."))

	def validate_items(self):
		seen = {}
		for row in self.items:
			if (row.qty or 0) <= 0:
				frappe.throw(_("Row {0}: Qty must be more than 0.").format(row.idx))
			key = (row.style, row.colorway, row.team, row.color, row.size)
			if key in seen:
				frappe.throw(
					_("Row {0} repeats row {1} ({2} / {3} / {4}).").format(
						row.idx, seen[key], row.style, row.color, row.size
					)
				)
			seen[key] = row.idx

	def set_styles(self):
		"""One Styles row per style in Style Detail, keeping the rate and PLM already entered."""
		existing = {row.style: row for row in self.styles}
		totals = {}
		for row in self.items:
			totals[row.style] = totals.get(row.style, 0) + (row.qty or 0)

		self.set("styles", [])
		for style, qty in totals.items():
			old = existing.get(style)
			rate = flt(old.rate) if old else 0
			self.append(
				"styles",
				{
					"style": style,
					"total_qty": qty,
					"rate": rate,
					"amount": rate * qty,
					"plm": old.plm if old else None,
					"plm_status": old.plm_status if old else None,
				},
			)

	def set_totals(self):
		self.order_qty = sum(row.total_qty for row in self.styles)
		self.total_amount = sum(flt(row.amount) for row in self.styles)

	def validate_status(self):
		before = self.get_doc_before_save()
		old_status = before.status if before else None
		if old_status == self.status:
			return
		if old_status and self.status not in NEXT_STATUS[old_status]:
			frappe.throw(_("Status can't move from {0} to {1}.").format(old_status, self.status))
		self.append(
			"status_log", {"status": self.status, "changed_on": now_datetime(), "changed_by": frappe.session.user}
		)

	def track_revision(self):
		"""A change to Style Detail after confirmation becomes a numbered revision with its reason."""
		self.flags.revised_styles = set()
		before = self.get_doc_before_save()
		if not before or before.status not in OPEN_STATUSES:
			return
		changes, styles = item_changes(before.items, self.items)
		if not changes:
			return
		if not (self.revision_reason or "").strip():
			frappe.throw(_("This order is {0}. Enter a Revision Reason for the change.").format(before.status))
		self.revision = (self.revision or 0) + 1
		self.append(
			"revisions",
			{
				"revision": self.revision,
				"revised_on": now_datetime(),
				"revised_by": frappe.session.user,
				"reason": self.revision_reason,
				"changes": "\n".join(changes),
			},
		)
		self.revision_reason = None
		self.flags.revised_styles = styles

	def sync_plms(self, styles):
		"""Update the PLM, SKUs and BOMs of every changed style, so nobody has to open each PLM."""
		counts = {"updated": 0, "attention": 0}
		for row in self.styles:
			if row.style not in styles or not row.plm:
				continue
			frappe.db.savepoint("plm_sync")
			try:
				status = frappe.get_doc("PLM", row.plm).sync_from_order()
			except Exception as e:
				frappe.db.rollback(save_point="plm_sync")
				status = _("Needs attention: {0}").format(frappe.utils.strip_html(str(e)))[:140]
				row.db_set("plm_status", status)
			row.plm_status = status
			counts["attention" if status.startswith(_("Needs attention")) else "updated"] += 1

		dropped = [s for s in styles if s not in {row.style for row in self.styles}]
		message = _("Revision {0}: {1} PLMs updated, {2} need attention.").format(
			self.revision, counts["updated"], counts["attention"]
		)
		if dropped:
			message += " " + _("Styles no longer in the order: {0}. Their PLMs were left as they are.").format(", ".join(dropped))
		frappe.msgprint(message, indicator="orange" if counts["attention"] or dropped else "green")


	@frappe.whitelist()
	def create_sales_order(self):
		"""One draft Sales Order for the whole order: the finished SKUs of every style,
		at the customer's qty and the style rate."""
		self.check_permission("write")
		if self.sales_order and frappe.db.get_value("Sales Order", self.sales_order, "docstatus") != 2:
			frappe.throw(_("Sales Order {0} is already made for this order.").format(self.sales_order))
		if not self.ship_date:
			frappe.throw(_("Enter the Ship Date; it is the Sales Order delivery date."))
		plms = self.style_plms()

		items = []
		for row in self.styles:
			plm = plms[row.style]
			order_qty = {}
			for q in plm.quantities:
				key = (q.color, q.team, q.size)
				order_qty[key] = order_qty.get(key, 0) + q.order_qty
			for sku in plm.finished_rows():
				qty = order_qty.get((sku.color, sku.team, sku.size))
				if qty:
					items.append({"item_code": sku.item, "qty": qty, "rate": flt(row.rate), "delivery_date": self.ship_date})

		so = frappe.get_doc(
			{
				"doctype": "Sales Order",
				"customer": self.customer,
				"company": default_company(),
				"order_type": "Sales",
				"transaction_date": frappe.utils.today(),
				"delivery_date": self.ship_date,
				"po_no": self.customer_po_number,
				"customer_order": self.name,
				"items": items,
			}
		)
		so.insert()
		self.db_set("sales_order", so.name)
		for plm in plms.values():
			plm.db_set("sales_order", so.name)
		frappe.msgprint(
			_("Sales Order {0} made as draft with {1} styles. Check and submit it, then click Create Production Plan.").format(
				so.name, len(plms)
			)
		)
		return so.name

	@frappe.whitelist()
	def create_production_plan(self):
		"""One Production Plan from the submitted Sales Order, at each PLM's planned qty (order qty + extra %)."""
		self.check_permission("write")
		if not self.sales_order or frappe.db.get_value("Sales Order", self.sales_order, "docstatus") != 1:
			frappe.throw(_("Submit the Sales Order first."))
		if self.production_plan and frappe.db.get_value("Production Plan", self.production_plan, "docstatus") != 2:
			frappe.throw(_("Production Plan {0} is already made for this order.").format(self.production_plan))
		plms = self.style_plms()

		so = frappe.get_doc("Sales Order", self.sales_order)
		pp = frappe.get_doc(
			{
				"doctype": "Production Plan",
				"company": so.company,
				"posting_date": frappe.utils.today(),
				"get_items_from": "Sales Order",
				"customer_order": self.name,
				"sales_orders": [
					{
						"sales_order": so.name,
						"sales_order_date": so.transaction_date,
						"customer": so.customer,
						"grand_total": so.grand_total,
					}
				],
			}
		)
		pp.get_items()
		planned = {sku.item: flt(sku.qty) for plm in plms.values() for sku in plm.finished_rows()}
		for row in pp.po_items:
			if row.item_code in planned:
				row.planned_qty = planned[row.item_code]
		# One Work Order per SKU, not one per parent step.
		pp.combine_sub_items = 1
		pp.get_sub_assembly_items()
		# Each step's output goes to its operation's store; the finished goods to the last operation's.
		for row in pp.po_items:
			row.warehouse = item_warehouse(row.item_code)
		outsourced = {}
		for plm in plms.values():
			suppliers = {op.operation: op.supplier for op in plm.operations if op.operation_type == "Outsourced"}
			for sku in plm.skus:
				if sku.operation in suppliers:
					outsourced[sku.item] = (sku.operation, suppliers[sku.operation])
		missing = sorted({f"{op}" for op, supplier in outsourced.values() if not supplier})
		if missing:
			frappe.throw(_("Enter the Supplier for outsourced operation {0} in the PLM Operations tab.").format(", ".join(missing)))
		for row in pp.sub_assembly_items:
			row.fg_warehouse = item_warehouse(row.production_item)
			# Outsourced steps become Subcontracting Purchase Orders instead of Work Orders.
			if row.production_item in outsourced:
				row.type_of_manufacturing = "Subcontract"
				row.supplier = outsourced[row.production_item][1]
		pp.insert()
		self.db_set("production_plan", pp.name)
		for plm in plms.values():
			plm.db_set("production_plan", pp.name)
		frappe.msgprint(
			_("Production Plan {0} made as draft with cutting, stitching and other steps as sub-assemblies.").format(pp.name)
		)
		return pp.name

	@frappe.whitelist()
	def create_work_orders(self):
		"""Work Orders from the submitted Production Plan, one per SKU, with stores set per operation:
		each takes its input from the previous operation's store (raw materials from the default store)
		and puts its output in its own operation's store."""
		self.check_permission("write")
		if not self.production_plan or frappe.db.get_value("Production Plan", self.production_plan, "docstatus") != 1:
			frappe.throw(_("Submit the Production Plan first."))

		pp = frappe.get_doc("Production Plan", self.production_plan)
		if frappe.db.exists("Work Order", {"production_plan": pp.name, "docstatus": ["<", 2]}):
			frappe.throw(_("Work Orders are already made from {0}.").format(pp.name))
		pp.make_work_order()
		new = frappe.get_all("Work Order", filters={"production_plan": pp.name, "docstatus": 0}, pluck="name")

		set_work_order_stores(pp.name)
		self.db_set("work_orders", len(new))
		pos = sorted(
			set(
				frappe.get_all(
					"Purchase Order Item", filters={"production_plan": pp.name, "docstatus": 0}, pluck="parent"
				)
			)
		)
		msg = _("{0} Work Orders made and submitted.").format(len(new))
		if pos:
			msg += "<br>" + _(
				"{0} Subcontracting Purchase Orders made as draft for outsourced operations: {1}. "
				"Submit each, then make its Subcontracting Order from it."
			).format(len(pos), ", ".join(pos))
		frappe.msgprint(msg)
		return len(new)

	def style_plms(self):
		"""PLM of every style; all of them need SKUs before the order can go to sales and production."""
		missing = [row.style for row in self.styles if not row.plm]
		if missing:
			frappe.throw(_("Make the PLM for {0} first.").format(", ".join(missing)))
		plms = {row.style: frappe.get_doc("PLM", row.plm) for row in self.styles}
		no_skus = [plm.name for plm in plms.values() if not plm.skus]
		if no_skus:
			frappe.throw(_("Click Create SKUs and Create BOMs on {0} first.").format(", ".join(no_skus)))
		return plms


def item_changes(old_rows, new_rows):
	"""Readable lines for what changed in Style Detail, and the styles touched."""

	def qty_by_key(rows):
		return {(r.style, r.colorway, r.team, r.color, r.size): r.qty or 0 for r in rows}

	def label(key):
		style, colorway, team, color, size = key
		return " ".join(x for x in (style, color, team, size) if x)

	old, new = qty_by_key(old_rows), qty_by_key(new_rows)
	changes, styles = [], set()
	for key in list(old) + [k for k in new if k not in old]:
		before, after = old.get(key), new.get(key)
		if before == after:
			continue
		styles.add(key[0])
		if before is None:
			changes.append(_("{0}: added {1}").format(label(key), after))
		elif after is None:
			changes.append(_("{0}: removed (was {1})").format(label(key), before))
		else:
			changes.append(_("{0}: {1} -> {2}").format(label(key), before, after))
	return changes, styles
