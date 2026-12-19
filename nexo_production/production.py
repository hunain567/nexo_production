"""Stores of the production flow: each operation puts its output in its own warehouse,
raw materials (fabric, accessories, packing) come from the default store."""

import time
from contextlib import contextmanager

import frappe
from frappe import _
from frappe.utils import cint, flt


def default_company():
	return frappe.defaults.get_user_default("Company") or frappe.db.get_single_value(
		"Global Defaults", "default_company"
	)


def operation_warehouse(operation, company=None):
	"""The operation's store (Operation > Production Warehouse), made the first time it is needed."""
	warehouse = frappe.db.get_value("Operation", operation, "production_warehouse")
	if warehouse:
		return warehouse

	company = company or default_company()
	abbr = frappe.get_cached_value("Company", company, "abbr")
	warehouse = f"{operation} - {abbr}"
	if not frappe.db.exists("Warehouse", warehouse):
		root = frappe.db.get_value(
			"Warehouse", {"company": company, "is_group": 1, "parent_warehouse": ["in", ["", None]]}
		)
		frappe.get_doc(
			{"doctype": "Warehouse", "warehouse_name": operation, "company": company, "parent_warehouse": root}
		).insert()
	frappe.db.set_value("Operation", operation, "production_warehouse", warehouse)
	return warehouse


def raw_material_warehouse():
	warehouse = frappe.db.get_single_value("Stock Settings", "default_warehouse")
	if not warehouse:
		frappe.throw(_("Set Default Warehouse in Stock Settings; raw materials are issued from it."))
	return warehouse


def item_warehouse(item_code):
	"""Where an item waits for the next step: for a SKU the Finished Goods store of its step on the Routing
	(else its operation's store), for anything else the raw material store."""
	operation = frappe.db.get_value("Item", item_code, "production_operation")
	if operation:
		from nexo_production.routing import sku_of

		store = frappe.db.get_value("PLM SKU", {"item": sku_of(item_code)}, "warehouse", order_by="modified desc")
		return store or operation_warehouse(operation)
	return item_default_warehouse(item_code) or raw_material_warehouse()


def material_warehouse(item_code, step=None):
	"""Where a step takes an item from: a SKU from the store of the step before, raw material from the
	Source store of the step on the Routing, else the raw material store."""
	if not frappe.db.get_value("Item", item_code, "production_operation") and step and step.get("source_warehouse"):
		return step.source_warehouse
	return item_warehouse(item_code)


def unlink_from_customer_order(doc, method=None):
	"""A cancelled or deleted Sales Order / Production Plan frees the Customer Order to make a new one."""
	if not doc.get("customer_order"):
		return
	field = "sales_order" if doc.doctype == "Sales Order" else "production_plan"
	frappe.db.set_value("Customer Order", {"name": doc.customer_order, field: doc.name}, field, None)
	frappe.db.set_value("PLM", {"customer_order": doc.customer_order, field: doc.name}, field, None)
	if doc.doctype == "Production Plan":
		frappe.db.set_value("Customer Order", doc.customer_order, "work_orders", 0)


SETUP_ERROR = "Production setup stopped"


def setup_job_id(customer_order):
	return f"nexo_setup_production::{customer_order}"


def queue_production_setup(doc, method=None):
	"""Sales Order submitted: its Production Plan and Work Orders are made in the background, so nobody has to
	make and submit them one by one."""
	if not doc.get("customer_order"):
		return
	# an amended Sales Order takes the place of the cancelled one
	frappe.db.set_value("Customer Order", doc.customer_order, "sales_order", doc.name, update_modified=False)
	frappe.enqueue("nexo_production.production.setup_production", queue="long", timeout=1800,
		job_id=setup_job_id(doc.customer_order), deduplicate=True, enqueue_after_commit=True,
		customer_order=doc.customer_order)


