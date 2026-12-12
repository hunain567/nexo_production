import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt, nowdate

from nexo_production.nexo_production.doctype.cutting_entry.cutting_entry import cutting_plan as plm_sizes
from nexo_production.nexo_production.doctype.plm.plm import color_of
from nexo_production.production import item_warehouse


class CuttingPlan(Document):
	"""The sizes of one style that are cut next, and the fabric they take. Saving it sends the store a
	Material Request for that fabric; cutting it makes a Cutting Entry. A style can have several plans."""

	def validate(self):
		plm = frappe.get_doc("PLM", self.plm)
		self.customer_order, self.style = plm.customer_order, plm.style
		self.validate_items(plm)
		self.set_fabrics(plm)
		self.set_status()
		if self.cutting_entry and self.changed_items():
			frappe.throw(_("{0} is made from this plan already. Change the pieces there.").format(self.cutting_entry))

	def validate_items(self, plm):
		known = {(q.color, q.team or "", q.size) for q in plm.quantities}
		seen = set()
		for row in self.items:
			key = (row.color, row.team or "", row.size)
			if cint(row.qty) <= 0:
				frappe.throw(_("{0} {1}: enter the Qty.").format(row.color, row.size))
			if key not in known:
				frappe.throw(_("{0} {1} is not in {2}.").format(row.color, row.size, self.plm))
			if key in seen:
				frappe.throw(_("{0} {1} is entered twice.").format(row.color, row.size))
			seen.add(key)
		if not self.items:
			frappe.throw(_("Enter the quantity of at least one size."))
		self.total_qty = sum(cint(row.qty) for row in self.items)

	def changed_items(self):
		before = self.get_doc_before_save()
		pieces = lambda doc: sorted((r.color, r.team or "", r.size, cint(r.qty)) for r in doc.items)
		return bool(before) and pieces(before) != pieces(self)

	def set_fabrics(self, plm):
		rate = fabric_per_piece(plm)
		need = {}
		for row in self.items:
			for f in rate:
				if (f["color"], f["team"]) == (row.color, row.team or "") and f["per_piece"]:
					found = need.setdefault((f["fabric"], f["fabric_color"]), {**f, "required_qty": 0})
					found["required_qty"] += f["per_piece"] * cint(row.qty)
		self.set("fabrics", [])
		for f in need.values():
			self.append(
				"fabrics",
				{
					"fabric": f["fabric"],
					"fabric_name": f["fabric_name"],
					"fabric_color": f["fabric_color"],
					"required_qty": flt(f["required_qty"], 3),
					"uom": f["uom"],
				},
			)

	def set_status(self):
		docstatus = frappe.db.get_value("Cutting Entry", self.cutting_entry, "docstatus") if self.cutting_entry else None
		self.status = {0: "In Cutting", 1: "Completed"}.get(docstatus, "Planned")

	def on_trash(self):
		self.withdraw_demand()

	# ---- demand to the store ----

	def withdraw_demand(self):
		"""Takes the Material Request back, as long as the store has not issued anything against it."""
		if not self.material_request:
			return
		mr = frappe.get_doc("Material Request", self.material_request)
		if mr.docstatus == 1:
			if flt(mr.per_ordered) or flt(mr.get("per_received")):
				frappe.throw(_("The store has already worked on {0}. Make a new Cutting Plan for the change.").format(mr.name))
			# the plan is what lets this be withdrawn, whoever planned the cutting
			mr.flags.ignore_permissions = True
			mr.cancel()
		self.material_request = None
		if not self.is_new():
			self.db_set("material_request", None)

	def send_demand(self):
		"""Sends the store a Material Request for the fabric. Returns a message when it could not."""
		if not self.fabrics:
			return _("No demand was sent: enter the Parts and consumption in the PLM first.")
		frappe.db.savepoint("cutting_demand")
		try:
			self.material_request = make_material_request(self)
		except frappe.ValidationError as e:
			frappe.db.rollback(save_point="cutting_demand")
			frappe.clear_messages()
			return _("No demand was sent: {0}").format(frappe.utils.strip_html(str(e)))
		self.db_set("material_request", self.material_request)
		notify_store(self)

	@frappe.whitelist()
	def request_material(self):
		self.check_permission("write")
		if self.material_request:
			frappe.throw(_("{0} is already sent to the store.").format(self.material_request))
		# the PLM may have got its parts and consumption since
		self.save()
		problem = self.send_demand()
		if problem:
			frappe.throw(problem)
		return self.material_request

	@frappe.whitelist()
	def create_cutting_entry(self):
		"""A draft Cutting Entry of the plan's pieces; Enter Bundles in it splits them into bundles."""
		self.check_permission("write")
		if self.cutting_entry:
			return self.cutting_entry
		entry = frappe.get_doc(
			{
				"doctype": "Cutting Entry",
				"customer_order": self.customer_order,
				"plm": self.plm,
				"style": self.style,
				"posting_date": nowdate(),
				"bundles": [{"color": r.color, "team": r.team, "size": r.size, "qty": r.qty} for r in self.items],
			}
		).insert()
		self.db_set({"cutting_entry": entry.name, "status": "In Cutting"})
		return entry.name


