import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, getdate, now_datetime

from nexo_production.production import default_company, held_qty, item_warehouse, set_work_order_stores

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
		self.validate_order_category()
		self.validate_dates()
		self.validate_items()
		self.set_styles()
		self.set_totals()
		self.validate_status()
		self.track_revision()

	def on_update(self):
		if self.flags.revised_styles:
			self.sync_plms(self.flags.revised_styles)

	def validate_order_category(self):
		"""Club or Bulk is needed by the time the order is confirmed (the form asks for it from the start). A Draft
		from Customer Order Import can be saved without it; orders confirmed before the field existed stay as they are."""
		if self.order_category or self.status == "Draft":
			return
		before = self.get_doc_before_save()
		if self.is_new() or (before and before.status == "Draft"):
			frappe.throw(_("Select the Order Category: Club or Bulk."))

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
	def create_plms(self):
		"""A PLM for every style that has none yet, filled with the style's own data. A style that can't be
		made is left out with its reason; the others are still made."""
		from nexo_production.nexo_production.doctype.plm.style_loader import get_style_data

		self.check_permission("write")
		if self.status not in OPEN_STATUSES:
			frappe.throw(_("Confirm the order before making its PLMs."))
		made, skipped = [], []
		muted = frappe.flags.mute_messages
		# the messages of each PLM are for its own form
		frappe.flags.mute_messages = True
		try:
			for row in self.styles:
				if row.plm:
					continue
				frappe.db.savepoint("create_plm")
				try:
					data = get_style_data(row.style)
					plm = frappe.get_doc(
						{"doctype": "PLM", "customer_order": self.name, "style": row.style, **data}
					).insert()
					made.append({"style": row.style, "plm": plm.name, "no_parts": not plm.parts})
				except frappe.PermissionError:
					raise
				except Exception as e:
					frappe.db.rollback(save_point="create_plm")
					frappe.log_error(title=f"PLM of {self.name} / {row.style}")
					skipped.append({"style": row.style, "reason": frappe.utils.strip_html(str(e))})
		finally:
			frappe.flags.mute_messages = muted
		return {"made": made, "skipped": skipped}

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
					fg = finished_item(plm, sku)
					items.append(
						{
							"item_code": fg,
							"qty": qty,
							"rate": flt(row.rate),
							"delivery_date": self.ship_date,
							"warehouse": item_warehouse(fg),
						}
					)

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
			_("Sales Order {0} made as draft with {1} styles. Check the rates and submit it: the Production Plan and Work Orders are made by themselves.").format(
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
		planned = {finished_item(plm, sku): flt(sku.qty) for plm in plms.values() for sku in plm.finished_rows()}
		for row in pp.po_items:
			if row.item_code in planned:
				row.planned_qty = planned[row.item_code]
			# Always explode the item's current BOM, not the one saved on the Sales Order row.
			row.bom_no = frappe.db.get_value("Item", row.item_code, "default_bom") or row.bom_no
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
		for po in pos:
			frappe.db.set_value("Purchase Order", po, "customer_order", self.name)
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
			frappe.throw(_("Click Create > SKUs and Create > BOMs on {0} first.").format(", ".join(no_skus)))
		return plms


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def designer_query(doctype, txt, searchfield, start, page_len, filters):
	"""Enabled users who have the Designer role."""
	return frappe.db.sql(
		"""select distinct u.name, u.full_name from `tabUser` u
		join `tabHas Role` r on r.parent = u.name and r.parenttype = 'User' and r.role = 'Designer'
		where u.enabled = 1 and (u.name like %(txt)s or u.full_name like %(txt)s)
		order by u.full_name limit %(start)s, %(page_len)s""",
		{"txt": f"%{txt}%", "start": start, "page_len": page_len},
	)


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


@frappe.whitelist()
def team_colorways(style):
	"""{team: colorway} of a style: its Standard Colorway (the style's Marker Colors), else the latest order of it."""
	frappe.has_permission("Style", "read", style, throw=True)
	out = {}
	for r in frappe.get_all(
		"PLM Marker Color",
		filters={"parenttype": "Style", "parent": style, "team": ["is", "set"], "colorway": ["is", "set"]},
		fields=["team", "colorway"],
		order_by="idx",
	):
		out.setdefault(r.team, r.colorway)
	for r in frappe.db.sql(
		"""select i.team, i.colorway from `tabCustomer Order Item` i
		join `tabCustomer Order` co on co.name = i.parent
		where i.style = %s and co.docstatus < 2 and ifnull(i.team, '') != '' and ifnull(i.colorway, '') != ''
		order by co.creation desc""",
		style,
		as_dict=True,
	):
		out.setdefault(r.team, r.colorway)
	return out


@frappe.whitelist()
def production_status(customer_order):
	"""Where each style of the order is now: per operation how much is done (bundle scans from Cutting on,
	Work Orders for the fabric steps before it), and the pieces sitting at each operation right now."""
	from nexo_production.production import plm_route

	co = frappe.get_doc("Customer Order", customer_order)
	co.check_permission("read")

	from nexo_production.piece_progress import done_by_style, waiting_pieces

	# pieces from Cutting on: bundle scans or quantity bookings, whichever way the order is booked
	scanned = {(style, op): d for (_co, style, op), d in done_by_style([customer_order]).items()}

	waiting = {}
	for r in frappe.db.sql(
		"""select style, next_operation, sum(qty) as qty from `tabBundle`
		where customer_order = %s and status not in ('Cancelled', 'Completed') and ifnull(next_operation, '') != ''
		group by style, next_operation""",
		customer_order,
		as_dict=True,
	):
		waiting[(r.style, r.next_operation)] = flt(r.qty)
	for (_co, style, op), qty in waiting_pieces([customer_order]).items():
		waiting[(style, op)] = waiting.get((style, op), 0) + qty

	fabric = {}
	for r in frappe.db.sql(
		"""select i.style, wo.production_operation as operation, sum(wo.qty) as qty, sum(wo.produced_qty) as produced,
			max(wo.stock_uom) as uom
		from `tabWork Order` wo join `tabItem` i on i.name = wo.production_item
		where wo.customer_order = %s and wo.docstatus = 1
		group by i.style, wo.production_operation""",
		customer_order,
		as_dict=True,
	):
		fabric[(r.style, r.operation)] = r

	styles = []
	totals = {"ordered": 0, "cut": 0, "finished": 0}
	for row in co.styles:
		qty = flt(row.total_qty)
		plm = frappe.get_doc("PLM", row.plm) if row.plm and frappe.db.exists("PLM", row.plm) else None
		route = plm_route(plm) if plm else default_route()
		ops = []
		for op in route:
			if op.stage == "fabric":
				w = fabric_progress(customer_order, plm, op.operation) if plm else fabric.get((row.style, op.operation))
				planned, done = (flt(w.qty), flt(w.produced)) if w else (0, 0)
				first_on, last_on = (w.get("first_on"), w.get("last_on")) if w else (None, None)
				ops.append(
					{
						"operation": op.operation,
						"stage": op.stage,
						"type": op.operation_type,
						"done": round(done, 2),
						"of": round(planned, 2),
						"uom": (w.uom if w else None) or "kg",
						"pct": min(round(done * 100 / planned), 100) if planned else 0,
						"first_on": str(getdate(first_on)) if first_on else None,
						"last_on": str(getdate(last_on)) if last_on else None,
					}
				)
			else:
				sc = scanned.get((row.style, op.operation))
				done = flt(sc.qty) if sc else 0
				ops.append(
					{
						"operation": op.operation,
						"stage": op.stage,
						"type": op.operation_type,
						"done": done,
						"of": qty,
						"uom": "pcs",
						"pct": min(round(done * 100 / qty), 100) if qty else 0,
						"waiting": waiting.get((row.style, op.operation), 0),
						"first_on": str(getdate(sc.first_on)) if sc else None,
						"last_on": str(getdate(sc.last_on)) if sc else None,
					}
				)
		garment_ops = [o for o in ops if o["stage"] != "fabric"]
		cut = garment_ops[0]["done"] if garment_ops else 0
		for o in ops:
			# a fabric step with no Work Order or PO found: cutting can't start before it, so it is at least as far
			if o["stage"] == "fabric" and not o["of"] and cut:
				o.update(pct=min(round(cut * 100 / qty), 100) if qty else 0, inferred=1)
		finished = garment_ops[-1]["done"] if garment_ops else 0
		styles.append(
			{
				"style": row.style,
				"style_name": frappe.db.get_value("Style", row.style, "style_name"),
				"plm": row.plm,
				"qty": qty,
				"cut": cut,
				"finished": finished,
				"not_cut": max(qty - cut, 0),
				"pct": min(round(finished * 100 / qty), 100) if qty else 0,
				"operations": ops,
				"last_operation": garment_ops[-1]["operation"] if garment_ops else None,
			}
		)
		totals["ordered"] += qty
		totals["cut"] += cut
		totals["finished"] += finished
	totals["in_process"] = max(totals["cut"] - totals["finished"], 0)
	totals["pct"] = min(round(totals["finished"] * 100 / totals["ordered"]), 100) if totals["ordered"] else 0
	return {"totals": totals, "styles": styles}


def default_route():
	"""For a style without a PLM yet: the operations from Cutting on of the first Routing that has Cutting."""
	from nexo_production.routing import routing_rows, routings

	for route in routings():
		ops = routing_rows(route)
		cut = next((i for i, r in enumerate(ops) if "cut" in (r.operation or "").lower()), None)
		if cut is None:
			continue
		stitch = next((i for i, r in enumerate(ops) if i > cut and "stitch" in r.operation.lower()), cut + 1)
		return [
			frappe._dict(operation=r.operation, operation_type=r.operation_type, stage="part" if i < stitch else "garment")
			for i, r in enumerate(ops)
			if i >= cut
		]
	return []


def fabric_progress(customer_order, plm, operation):
	"""Planned and done qty of a fabric step: its SKUs' Work Orders (in house) and subcontracting Purchase Orders
	(received qty) of this order."""
	items = list({r.item for r in plm.skus if r.operation == operation and r.item})
	if not items:
		return None
	wo = frappe.db.sql(
		"""select sum(qty), sum(produced_qty), max(stock_uom) from `tabWork Order`
		where customer_order = %s and docstatus = 1 and production_item in %s""",
		(customer_order, items),
	)[0]
	held = held_qty([customer_order])
	wo = (wo[0], flt(wo[1]) + sum(held.get((customer_order, i), 0) for i in items), wo[2])
	# outsourced: the subcontracting Purchase Order carries the SKU as fg_item; what came back is on the
	# Subcontracting Order made from it
	po_qty = flt(
		frappe.db.sql(
			"""select sum(poi.fg_item_qty) from `tabPurchase Order Item` poi join `tabPurchase Order` po on po.name = poi.parent
			where po.docstatus = 1 and poi.fg_item in %s and po.customer_order = %s""",
			(items, customer_order),
		)[0][0]
	)
	sco = frappe.db.sql(
		"""select sum(sci.qty), sum(sci.received_qty), max(sci.stock_uom)
		from `tabSubcontracting Order Item` sci
		join `tabSubcontracting Order` sco on sco.name = sci.parent
		join `tabPurchase Order` po on po.name = sco.purchase_order
		where sco.docstatus = 1 and sci.item_code in %s and po.customer_order = %s""",
		(items, customer_order),
	)[0]
	qty = flt(wo[0]) + max(po_qty, flt(sco[0]))
	if not qty:
		return None
	# when it was booked: Manufacture entries of those Work Orders, Subcontracting Receipts of those orders
	dates = frappe.db.sql(
		"""select min(d), max(d) from (
			select se.posting_date as d from `tabStock Entry` se join `tabWork Order` wo on wo.name = se.work_order
			where se.docstatus = 1 and se.purpose = 'Manufacture' and wo.customer_order = %(co)s and wo.production_item in %(items)s
			union all
			select scr.posting_date as d from `tabSubcontracting Receipt Item` sri
			join `tabSubcontracting Receipt` scr on scr.name = sri.parent
			join `tabSubcontracting Order` sco on sco.name = sri.subcontracting_order
			join `tabPurchase Order` po on po.name = sco.purchase_order
			where scr.docstatus = 1 and sri.item_code in %(items)s and po.customer_order = %(co)s
		) x""",
		{"co": customer_order, "items": items},
	)[0]
	return frappe._dict(
		qty=qty, produced=flt(wo[1]) + flt(sco[1]), uom=wo[2] or sco[2], first_on=dates[0], last_on=dates[1]
	)


def finished_goods_group():
    """The Item Group of the items customers buy, made on a site that does not have it yet."""
    if not frappe.db.exists("Item Group", "Finished Goods"):
        root = frappe.db.get_value("Item Group", {"is_group": 1, "parent_item_group": ["in", ["", None]]})
        frappe.get_doc({"doctype": "Item Group", "item_group_name": "Finished Goods", "parent_item_group": root}).insert()
    return "Finished Goods"


def finished_item(plm, sku):
    """The Finished Item the customer buys for a packed SKU (1 packed pc -> 1 finished pc).
    Made once and reused."""
    key = "FG-" + sku.item
    existing = frappe.db.get_value("Item", {"sku_key": key})
    if existing:
        ensure_finished_bom(plm, sku, existing)
        return existing

    code = sku.item.split("-", 1)[1] if "-" in sku.item else key
    if frappe.db.exists("Item", code):
        code = key
    name = "-".join(p for p in [plm.style_name or plm.style, sku.color, sku.team, sku.size] if p)

    item = frappe.get_doc(
        {
            "doctype": "Item",
            "item_code": code[:140],
            "item_name": name[:140],
            "item_group": finished_goods_group(),
            "stock_uom": sku.uom,
            "is_stock_item": 1,
            "include_item_in_manufacturing": 1,
            "sku_key": key,
            "production_operation": sku.operation,
            "style": plm.style,
            "garment_color": sku.color,
            "team": sku.team,
            "size": sku.size,
        }
    )
    item.insert()
    ensure_finished_bom(plm, sku, item.name)
    return item.name


def ensure_finished_bom(plm, sku, item):
    """New BOM version for the Finished Item when the packed SKU got a newer BOM."""
    default = frappe.db.get_value("Item", item, "default_bom")
    packed_bom = frappe.db.get_value("Item", sku.item, "default_bom")
    # made after the packed SKU has its BOM (Create > BOMs), so it points at it
    if not packed_bom:
        return
    if default:
        rows = frappe.get_all("BOM Item", filters={"parent": default}, fields=["item_code", "bom_no"])
        if all(r.item_code != sku.item or not packed_bom or r.bom_no == packed_bom for r in rows):
            return
    bom = frappe.get_doc(
        {
            "doctype": "BOM",
            "item": item,
            "company": default_company(),
            "quantity": 1,
            "is_active": 1,
            "is_default": 1,
            "rm_cost_as_per": "Valuation Rate",
            "plm": plm.name,
            "style": plm.style,
            "items": [{"item_code": sku.item, "qty": 1, "uom": sku.uom, "bom_no": packed_bom}],
        }
    )
    # made as submitted in one go: ERPNext's BOM checks run once
    bom.docstatus = 1
    bom.insert()