def setup_production(customer_order):
	"""Production Plan (made and submitted) and its Work Orders for a Customer Order whose Sales Order is
	submitted. Safe to run again: a step already done is skipped. When a step fails, the reason goes on the
	Customer Order as a comment for the manager, and Retry runs it again."""
	user = frappe.session.user
	frappe.set_user("Administrator")
	frappe.flags.mute_messages = True
	try:
		co = frappe.get_doc("Customer Order", customer_order)
		if not co.production_plan:
			co.create_production_plan()
			co.reload()
		pp = frappe.get_doc("Production Plan", co.production_plan)
		if pp.docstatus == 0:
			pp.submit()
		if not co.work_orders:
			co.create_work_orders()
		frappe.db.commit()
	except Exception as e:
		frappe.db.rollback()
		reason = frappe.utils.strip_html(str(e)) or e.__class__.__name__
		if not isinstance(e, frappe.ValidationError):
			frappe.log_error(title=f"Production setup for {customer_order}")
		frappe.get_doc("Customer Order", customer_order).add_comment("Comment", f"{SETUP_ERROR}: {reason}")
		frappe.db.commit()
	finally:
		frappe.flags.mute_messages = False
		frappe.set_user(user)


@frappe.whitelist()
def production_setup_state(customer_order):
	"""For the Customer Order form: waiting (Sales Order not submitted), running, failed with its reason, or done."""
	frappe.has_permission("Customer Order", "read", customer_order, throw=True)
	co = frappe.db.get_value("Customer Order", customer_order, ["sales_order", "production_plan", "work_orders"], as_dict=True)
	if co.sales_order and not frappe.db.exists("Sales Order", co.sales_order):
		# deleted before deleting cleared the link: free the order to make a new one
		frappe.db.set_value("Customer Order", customer_order, {"sales_order": None, "production_plan": None, "work_orders": 0},
			update_modified=False)
		frappe.db.set_value("PLM", {"customer_order": customer_order, "sales_order": co.sales_order}, "sales_order", None)
		return {"state": "none", "reload": True}
	if co.production_plan and not frappe.db.exists("Production Plan", co.production_plan):
		frappe.db.set_value("Customer Order", customer_order, {"production_plan": None, "work_orders": 0}, update_modified=False)
		co.production_plan, co.work_orders = None, 0
	if not co.sales_order:
		return {"state": "none"}
	if frappe.db.get_value("Sales Order", co.sales_order, "docstatus") != 1:
		return {"state": "waiting", "sales_order": co.sales_order}
	if co.work_orders:
		return {"state": "done", "work_orders": co.work_orders}
	from frappe.utils.background_jobs import is_job_enqueued

	if is_job_enqueued(setup_job_id(customer_order)):
		return {"state": "running"}
	last = frappe.get_all("Comment", filters={"reference_doctype": "Customer Order", "reference_name": customer_order,
		"comment_type": "Comment", "content": ["like", f"{SETUP_ERROR}%"]}, fields=["content", "creation"],
		order_by="creation desc", limit=1)
	return {"state": "failed", "reason": frappe.utils.strip_html(last[0].content).split(": ", 1)[-1] if last else None}


@frappe.whitelist()
def retry_production_setup(customer_order):
	frappe.has_permission("Customer Order", "write", customer_order, throw=True)
	frappe.enqueue("nexo_production.production.setup_production", queue="long", timeout=1800,
		job_id=setup_job_id(customer_order), deduplicate=True, customer_order=customer_order)


def set_work_order_stores(production_plan, submit=True):
	"""Draft Work Orders of a Production Plan: take input from the previous operation's store,
	put output in the own operation's store, no separate material transfer, then submit them
	so nobody has to submit them one by one. Safe to run again."""
	customer_order = frappe.db.get_value("Production Plan", production_plan, "customer_order")
	raw_store = frappe.db.get_single_value("Stock Settings", "default_warehouse")
	names = frappe.get_all("Work Order", filters={"production_plan": production_plan, "docstatus": 0}, pluck="name")
	for name in names:
		wo = frappe.get_doc("Work Order", name)
		wo.customer_order = customer_order
		wo.production_operation = frappe.db.get_value("Item", wo.production_item, "production_operation")
		wo.skip_transfer = 1
		# the stores of this step on the Routing, where it has them
		from nexo_production.routing import plm_operation

		step = plm_operation(wo.production_item) or frappe._dict()
		source = step.source_warehouse or raw_store
		wo.source_warehouse = source if source and frappe.db.exists("Warehouse", source) else None
		if step.wip_warehouse:
			wo.wip_warehouse = step.wip_warehouse
		wo.fg_warehouse = item_warehouse(wo.production_item)
		for row in wo.required_items:
			row.source_warehouse = material_warehouse(row.item_code, step)
			# Items counted in whole units (Nos) cannot need a fraction, e.g. 0.9999 from rounding.
			if frappe.get_cached_value("UOM", row.stock_uom, "must_be_whole_number"):
				row.required_qty = __import__("math").ceil(round(frappe.utils.flt(row.required_qty), 6))
		wo.save()
		if submit:
			wo.submit()
	frappe.db.commit()
	print(f"{len(names)} Work Orders set" + (" and submitted" if submit else ""))
	return len(names)


