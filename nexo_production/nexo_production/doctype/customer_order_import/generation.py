"""Make the records of an approved import through the app's own documents and rules.

Step 1, Generate: missing Teams, new Styles and the Customer Order (as Draft, like one entered by hand).
Step 2, Create PLMs: after the Customer Order is confirmed, one PLM per style; SKUs and BOMs are then made
by the PLM's own background job.

Each step runs in one database transaction: if anything fails, everything that step made is rolled back,
the import is marked Failed with the reason, and the step can be run again. Existing records are never
changed: a Team, Style or PLM that already exists is used as it is.
"""

import hashlib

import frappe
from frappe import _
from frappe.utils import cint, flt

from nexo_production.nexo_production.doctype.plm.style_loader import CHILD_TABLES

from . import validation
from .calculations import child_rows, production_source

OPEN_ORDER_STATUSES = ("Confirmed", "In Production")


def run_step(imp, step, method):
	"""Run one step in a savepoint; on error roll it back and keep the reason on the import."""
	frappe.db.savepoint("customer_order_import")
	try:
		method(imp)
	except Exception as e:
		frappe.db.rollback(save_point="customer_order_import")
		message = frappe.utils.strip_html(str(e)) or e.__class__.__name__
		frappe.log_error(title=f"Customer Order Import {imp.name}: {step} failed")
		frappe.db.set_value(
			"Customer Order Import",
			imp.name,
			{"status": "Failed", "error_log": f"{step}: {message}\n\n{frappe.get_traceback()}"[-8000:]},
		)
		audit(imp, _("{0} failed and nothing was kept: {1}").format(step, message))
		frappe.db.commit()
		frappe.throw(
			_("{0} failed and nothing was kept: {1}").format(step, message) + "<br>" + _("Fix it and click Try Again."),
			title=_("Not Generated"),
		)


def audit(imp, text):
	"""A line in the import's timeline (Comment): who, when and what."""
	imp.add_comment("Info", text[:1000])


LOCK_WAIT = 10  # seconds a Generate waits for another one making the same PO


def hold_lock(name, timeout=None):
	"""A database lock (MariaDB GET_LOCK) held until this request's transaction ends, so two requests
	can't make the same order at once. False when another request holds it."""
	got = frappe.db.sql("select get_lock(%s, %s)", (name, LOCK_WAIT if timeout is None else timeout))
	if not got or not got[0][0]:
		return False

	def release():
		frappe.db.sql("select release_lock(%s)", (name,))

	frappe.db.after_commit.add(release)
	frappe.db.after_rollback.add(release)
	return True


def order_lock_name(customer, po):
	key = hashlib.sha1(f"{customer}\x1f{validation.po_key(po)}".encode()).hexdigest()[:40]
	return f"coi-order-{key}"


@frappe.whitelist()
def generate(name):
	"""Step 1: Teams, Styles and the Customer Order of an approved import.

	Everything is checked here again, on the server, whatever the form showed: the user's rights, that this
	import has made no order yet (with the import's row locked, so a second click waits and then finds the
	order), that no Customer Order exists for the customer and PO (with a database lock on the customer
	and PO, so two imports of the same PO can't make two orders at once), that the file is the one that was
	read and was read with today's settings, and every Critical check. A blocked attempt makes nothing,
	and it is kept in the import's timeline with its reasons."""
	imp = frappe.get_doc("Customer Order Import", name)
	imp.check_permission("write")
	if not frappe.has_permission("Customer Order", "create"):
		frappe.throw(_("You are not allowed to make Customer Orders."), frappe.PermissionError)
	# The import's row is locked until this request ends; a second Generate waits here.
	frappe.db.sql("select name from `tabCustomer Order Import` where name = %s for update", name)
	imp.reload()
	if imp.customer_order and frappe.db.exists("Customer Order", imp.customer_order):
		return blocked(imp, [_("Customer Order {0} is already made from this import.").format(imp.customer_order)], "GEN_ALREADY_MADE")
	if imp.plan_production:
		if imp.status not in ("Approved", "Failed") or not imp.approved_by:
			frappe.throw(_("Approve the import first."))
	elif imp.status in ("Order Created", "Completed", "Cancelled"):
		frappe.throw(_("This import is {0}.").format(_(imp.status)))
	if imp.customer and imp.customer_po_number and not hold_lock(order_lock_name(imp.customer, imp.customer_po_number)):
		return blocked(imp, [_("Another user is making the Customer Order for PO {0} right now. Try again in a moment.").format(imp.customer_po_number)], "GEN_IN_PROGRESS")
	audit(imp, _("Generate clicked."))
	errors = imp.run_checks()
	if errors:
		if any(e.get("issue_code") == "DUP_ORDER_EXISTS" for e in errors):
			audit(imp, _("Duplicate found: {0}").format("; ".join(e["message"] for e in errors if e.get("issue_code") == "DUP_ORDER_EXISTS")))
		return blocked(imp, [e["message"] for e in errors], "GEN_CHECKS_FAILED")

	run_step(imp, _("Customer Order"), make_order)
	audit(imp, _("Customer Order {0} made as Draft.").format(imp.customer_order))
	imp.learn()
	link = f'<a href="/app/customer-order/{imp.customer_order}">{imp.customer_order}</a>'
	frappe.msgprint(
		_("Customer Order {0} made as Draft. Check and confirm it, then click Create PLMs here.").format(link)
		if imp.plan_production
		else _("Customer Order {0} made as Draft. Check it and confirm it.").format(link),
		title=_("Customer Order Made"),
		indicator="green",
	)
	return imp.customer_order