def fabric_per_piece(plm):
	"""Every marker's fabric for each garment color and team, with what one piece takes (yield included)."""
	colors = plm.marker_color_map()
	yields = {r.fabric: flt(r.yield_percent) or 100 for r in plm.fabric_calculation}
	out = []
	for color, team in dict.fromkeys((q.color, q.team or "") for q in plm.quantities):
		for m in plm.markers:
			out.append(
				{
					"color": color,
					"team": team,
					"fabric": m.fabric,
					"fabric_name": m.fabric_name or m.fabric,
					"fabric_color": color_of(colors, color, team, m.marker) or color,
					"per_piece": flt(m.consumption) * 100 / yields.get(m.fabric, 100),
					"uom": m.uom or frappe.get_cached_value("Item", m.fabric, "stock_uom"),
				}
			)
	return out


def make_material_request(plan):
	from nexo_production.production_demands import default_wip_warehouse

	company = frappe.defaults.get_user_default("Company") or frappe.db.get_single_value("Global Defaults", "default_company")
	from nexo_production.production import material_warehouse
	from nexo_production.routing import cutting_operation

	# the stores of the Cutting step on the Routing, where it has them
	step = cutting_operation(plan.plm) if plan.plm else None
	target = (step and step.wip_warehouse) or default_wip_warehouse(company)
	if not target:
		frappe.throw(_("Set the Work In Progress warehouse in Manufacturing Settings."))
	production_plan = frappe.db.get_value("Customer Order", plan.customer_order, "production_plan")
	po = frappe.db.get_value("Customer Order", plan.customer_order, "customer_po_number")
	items = []
	for f in plan.fabrics:
		items.append(
			{
				"item_code": f.fabric,
				"qty": f.required_qty,
				"uom": f.uom,
				"schedule_date": plan.posting_date,
				"from_warehouse": material_warehouse(f.fabric, step),
				"warehouse": target,
				"description": f"{f.fabric_name} - {f.fabric_color}\n{plan.name} / {plan.style} / PO {po}",
				# so Production Demands counts it as requested
				"production_plan": production_plan,
			}
		)
	mr = frappe.get_doc(
		{
			"doctype": "Material Request",
			"material_request_type": "Material Transfer",
			"title": f"{plan.name} - {plan.style}",
			"company": company,
			"transaction_date": nowdate(),
			"schedule_date": max(str(plan.posting_date), nowdate()),
			"items": [{**item, "schedule_date": max(str(plan.posting_date), nowdate())} for item in items],
		}
	)
	# who may plan the cutting may ask the store for its fabric
	mr.flags.ignore_permissions = True
	mr.insert()
	mr.submit()
	return mr.name


def notify_store(plan):
	"""A notification (the bell) for the users of the store."""
	from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification

	users = frappe.get_all(
		"Has Role",
		filters={"role": ["in", ("Stock User", "Stock Manager")], "parenttype": "User", "parent": ["not in", ("Administrator", "Guest")]},
		pluck="parent",
		distinct=True,
	)
	users = frappe.get_all("User", filters={"name": ["in", users or [""]], "enabled": 1}, pluck="name")
	if users:
		enqueue_create_notification(
			users,
			{
				"type": "Alert",
				"document_type": "Material Request",
				"document_name": plan.material_request,
				"subject": _("Fabric needed for cutting: {0} ({1} pcs)").format(plan.style, plan.total_qty),
				"from_user": frappe.session.user,
			},
		)


# ---- what the window and the form read ----


@frappe.whitelist()
def get_styles(customer_order):
	"""The order's styles for the window, each with its PLM when it has one."""
	order = frappe.get_doc("Customer Order", customer_order)
	order.check_permission("read")
	info = {
		s.name: s
		for s in frappe.get_all("Style", filters={"name": ["in", [r.style for r in order.styles] or [""]]}, fields=["name", "style_name", "image"])
	}
	left = {r.plm: sum(row["left"] for row in size_rows(r.plm)[0]) for r in order.styles if r.plm}
	return {
		"po": order.customer_po_number,
		"customer": order.customer,
		"styles": [
			{"style": r.style, "plm": r.plm, "qty": r.total_qty, "left": left.get(r.plm, 0), "style_name": (info.get(r.style) or {}).get("style_name"), "image": (info.get(r.style) or {}).get("image")}
			for r in order.styles
		],
	}