def service_item(operation, uom):
	"""Non-stock item the supplier bills for an outsourced operation, e.g. "Printing Service"."""
	name = f"{operation} Service"
	if not frappe.db.exists("Item", name):
		group = "Services" if frappe.db.exists("Item Group", "Services") else "All Item Groups"
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": name,
				"item_name": name,
				"item_group": group,
				"stock_uom": uom,
				"is_stock_item": 0,
				"is_purchase_item": 1,
			}
		).insert()
	return name


def ensure_subcontracting_bom(item_code, bom, operation):
	"""ERPNext needs a Subcontracting BOM to buy an outsourced step: SKU <- its BOM + the operation's service."""
	uom = frappe.db.get_value("Item", item_code, "stock_uom")
	existing = frappe.db.get_value("Subcontracting BOM", {"finished_good": item_code, "is_active": 1})
	if existing:
		frappe.db.set_value("Subcontracting BOM", existing, "finished_good_bom", bom)
		return existing
	service = service_item(operation, uom)
	doc = frappe.get_doc(
		{
			"doctype": "Subcontracting BOM",
			"is_active": 1,
			"finished_good": item_code,
			"finished_good_qty": 1,
			"finished_good_bom": bom,
			"service_item": service,
			"service_item_qty": 1,
			"service_item_uom": frappe.db.get_value("Item", service, "stock_uom"),
		}
	)
	doc.insert()
	return doc.name


def prepare_outsourced_skus():
	"""For PLMs made before subcontracting: mark outsourced SKUs and give them a Subcontracting BOM."""
	rows = frappe.db.sql(
		"""select s.item, s.bom, s.operation
		from `tabPLM SKU` s join `tabPLM Operation` o on o.parent = s.parent and o.operation = s.operation
		where o.operation_type = 'Outsourced' and ifnull(s.bom, '') != ''""",
		as_dict=True,
	)
	for row in rows:
		frappe.db.set_value("Item", row.item, "is_sub_contracted_item", 1)
		ensure_subcontracting_bom(row.item, row.bom, row.operation)
	frappe.db.commit()
	print(f"{len(rows)} outsourced SKUs ready for subcontracting")


def submit_draft_work_orders():
	"""One-off: set stores on and submit every draft Work Order of the Customer Orders' Production Plans."""
	for pp in frappe.get_all(
		"Production Plan", filters={"customer_order": ["is", "set"], "docstatus": 1}, pluck="name"
	):
		print(pp, end=": ")
		set_work_order_stores(pp)


def work_orders_for(item_code, customer_order):
	"""A SKU can have several Work Orders (one per parent step when the Production Plan did not
	combine sub-assemblies), oldest first."""
	return frappe.get_all(
		"Work Order",
		filters={"production_item": item_code, "customer_order": customer_order, "docstatus": ["<", 2]},
		fields=["name", "qty", "produced_qty"],
		order_by="creation asc",
	)


def allocate(item_code, customer_order, qty):
	"""Split qty of a SKU over its Work Orders, filling each one's pending qty in turn;
	anything beyond goes on the last one. Returns [(work_order, qty)], empty if it has none."""
	wos = work_orders_for(item_code, customer_order)
	if not wos:
		return []
	out, left = [], flt(qty)
	for wo in wos:
		take = min(max(flt(wo.qty) - flt(wo.produced_qty), 0), left)
		if take > 0:
			out.append([wo.name, round(take, 6)])
			left = round(left - take, 6)
	if left > 0.0001:
		if out and out[-1][0] == wos[-1].name:
			out[-1][1] = round(out[-1][1] + left, 6)
		else:
			out.append([wos[-1].name, round(left, 6)])
	return [tuple(x) for x in out]