def blocked(imp, reasons, code):
	"""Nothing is made: the reasons are shown and kept in the timeline."""
	audit(imp, _("Generate stopped ({0}): {1}").format(code, "; ".join(reasons))[:1000])
	frappe.msgprint(
		_("The Customer Order was not made:") + "<br>" + "<br>".join(frappe.utils.escape_html(r) for r in reasons),
		title=_("Not Generated"),
		indicator="red",
	)
	return {"blocked": 1, "code": code, "reasons": reasons}


def make_order(imp):
	make_teams(imp)
	if imp.plan_production:
		make_styles(imp)

	order = frappe.new_doc("Customer Order")
	order.customer = imp.customer
	order.customer_po_number = imp.customer_po_number
	order.order_date = imp.order_date
	order.ship_date = imp.ship_date
	order.status = "Draft"  # never confirmed by the import: the user checks and confirms it
	order.comments = _("Imported from {0} ({1}).").format(imp.name, imp.file_name or "")
	for row in imp.items:
		order.append(
			"items",
			{
				"style": row.style,
				"colorway": row.colorway,
				"team": row.team,
				"color": row.color,
				"size": row.size,
				"qty": cint(row.qty),
			},
		)
	order.insert()

	imp.flags.status_change = True
	imp.customer_order = order.name
	imp.status = "Order Created" if imp.plan_production else "Completed"
	if not imp.approved_by:
		# Creating the order is the approval of what the import read.
		imp.approved_by = frappe.session.user
		imp.approved_on = frappe.utils.now_datetime()
	imp.error_log = None
	imp.save()


def make_teams(imp):
	"""Teams named in the file that are not in the Team list. The file's colorway (often the league) is
	kept as the Team's League."""
	made = {}
	for row in imp.items:
		if row.team or not row.team_text:
			continue
		if not imp.create_missing_teams:
			frappe.throw(_("Team {0} is not in the Team list.").format(row.team_text))
		if row.team_text not in made:
			existing = frappe.db.get_value("Team", {"team_name": row.team_text})
			if existing:
				made[row.team_text] = existing
			else:
				team = frappe.get_doc({"doctype": "Team", "team_name": row.team_text, "league": row.colorway})
				team.insert()
				made[row.team_text] = team.name
		row.team = made[row.team_text]


def make_styles(imp):
	"""A new style from the file, with the parts, markers, accessories and route of Copy From Style and
	the consumption entered on the import."""
	for style_row in imp.style_rows:
		if style_row.style:
			continue
		if frappe.db.exists("Style", style_row.style_code):
			style_row.style = style_row.style_code
		else:
			source, _label = production_source(None, style_row.copy_from_style)
			if not source:
				frappe.throw(_("Style {0}: select Copy From Style.").format(style_row.style_code))
			style = frappe.new_doc("Style")
			style.style_code = style_row.style_code
			style.style_name = style_row.product_description or style_row.style_code
			style.customer = imp.customer
			style.dress_category = style_row.dress_category
			style.route = source.route
			for table in CHILD_TABLES:
				for values in child_rows(source, table):
					style.append(table, values)
			consumption = {c.marker: c for c in imp.consumption if c.style_code == style_row.style_code}
			for part in style.parts:
				if consumption.get(part.marker) and consumption[part.marker].fabric:
					part.fabric = consumption[part.marker].fabric
			for marker in style.markers:
				if marker.marker in consumption:
					marker.consumption = flt(consumption[marker.marker].consumption)
			style.insert()
			style_row.style = style.name
			style_row.style_status = "Existing"
		for row in imp.items:
			if row.style_code == style_row.style_code:
				row.style = style_row.style