def size_rows(plm, cutting_plan=None):
	"""Colors and sizes of the PLM with what is left to plan, and the other plans not completed yet."""
	planned = {}
	open_plans = frappe.get_all(
		"Cutting Plan",
		filters={"plm": plm, "status": ["!=", "Completed"], "name": ["!=", cutting_plan or ""]},
		pluck="name",
		order_by="creation asc",
	)
	for r in frappe.get_all("Cutting Plan Item", filters={"parent": ["in", open_plans or [""]]}, fields=["color", "team", "size", "qty"]):
		key = (r.color, r.team or "", r.size)
		planned[key] = planned.get(key, 0) + cint(r.qty)
	rows = []
	for r in plm_sizes(plm):
		cut, in_plans = cint(r.cut_before), planned.get((r.color, r.team or "", r.size), 0)
		rows.append(
			{"color": r.color, "team": r.team or "", "size": r.size, "order": cint(r.planned_qty), "cut": cut, "planned": in_plans,
			"left": max(cint(r.planned_qty) - cut - in_plans, 0)}
		)
	return rows, open_plans


@frappe.whitelist()
def get_plan_data(plm, cutting_plan=None):
	"""Colors and sizes of the PLM with what is left to plan, and the fabric one piece takes."""
	doc = frappe.get_doc("PLM", plm)
	doc.check_permission("read")
	rows, plans = size_rows(plm, cutting_plan)
	fabrics = fabric_per_piece(doc)
	stock = {}
	for item in {f["fabric"] for f in fabrics}:
		stock[item] = stock_of(item)
	return {"rows": rows, "plans": plans, "fabrics": fabrics, "stock": stock}


@frappe.whitelist()
def get_stock(cutting_plan):
	"""For the form: stock of the plan's fabrics in their store, and how far the store is with the demand."""
	plan = frappe.get_doc("Cutting Plan", cutting_plan)
	plan.check_permission("read")
	style = frappe.db.get_value("Style", plan.style, ["style_name", "image"], as_dict=True) or {}
	return {
		"stock": {item: stock_of(item) for item in {f.fabric for f in plan.fabrics}},
		"demand_status": frappe.db.get_value("Material Request", plan.material_request, "status") if plan.material_request else None,
		"image": style.get("image"),
		"style_name": style.get("style_name"),
	}


def stock_of(item):
	"""In the store it is issued from; None when no store is set up."""
	try:
		warehouse = item_warehouse(item)
	except frappe.ValidationError:
		frappe.clear_messages()
		return None
	return flt(frappe.db.get_value("Bin", {"item_code": item, "warehouse": warehouse}, "actual_qty"))


@frappe.whitelist()
def save_plan(plm, items, cutting_plan=None):
	"""Saves the window's quantities as a Cutting Plan and sends the store its demand."""
	if cutting_plan:
		doc = frappe.get_doc("Cutting Plan", cutting_plan)
		doc.check_permission("write")
	else:
		doc = frappe.new_doc("Cutting Plan")
		doc.plm = plm
		doc.customer_order = frappe.db.get_value("PLM", plm, "customer_order")
	doc.set("items", [])
	for row in frappe.parse_json(items):
		if cint(row.get("qty")) > 0:
			doc.append("items", {"color": row["color"], "team": row.get("team") or None, "size": row["size"], "qty": cint(row["qty"])})
	if cutting_plan:
		if doc.cutting_entry:
			frappe.throw(_("{0} is made from this plan already. Change the pieces there.").format(doc.cutting_entry))
		doc.withdraw_demand()
		doc.save()
	else:
		doc.insert()
	problem = doc.send_demand()
	return {"name": doc.name, "style": doc.style, "material_request": doc.material_request, "problem": problem}


@frappe.whitelist()
def save_plans(plans, cutting_plan=None):
	"""A Cutting Plan for each style picked in the window; all of them are saved, or none."""
	plans = frappe.parse_json(plans)
	if cutting_plan and len(plans) != 1:
		frappe.throw(_("Only one style can be edited at a time."))
	return [save_plan(p["plm"], p["items"], cutting_plan) for p in plans]


def update_from_entry(entry, unlink=False):
	"""Called by the Cutting Entry: submitting it completes its plan; cancelling or deleting it frees the plan."""
	for name in frappe.get_all("Cutting Plan", filters={"cutting_entry": entry.name}, pluck="name"):
		plan = frappe.get_doc("Cutting Plan", name)
		if unlink:
			plan.cutting_entry = None
		plan.set_status()
		plan.db_set({"cutting_entry": plan.cutting_entry, "status": plan.status})