def short_inputs(bookings):
	"""bookings: [(work_order, qty)]. Each operation consumes the previous operation's output: a line per
	input (or raw material) that is not in its store in the quantity needed."""
	need = {}
	for work_order, qty in bookings:
		wo_qty = flt(frappe.db.get_value("Work Order", work_order, "qty")) or 1
		for item in frappe.get_all(
			"Work Order Item",
			filters={"parent": work_order},
			fields=["item_code", "source_warehouse", "required_qty"],
		):
			key = (item.item_code, item.source_warehouse)
			need[key] = need.get(key, 0) + flt(item.required_qty) * flt(qty) / wo_qty

	short = []
	for (item_code, warehouse), qty in need.items():
		in_stock = flt(frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "actual_qty"))
		if in_stock + 0.001 >= qty:
			continue
		operation = frappe.db.get_value("Item", item_code, "production_operation")
		if operation:
			how = _("book {0} first").format(operation)
		else:
			how = _("receive it with a Purchase Receipt or Material Receipt (with rate)")
		short.append(
			_("{0}: needs {1}, {2} has {3}. Please {4}.").format(
				item_code, round(qty, 3), warehouse, round(in_stock, 3), how
			)
		)
	return short


def check_work_order_inputs(bookings):
	"""Stop with a clear message when an input is not in its store yet."""
	short = short_inputs(bookings)
	if short:
		frappe.throw("<br>".join(short), title=_("Input not in store yet"))


def fit_work_order(work_order, qty):
	"""A booking may go past a Work Order's qty (pieces turned into meters round up, or more pieces made than
	planned). The pieces were made, so the Work Order grows to take them instead of stopping the user."""
	wo = frappe.db.get_value("Work Order", work_order, ["qty", "produced_qty"], as_dict=True)
	allowance = flt(frappe.db.get_single_value("Manufacturing Settings", "overproduction_percentage_for_work_order"))
	total = flt(wo.produced_qty) + flt(qty)
	if total > flt(wo.qty) * (1 + allowance / 100) + 1e-9:
		frappe.db.set_value("Work Order", work_order, "qty", round(total, 6), update_modified=False)


def book_work_order(work_order, qty, posting_date=None, **links):
	"""Manufacture Stock Entry for qty of a Work Order (submitting the Work Order first if it is a draft).
	links: custom Stock Entry fields to set, e.g. cutting_entry or bundle."""
	from erpnext.manufacturing.doctype.work_order.work_order import make_stock_entry

	if frappe.db.get_value("Work Order", work_order, "docstatus") == 0:
		frappe.get_doc("Work Order", work_order).submit()
	fit_work_order(work_order, qty)
	se = frappe.get_doc(make_stock_entry(work_order, "Manufacture", qty))
	if posting_date:
		se.set_posting_time = 1
		se.posting_date = posting_date
	se.update(links)
	se.customer_order = frappe.db.get_value("Work Order", work_order, "customer_order")
	# submitted as it is made: insert and then submit would validate it all twice
	se.submit()
	if frappe.flags.after_production_booking:
		frappe.flags.after_production_booking()
	return se.name


class WaitingForStock(Exception):
	"""The entry cannot be made yet; the message says what it is waiting for."""


def make_entries(item_code, customer_order, qty, posting_date=None, links=None):
	"""Manufacture Stock Entries for qty of a SKU over its Work Orders, or WaitingForStock."""
	allocations = allocate(item_code, customer_order, qty)
	if not allocations:
		raise WaitingForStock(_("No Work Order for {0} yet. Make Work Orders from the Customer Order.").format(item_code))
	short = short_inputs(allocations)
	if short:
		raise WaitingForStock("\n".join(frappe.utils.strip_html(s) for s in short))
	return [book_work_order(wo, q, posting_date, **(links or {})) for wo, q in allocations]


def try_entries(item_code, customer_order, qty, posting_date=None, links=None):
	"""(stock entry names, None) or ([], reason). Anything that fails is rolled back, so the booking that
	called it still goes through."""
	frappe.db.savepoint("nexo_stock_entry")
	try:
		return make_entries(item_code, customer_order, qty, posting_date, links), None
	except Exception as e:
		frappe.db.rollback(save_point="nexo_stock_entry")
		frappe.clear_messages()
		if isinstance(e, WaitingForStock):
			return [], str(e)
		if not isinstance(e, frappe.ValidationError):
			frappe.log_error(title=f"Production stock entry for {item_code}")
		return [], frappe.utils.strip_html(str(e)) or e.__class__.__name__