@frappe.whitelist()
def create_plms(name):
	"""Step 2: one PLM per style of the confirmed Customer Order, then their SKUs and BOMs."""
	imp = frappe.get_doc("Customer Order Import", name)
	imp.check_permission("write")
	if imp.status not in ("Order Created", "Failed") or not imp.customer_order:
		frappe.throw(_("Generate the Customer Order first."))
	status = frappe.db.get_value("Customer Order", imp.customer_order, "status")
	if status not in OPEN_ORDER_STATUSES:
		frappe.throw(
			_("Customer Order {0} is {1}. Confirm it first; a PLM is only made for a confirmed order.").format(
				imp.customer_order, _(status)
			)
		)

	run_step(imp, _("PLM"), make_plms)
	started = start_sku_jobs(imp)
	frappe.msgprint(
		_("{0} PLMs ready. SKUs and BOMs are being made in the background for {1} of them.").format(
			len(imp.results), started
		)
		+ ("<br>" + _("The others need attention; see the PLMs table.") if started < len(imp.results) else ""),
		title=_("PLMs Made"),
		indicator="green" if started == len(imp.results) else "orange",
	)
	return len(imp.results)


def make_plms(imp):
	imp.set("results", [])
	for style_row in imp.style_rows:
		style = style_row.style or frappe.db.get_value("Customer Order Item", {"parent": imp.customer_order, "style": style_row.style_code}, "style")
		if not style:
			frappe.throw(_("Style {0} is not in Customer Order {1}.").format(style_row.style_code, imp.customer_order))

		existing = frappe.db.get_value("PLM", {"customer_order": imp.customer_order, "style": style})
		if existing:
			# Made in an earlier run: used as it is, never changed.
			imp.append("results", {"style": style, "plm": existing, "plm_status": _("Already made")})
			continue

		source, _label = production_source(style)
		plm = frappe.new_doc("PLM")
		plm.customer_order = imp.customer_order
		plm.style = style
		plm.extra_percent = flt(style_row.extra_percent)
		if source:
			plm.route = source.route
			for table in CHILD_TABLES:
				for values in child_rows(source, table):
					plm.append(table, values)
			# This order's consumption, as entered and approved on the import.
			consumption = {c.marker: c for c in imp.consumption if c.style_code == style_row.style_code}
			for part in plm.parts:
				if consumption.get(part.marker) and consumption[part.marker].fabric:
					part.fabric = consumption[part.marker].fabric
			for marker in plm.markers:
				if marker.marker in consumption:
					marker.consumption = flt(consumption[marker.marker].consumption)
		plm.load_quantities()
		try:
			plm.load_previous_artwork()
		except Exception:
			# Artwork of the last PLM is a convenience; the PLM is made without it.
			plm.set("artworks", [])
		plm.insert()
		missing = [m.marker for m in plm.markers if flt(m.consumption) <= 0]
		imp.append(
			"results",
			{
				"style": style,
				"plm": plm.name,
				"plm_status": _("Needs attention: consumption missing for {0}").format(", ".join(missing))
				if missing
				else (_("Ready") if plm.operations else _("Needs attention: no operations")),
			},
		)

	imp.flags.status_change = True
	imp.status = "Completed"
	imp.error_log = None
	imp.save()


def start_sku_jobs(imp):
	"""SKUs and BOMs of every ready PLM, by the PLM's own background job."""
	from nexo_production.nexo_production.doctype.plm.plm import start_plm_job

	started = 0
	for row in imp.results:
		if row.plm_status != _("Ready"):
			continue
		try:
			start_plm_job(row.plm, "create_skus")
			row.db_set("plm_status", _("SKUs and BOMs started"))
			started += 1
		except Exception as e:
			row.db_set("plm_status", _("Needs attention: {0}").format(frappe.utils.strip_html(str(e)))[:140])
	return started