def post_booking(item_code, customer_order, qty, posting_date=None, reference=None, operation=None, **links):
	"""Book qty of a SKU. The user never gets stopped by stock or Work Orders: when the Stock Entry cannot be
	made now it is kept as a Pending Stock Entry and made as soon as it can. Returns the entries made now."""
	if flt(qty) <= 0:
		return []
	names, reason = try_entries(item_code, customer_order, qty, posting_date, links)
	if names:
		return names
	frappe.get_doc(
		{
			"doctype": "Pending Stock Entry",
			"status": "Pending",
			"customer_order": customer_order,
			"operation": operation or frappe.db.get_value("Item", item_code, "production_operation"),
			"item_code": item_code,
			"qty": flt(qty),
			"posting_date": posting_date or frappe.utils.nowdate(),
			"reference_doctype": reference[0] if reference else None,
			"reference_name": reference[1] if reference else None,
			"links": frappe.as_json(links or {}),
			"reason": reason,
			"last_try": frappe.utils.now_datetime(),
		}
	).insert(ignore_permissions=True)
	frappe.flags.nexo_held = cint(frappe.flags.nexo_held) + 1
	return []


def post_pending(names=None):
	"""Make the Stock Entries of Pending Stock Entries that can be made now, oldest first. One step's entry
	puts the pieces in the next step's store, so it goes round again while that frees more."""
	filters = {"status": "Pending"}
	if names:
		filters["name"] = ["in", names]
	posted = 0
	while True:
		progress = False
		for name in frappe.get_all("Pending Stock Entry", filters=filters, pluck="name", order_by="creation asc"):
			doc = frappe.get_doc("Pending Stock Entry", name)
			links = frappe.parse_json(doc.links or "{}")
			links["remarks"] = _("Booked on {0} by {1}").format(frappe.format(doc.posting_date, "Date"), doc.owner)
			entries, reason = try_entries(doc.item_code, doc.customer_order, doc.qty, None, links)
			if entries:
				doc.db_set({"status": "Posted", "stock_entries": "\n".join(entries), "posted_on": frappe.utils.now_datetime(),
					"reason": None, "last_try": frappe.utils.now_datetime()})
				posted += 1
				progress = True
			else:
				doc.db_set({"reason": reason, "last_try": frappe.utils.now_datetime()}, update_modified=False)
			frappe.db.commit()
		if not progress:
			break
	return posted


@frappe.whitelist()
def post_pending_now():
	frappe.only_for(("Manufacturing Manager", "System Manager"))
	posted = post_pending()
	return {"posted": posted, "waiting": frappe.db.count("Pending Stock Entry", {"status": "Pending"})}


def run_pending():
	"""Background job and scheduler: as Administrator, since a store user's receipt can free them."""
	if not frappe.db.exists("Pending Stock Entry", {"status": "Pending"}):
		return
	user = frappe.session.user
	frappe.set_user("Administrator")
	try:
		post_pending()
	finally:
		frappe.set_user(user)


def queue_pending(doc=None, method=None):
	"""After stock comes in (a receipt, another step's production, a new Work Order), try the pending entries."""
	if frappe.flags.in_patch or frappe.flags.in_install or frappe.flags.in_migrate:
		return
	if not frappe.db.exists("Pending Stock Entry", {"status": "Pending"}):
		return
	frappe.enqueue("nexo_production.production.run_pending", queue="short", job_id="nexo_post_pending",
		deduplicate=True, enqueue_after_commit=True)


def cancel_pending(reference_doctype, reference_name, operation=None):
	"""A booking is cancelled: its entries made later are cancelled and those still waiting are dropped."""
	filters = {"reference_doctype": reference_doctype, "reference_name": reference_name, "status": ["!=", "Cancelled"]}
	if operation:
		filters["operation"] = operation
	for doc in frappe.get_all("Pending Stock Entry", filters=filters, fields=["name", "status", "stock_entries"], order_by="creation desc"):
		if doc.status == "Posted":
			cancel_stock_entries([s for s in (doc.stock_entries or "").split("\n") if s])
		frappe.db.set_value("Pending Stock Entry", doc.name, "status", "Cancelled")


def held_qty(customer_orders):
	"""{(customer order, item): qty} booked but still waiting for its Stock Entry. Counted as done, as the
	department has done the work."""
	if not customer_orders:
		return {}
	out = {}
	for r in frappe.get_all("Pending Stock Entry", filters={"status": "Pending", "customer_order": ["in", list(customer_orders)]},
		fields=["customer_order", "item_code", "qty"]):
		out[(r.customer_order, r.item_code)] = out.get((r.customer_order, r.item_code), 0) + flt(r.qty)
	return out


def cancel_stock_entries(names):
	for name in reversed(names):
		if name and frappe.db.get_value("Stock Entry", name, "docstatus") == 1:
			frappe.get_doc("Stock Entry", name).cancel()


# Code 128 (set B) bar/space widths, values 0-106 (106 = stop).
CODE128 = (
	"212222 222122 222221 121223 121322 131222 122213 122312 132212 221213 221312 231212 112232 122132 "
	"122231 113222 123122 123221 223211 221132 221231 213212 223112 312131 311222 321122 321221 312212 "
	"322112 322211 212123 212321 232121 111323 131123 131321 112313 132113 132311 211313 231113 231311 "
	"112133 112331 132131 113123 113321 133121 313121 211331 231131 213113 213311 213131 311123 311321 "
	"331121 312113 312311 332111 314111 221411 431111 111224 111422 121124 121421 141122 141221 112214 "
	"112412 122114 122411 142112 142211 241211 221114 413111 241112 134111 111242 121142 121241 114212 "
	"124112 124211 411212 421112 421211 212141 214121 412121 111143 111341 131141 114113 114311 411113 "
	"411311 113141 114131 311141 411131 211412 211214 211232 2331112"
).split()


def code128_svg(text, height=50, module=2):
	"""Barcode for a bundle ticket (any 1D/2D scanner reads Code 128). Used in print formats."""
	text = str(text)
	values = [104] + [ord(c) - 32 for c in text]
	values.append(sum(v * max(i, 1) for i, v in enumerate(values)) % 103)
	values.append(106)
	x = 10 * module
	bars = []
	for v in values:
		for i, w in enumerate(CODE128[v]):
			w = int(w) * module
			if i % 2 == 0:
				bars.append(f'<rect x="{x}" y="0" width="{w}" height="{height}"/>')
			x += w
	width = x + 10 * module
	return (
		f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
		f'viewBox="0 0 {width} {height}" preserveAspectRatio="none"><rect width="{width}" height="{height}" fill="#fff"/>'
		f'<g fill="#000">{"".join(bars)}</g></svg>'
	)


def plm_route(plm):
	"""The PLM's operations in order with what each outputs: fabric / part / garment."""
	return [
		frappe._dict(operation=op.operation, operation_type=op.operation_type, stage=stage)
		for op, stage in zip(plm.operations, plm.sku_stages())
	]


def cutting_operation(plm):
	op = next((r for r in plm_route(plm) if r.stage == "part"), None)
	if not op:
		frappe.throw(_("{0} has no Cutting operation in its Operations tab.").format(plm.name))
	return op


def operation_skus(plm, operation, color, team, size):
	"""The SKUs one bundle (color, team, size) makes at an operation: one per part, or the garment."""
	return [
		s.item
		for s in plm.skus
		if s.operation == operation and s.color == color and (s.team or "") == (team or "") and s.size == size
	]


def rebuild_work_orders(customer_order):
	"""One-off (Hunain approved 2026-10-15) for orders whose Production Plan made several Work Orders
	per SKU: cancel those Work Orders, their draft subcontracting POs and the Production Plan, then make
	the Production Plan again with sub-assemblies combined: one Work Order per SKU at the full qty.
	Stops if anything is already booked on them (cancel the Master Production Tools first)."""
	co = frappe.get_doc("Customer Order", customer_order)
	pp_name = co.production_plan
	if not pp_name:
		print("No Production Plan on", customer_order)
		return
	wos = frappe.get_all("Work Order", filters={"production_plan": pp_name, "docstatus": ["<", 2]}, pluck="name")
	booked = frappe.get_all(
		"Stock Entry",
		filters={"work_order": ["in", wos or [""]], "docstatus": 1},
		fields=["name", "master_production_tool", "cutting_entry", "bundle"],
	)
	if booked:
		print("STOP: production is booked on these Work Orders. Cancel these first, then run again:")
		for name in sorted({b.master_production_tool or b.cutting_entry or b.bundle or b.name for b in booked}):
			print("  ", name)
		return
	pos = sorted(
		set(frappe.get_all("Purchase Order Item", filters={"production_plan": pp_name, "docstatus": ["<", 2]}, pluck="parent"))
	)

	try:
		for name in wos:
			wo = frappe.get_doc("Work Order", name)
			if wo.docstatus == 1:
				wo.cancel()
			else:
				frappe.delete_doc("Work Order", name)
		for name in pos:
			po = frappe.get_doc("Purchase Order", name)
			if po.docstatus == 1:
				po.cancel()
			else:
				frappe.delete_doc("Purchase Order", name)
		frappe.get_doc("Production Plan", pp_name).cancel()
		print(f"Cancelled {len(wos)} Work Orders, {len(pos)} subcontracting POs and {pp_name}")

		co = frappe.get_doc("Customer Order", customer_order)
		co.create_production_plan()
		co.reload()
		pp = frappe.get_doc("Production Plan", co.production_plan)
		pp.submit()
		co.reload()
		count = co.create_work_orders()
		frappe.db.commit()
	except Exception:
		frappe.db.rollback()
		print("FAILED, nothing was changed:")
		raise
	print(f"New Production Plan {pp.name} with {count} Work Orders (one per SKU)")
	for wo in frappe.get_all(
		"Work Order",
		filters={"production_plan": pp.name, "docstatus": 1, "production_operation": ["in", ["Designing", "Printing", "Heat Transfer"]]},
		fields=["name", "production_item", "qty"],
		order_by="production_item",
	):
		print(f"   {wo.production_item:<40} {wo.qty:>10.2f}  {wo.name}")


def item_default_warehouse(item_code, company=None):
	"""The item's own default store (Item > Item Defaults), else its Item Group's, if that store exists."""
	company = company or default_company()
	warehouse = frappe.db.get_value(
		"Item Default", {"parent": item_code, "parenttype": "Item", "company": company}, "default_warehouse"
	)
	if not warehouse:
		group = frappe.db.get_value("Item", item_code, "item_group")
		warehouse = frappe.db.get_value(
			"Item Default", {"parent": group, "parenttype": "Item Group", "company": company}, "default_warehouse"
		)
	return warehouse if warehouse and frappe.db.exists("Warehouse", warehouse) else None


def allow_zero_rate_in_production(doc, method=None):
	"""Production entries whose material came in without a rate: book them at zero cost instead of stopping.
	Rows that get a real rate are left as they are."""
	if not doc.get("work_order"):
		return
	for row in doc.items:
		if not frappe.utils.flt(row.basic_rate) and not row.allow_zero_valuation_rate:
			row.allow_zero_valuation_rate = 1


BACKGROUND_SUBMIT = ("Cutting Entry", "Master Production Tool", "Production Booking")
SUBMIT_STOPPED_AFTER = 300  # seconds without a new Stock Entry


def submit_job_id(doctype, name):
	return f"production_submit||{doctype}||{name}"


def submit_state_key(doctype, name):
	return f"production_submit:{doctype}:{name}"


def set_submit_state(doctype, name, **state):
	state["at"] = time.time()
	frappe.cache().set_value(submit_state_key(doctype, name), state, expires_in_sec=3600)


def is_submitting(doctype, name, state):
	"""Waiting or running. A worker that was killed leaves its job behind as running: when nothing has been
	booked for a while it is taken as stopped (it saved nothing, and may be submitted again)."""
	from frappe.utils.background_jobs import is_job_enqueued

	if state.get("state") not in ("queued", "running") or not is_job_enqueued(submit_job_id(doctype, name)):
		return False
	return state["state"] == "queued" or time.time() - flt(state.get("at")) < SUBMIT_STOPPED_AFTER


@frappe.whitelist()
def submit_in_background(doctype, name):
	"""Submit a production booking in the background: it makes many Stock Entries and would time out.
	What can stop it (no Work Order, no stock) is checked here first, so the user sees it at once."""
	if doctype not in BACKGROUND_SUBMIT:
		frappe.throw(_("Background submit is not allowed for {0}.").format(doctype))
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("submit")
	if doc.docstatus != 0:
		frappe.throw(_("{0} is already submitted.").format(name))
	if is_submitting(doctype, name, frappe.cache().get_value(submit_state_key(doctype, name)) or {}):
		frappe.throw(_("{0} is already being submitted. Please wait.").format(name))
	doc.run_method("before_submit")
	set_submit_state(doctype, name, state="queued")
	frappe.enqueue(
		"nexo_production.production.run_background_submit",
		queue="long",
		timeout=3600,
		job_id=submit_job_id(doctype, name),
		enqueue_after_commit=True,
		doctype=doctype,
		name=name,
	)
	return _("Submitting in the background. You can keep working; this page refreshes when it is done.")


@frappe.whitelist()
def get_submit_state(doctype, name):
	"""How far a background submit is, for the form to show: queued / running / failed / done / lost / None."""
	from frappe.utils.background_jobs import get_workers

	if doctype not in BACKGROUND_SUBMIT:
		frappe.throw(_("Background submit is not allowed for {0}.").format(doctype))
	frappe.has_permission(doctype, "read", name, throw=True)
	if frappe.db.get_value(doctype, name, "docstatus") != 0:
		return {"state": "done"}
	state = frappe.cache().get_value(submit_state_key(doctype, name)) or {}
	if state.get("state") == "failed" and state.get("modified") != str(frappe.db.get_value(doctype, name, "modified")):
		# changed since: the old reason may not hold any more
		return {}
	if state.get("state") in ("queued", "running"):
		if not is_submitting(doctype, name, state):
			# the worker was stopped in the middle; nothing of it was saved
			return {"state": "lost"}
		if state["state"] == "queued" and not get_workers():
			return {"state": "no_worker"}
	return state


def run_background_submit(doctype, name):
	done = {"entries": 0}

	def count():
		done["entries"] += 1
		set_submit_state(doctype, name, state="running", done=done["entries"], total=total)

	total = 0
	try:
		doc = frappe.get_doc(doctype, name)
		total = len(doc.bookings())
		set_submit_state(doctype, name, state="running", done=0, total=total)
		frappe.flags.after_production_booking = count
		with production_plans_at_end():
			doc.submit()
		frappe.db.commit()
		set_submit_state(doctype, name, state="done")
		ok, message = 1, _("{0} submitted.").format(name)
	except Exception as e:
		frappe.db.rollback()
		frappe.log_error(title="Background submit failed: " + name)
		ok, message = 0, _("{0} could not be submitted: {1}").format(name, frappe.utils.strip_html(str(e)))
		set_submit_state(
			doctype, name, state="failed", message=message, modified=str(frappe.db.get_value(doctype, name, "modified"))
		)
	finally:
		frappe.flags.after_production_booking = None
	frappe.publish_realtime(
		"nexo_bg_submit", {"doctype": doctype, "name": name, "ok": ok, "message": message}, user=frappe.session.user
	)


@contextmanager
def production_plans_at_end():
	"""Every Manufacture entry makes ERPNext load its whole Production Plan to refresh the plan's status, the
	same for each sub-assembly. In a background submit that is done once per plan, after the last entry.
	Only for background jobs: each runs in a process of its own."""
	from erpnext.manufacturing.doctype.work_order.work_order import WorkOrder

	original = WorkOrder.update_production_plan_status
	waiting = {}

	def later(work_order):
		if work_order.production_plan_item:
			# a finished item: its own row of the plan is updated
			original(work_order)
		else:
			waiting[work_order.production_plan] = work_order.name

	WorkOrder.update_production_plan_status = later
	try:
		yield
	finally:
		WorkOrder.update_production_plan_status = original
	for work_order in waiting.values():
		original(frappe.get_doc("Work Order", work_order))


def set_style_markers(doc, method=None):
	"""Style: build Markers from Parts, as the PLM does, keeping the consumption already entered."""
	if not doc.get("parts"):
		return
	existing = {m.marker: m for m in doc.get("markers") or []}
	markers = {}
	for p in doc.parts:
		if not p.marker:
			continue
		m = markers.setdefault(p.marker, {"fabric": p.fabric, "parts": []})
		if p.fabric != m["fabric"]:
			frappe.throw(
				_("Marker {0} has parts in two fabrics ({1}, {2}). One marker is cut from one fabric.").format(
					p.marker, m["fabric"], p.fabric
				)
			)
		m["parts"].append(p.part_name)

	doc.set("markers", [])
	for marker, m in markers.items():
		old = existing.get(marker)
		doc.append(
			"markers",
			{
				"marker": marker,
				"fabric": m["fabric"],
				"fabric_name": frappe.db.get_value("Item", m["fabric"], "item_name"),
				"parts": ", ".join(m["parts"]),
				"consumption": frappe.utils.flt(old.consumption) if old else 0,
				"uom": (old.uom if old else None) or frappe.db.get_value("Item", m["fabric"], "stock_uom"),
			},
		)
