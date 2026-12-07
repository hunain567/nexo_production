"""Checks of a Customer Order Import before its Customer Order is made (Phase 5).

Every check has a code, a level and, where it has them, the sheet, cell, Items row, the value in the file,
the expected and the read value, and what to do:
  Critical  stops the Customer Order. It can't be passed in the form; only a file that is fixed and read
            again, a linked record or an entered value clears it. Quantity differences from the file's
            own totals are the one exception: a user with the role set in Customer Order Import Settings
            can accept them with a reason, which is recorded and holds only for those differences.
  Warning   the user should look; the order can be made.
  Info      only tells.
Checks come from three places, kept apart in "Found While": reading the file, matching its texts to
records, and checking the order itself. The same input and settings always give the same checks, in
the same order, each once.
"""

import hashlib
import json
import re

import frappe
from frappe import _
from frappe.utils import cint, getdate

from .extractor import MUST_FIX

CRITICAL, WARNING, INFO = "Critical", "Warning", "Info"
BLOCKING = (CRITICAL, "Error")  # Error: checks made before Phase 5
READING, MATCHING, ORDER = "Reading", "Matching", "Checking the Order"

# Quantity differences between the rows read and the file's own totals.
QTY_CODES = ("QTY_TOTAL_ROW_MISMATCH", "QTY_SIZE_TOTAL_MISMATCH")
MUST_FIX_FIELDS = {"Order Date": "order_date", "Ship Date": "ship_date"}

# Messages of imports read before Phase 5 kept their issues only as text: their codes are found here.
OLD_MESSAGES = (
	(re.compile(r"^Sheet (?P<sheet>.+?) row (?P<row>\d+): the file's total is (?P<expected>[\d,.]+) but (?P<actual>[\d,.]+) was read"), "QTY_TOTAL_ROW_MISMATCH"),
	(re.compile(r"^Sheet (?P<sheet>.+?): the size quantities do not add up to the TOTAL column \(row (?P<row>\d+)"), "QTY_SIZE_TOTAL_MISMATCH"),
)


def po_key(po):
	"""A PO number for comparing: capital letters, spaces and a leading 'PO', 'PO#', 'PO No.' or 'P.O.' do
	not count; every other character does. '4501', ' po 4501 ' and 'PO#4501' are the same PO; '4501' and
	'45-01' or '04501' are not, as they may well be different orders."""
	text = re.sub(r"\s+", "", str(po or "")).upper()
	text = re.sub(r"^(P\.?O\.?(NO\.?|NUMBER|#|:|-)*)(?=[A-Z0-9])", "", text)
	return text


def find_existing_orders(customer, po):
	"""Customer Orders of this customer whose PO is the same as po (see po_key), not cancelled."""
	if not customer or not po:
		return []
	key = po_key(po)
	rows = frappe.get_all(
		"Customer Order",
		filters={"customer": customer, "status": ("!=", "Cancelled")},
		fields=["name", "customer_po_number"],
		order_by="creation asc",
	)
	return [r for r in rows if po_key(r.customer_po_number) == key]


def find_other_imports(imp):
	"""Other open imports of the same file, or of the same customer and PO."""
	out = []
	if imp.file_hash:
		out += [(n, "file") for n in frappe.get_all(
			"Customer Order Import",
			filters={"file_hash": imp.file_hash, "name": ("!=", imp.name or ""), "status": ("!=", "Cancelled")},
			pluck="name",
		)]
	if imp.customer and imp.customer_po_number:
		key = po_key(imp.customer_po_number)
		for r in frappe.get_all(
			"Customer Order Import",
			filters={"customer": imp.customer, "name": ("!=", imp.name or ""), "status": ("!=", "Cancelled")},
			fields=["name", "customer_po_number"],
		):
			if po_key(r.customer_po_number) == key and r.name not in [n for n, _w in out]:
				out.append((r.name, "po"))
	return out


def read_issues(imp):
	"""The issues found while reading the file: from Issues From Reading, or, for an import read before
	Phase 5, from its warnings."""
	if imp.get("read_issues"):
		try:
			return json.loads(imp.read_issues)
		except ValueError:
			pass
	out = []
	for line in (imp.get("extraction_warnings") or imp.get("warnings") or "").split("\n"):
		if not line:
			continue
		issue = {"message": line, "code": "READ_NOTE", "level": WARNING}
		if line.startswith(MUST_FIX):
			head, _sep, _text = line.partition(": ")
			label = head[len(MUST_FIX):].strip(" ()")
			issue.update(code="READ_MUST_FIX", level=CRITICAL, field=label or None)
		for pattern, code in OLD_MESSAGES:
			match = pattern.match(line)
			if match:
				issue.update(code=code, level=CRITICAL, sheet=match.group("sheet"), row_no=int(match.group("row")),
					cell=f"row {match.group('row')}")
				if "expected" in match.groupdict():
					issue.update(expected=match.group("expected"), actual=match.group("actual"))
		out.append(issue)
	return out


def mismatch_key(issues):
	"""A fingerprint of the quantity differences, so an acceptance holds only for the ones accepted."""
	text = "\n".join(sorted(i["message"] for i in issues if i.get("code") in QTY_CODES))
	return hashlib.sha256(text.encode()).hexdigest()[:20] if text else ""


class CheckList:
	def __init__(self):
		self.rows, self.seen = [], set()

	def add(self, level, area, message, code, category=ORDER, **details):
		key = (code, details.get("sheet"), details.get("cell"), message)
		if key in self.seen:
			return  # each check once
		self.seen.add(key)
		self.rows.append({
			"level": level,
			"area": area,
			"message": message[:1000],
			"issue_code": code,
			"category": category,
			"blocks_generation": 1 if level in BLOCKING else 0,
			# action is a sentence (Small Text); the others are short Data fields
			**{k: (v if k == "item_row" else str(v)[:1000] if k == "action" else str(v)[:140]) for k, v in details.items() if v not in (None, "") and k in DETAIL_FIELDS},
		})


DETAIL_FIELDS = ("sheet", "cell", "item_row", "source_value", "expected", "actual", "action")


def item_row_of(imp, sheet, row_no):
	"""The Items row read from that sheet row, if any."""
	for row in imp.items:
		if row.get("sheet") == sheet and cint(row.get("row_no")) == cint(row_no):
			return row.idx
	return None


def run_checks(imp):
	"""All checks of the import, in a fixed order; returns them. imp.checks is set to them."""
	c = CheckList()

	# ---- the order
	if not imp.customer:
		c.add(CRITICAL, _("Order"), _("Select the Customer."), "ORDER_NO_CUSTOMER", action=_("Select the Customer."))
	elif cint(frappe.db.get_value("Customer", imp.customer, "disabled")):
		c.add(CRITICAL, _("Order"), _("Customer {0} is disabled.").format(imp.customer), "ORDER_CUSTOMER_DISABLED",
			action=_("Select another Customer or enable this one."))
	if not imp.customer_po_number:
		c.add(CRITICAL, _("Order"), _("Enter the Customer PO Number."), "ORDER_NO_PO", action=_("Enter the PO from the customer's file."))
	if not imp.order_date:
		c.add(CRITICAL, _("Order"), _("Enter the Order Date."), "ORDER_NO_DATE", action=_("Enter the Order Date."))
	elif imp.ship_date and getdate(imp.ship_date) < getdate(imp.order_date):
		# Critical: the Customer Order itself refuses such dates, so Generate would only fail (found in Phase 6).
		c.add(CRITICAL, _("Order"), _("The Ship Date {0} is before the Order Date {1}.").format(imp.ship_date, imp.order_date),
			"ORDER_SHIP_BEFORE_ORDER", expected=_("on or after {0}").format(imp.order_date), actual=str(imp.ship_date),
			action=_("Correct the Ship Date or the Order Date."))
	if not imp.items:
		c.add(CRITICAL, _("Items"), _("No order rows were read from the file."), "ITEMS_NONE", category=READING,
			action=_("Check the Header Row and Column Mapping in the Sheets tab."))

	# ---- duplicates, looked up now (never from an earlier result)
	orders = find_existing_orders(imp.customer, imp.customer_po_number)
	imp.existing_customer_order = orders[0].name if orders else None
	for order in orders:
		if order.name == imp.customer_order:
			continue
		same = order.customer_po_number == imp.customer_po_number
		why = _("the same customer and PO") if same else _("the same customer and PO {0} (written {1})").format(imp.customer_po_number, order.customer_po_number)
		if cint(imp.allow_duplicate_po):
			c.add(WARNING, _("Duplicate"), _("Customer Order {0} already exists for {1}; Allow Same PO Again is ticked.").format(order.name, why),
				"DUP_ORDER_ALLOWED", source_value=order.name)
		else:
			c.add(CRITICAL, _("Duplicate"),
				_("Customer Order {0} already exists for PO {1}: {2}. Tick Allow Same PO Again if this is a new order.").format(
					order.name, imp.customer_po_number, why),
				"DUP_ORDER_EXISTS", source_value=order.name, action=_("Open {0}; tick Allow Same PO Again only for a new order.").format(order.name))
	others = find_other_imports(imp)
	imp.duplicate_of = others[0][0] if others else None
	for name, how in others:
		c.add(WARNING, _("Duplicate"),
			_("This file was also imported in {0}.").format(name) if how == "file" else _("PO {0} is also being imported in {1}.").format(imp.customer_po_number, name),
			"DUP_IMPORT", source_value=name)

	# ---- the file is the one that was read, read with today's settings
	if imp.get("file_hash"):
		try:
			current = imp.current_file_hash()
		except Exception:
			current = None
		if current is None:
			c.add(CRITICAL, _("File"), _("The attached file can't be opened, so it can't be checked against what was read."), "FILE_MISSING",
				category=READING, action=_("Attach the customer's file again and click Analyze File."))
		elif current != imp.file_hash:
			c.add(CRITICAL, _("File"), _("The attached file is not the one that was read (its content changed). Click Analyze File and check the rows again."),
				"FILE_CHANGED", category=READING, expected=imp.file_hash[:12], actual=current[:12],
				action=_("Click Analyze File, or attach the file that was read."))
		elif imp.get("extraction_key"):
			reasons = [r for r in imp.read_again_reasons() if _("the attached file") not in r]
			styles = [r for r in reasons if r.startswith(_("Styles or Style aliases"))]
			layout = [r for r in reasons if r not in styles]
			if layout:
				c.add(CRITICAL, _("File"), _("What was read is out of date: {0}. Click Read Again and check the rows.").format(", ".join(layout)),
					"READ_STALE", category=READING, action=_("Click Read Again and review the result."))
			if styles:
				# New Styles (often made with Fix Missing) may split a code differently; the rows still
				# name their Style, so this is shown but does not stop the order.
				c.add(WARNING, _("File"), _("{0}. Click Read Again if a style code may now be read differently.").format(styles[0]),
					"READ_STYLES_CHANGED", category=READING, action=_("Click Read Again and review the result."))

	# ---- what reading the file found
	issues = read_issues(imp)
	accepted = imp.get("accepted_mismatch_reason") and imp.get("accepted_mismatch_key") == mismatch_key(issues)
	for issue in issues:
		level = issue.get("level") or WARNING
		field = MUST_FIX_FIELDS.get(issue.get("field") or "")
		if field and imp.get(field):
			continue  # the user entered the value the file did not give clearly
		message = issue["message"]
		if message.startswith(MUST_FIX):
			message = message.partition(": ")[2] or message
		details = {k: issue.get(k) for k in ("sheet", "cell", "source_value", "expected", "actual", "action")}
		if issue.get("row_no") and issue.get("sheet"):
			details["item_row"] = item_row_of(imp, issue["sheet"], issue["row_no"])
		if issue.get("code") in QTY_CODES and accepted:
			level = WARNING
			message += " " + _("Accepted by {0}: {1}").format(imp.mismatch_accepted_by, imp.accepted_mismatch_reason)
		elif issue.get("code") in QTY_CODES:
			details["action"] = (details.get("action") or "") + " " + _("Or, if the order is right as read, accept the difference with a reason.")
		if level == INFO or (level == WARNING and issue.get("code") == "READ_NOTE"):
			continue  # shown in Warnings; Checks keep what needs a look
		c.add(level, _("File"), message, issue.get("code") or "READ_NOTE", category=READING, **details)
	for issue in issues:
		if issue.get("code") == "READ_NO_FILE_TOTAL":
			c.add(INFO, _("File"), issue["message"], issue["code"], category=READING, sheet=issue.get("sheet"))

	# ---- matching
	for label, field, text_field, code in ((_("Style"), "style", "style_code", "MATCH_STYLE_MISSING"),
			(_("Size"), "size", "size_text", "MATCH_SIZE_MISSING"), (_("Color"), "color", "color_text", "MATCH_COLOR_MISSING")):
		missing = sorted({row.get(text_field) or _("(empty)") for row in imp.items if not row.get(field)})
		if missing:
			first = next(row for row in imp.items if not row.get(field))
			c.add(CRITICAL, _("Items"), _("{0} not found: {1}. Click Fix Missing to create or link them.").format(label, ", ".join(missing[:15])),
				code, category=MATCHING, item_row=first.idx, source_value=missing[0],
				action=_("Confirm or choose a record in Matches, or click Fix Missing."))
	teams = sorted({row.team_text for row in imp.items if row.team_text and not row.team})
	if teams:
		if imp.create_missing_teams:
			c.add(WARNING, _("Items"), _("{0} new Teams will be made: {1}").format(len(teams), ", ".join(teams[:15]) + (" ..." if len(teams) > 15 else "")),
				"MATCH_TEAMS_NEW", category=MATCHING)
		else:
			c.add(CRITICAL, _("Items"), _("Teams not found: {0}. Link them, or tick Create Missing Teams.").format(", ".join(teams[:15])),
				"MATCH_TEAM_MISSING", category=MATCHING)

	# ---- the rows
	seen = {}
	for row in imp.items:
		key = (row.style or row.style_code, row.colorway, row.team or row.team_text, row.color or row.color_text, row.size or row.size_text)
		if key in seen:
			c.add(CRITICAL, _("Items"), _("Row #{0} repeats Row #{1} ({2} / {3} / {4}).").format(
				row.idx, seen[key], row.style_code, row.team or row.team_text or "", row.size or ""), "ITEMS_REPEATED",
				item_row=row.idx, sheet=row.get("sheet"), cell=row.get("source"),
				action=_("Check both rows in the file; remove one or tell them apart (team, color)."))
		seen[key] = row.idx
		if cint(row.qty) <= 0:
			c.add(CRITICAL, _("Items"), _("Row #{0}: Qty must be more than 0.").format(row.idx), "ITEMS_QTY_NOT_POSITIVE",
				item_row=row.idx, sheet=row.get("sheet"), cell=row.get("source"), actual=row.qty)

	# ---- styles and materials (Plan Production)
	for style_row in (imp.get("style_rows") or []) if imp.plan_production else []:
		if not style_row.style:
			if not style_row.dress_category:
				c.add(CRITICAL, _("Styles"), _("Style {0} is new: select its Dress Category.").format(style_row.style_code), "STYLE_NO_CATEGORY")
			if not style_row.copy_from_style:
				c.add(CRITICAL, _("Styles"), _("Style {0} is new: select Copy From Style for its parts and markers.").format(style_row.style_code), "STYLE_NO_COPY_FROM")
		if style_row.source and style_row.source.startswith(_("Suggested:")):
			c.add(WARNING, _("Styles"), _("Style {0}: parts, markers and consumption are taken from {1}, the closest existing style. Check them before approving.").format(
				style_row.style_code, style_row.copy_from_style), "STYLE_COPIED_FROM_CLOSEST")
		for line in (style_row.missing or "").splitlines():
			if line and not line.startswith(_("New style")) and not (not style_row.style and line.startswith(_("No parts"))):
				c.add(WARNING, _("Styles"), _("Style {0}: {1}").format(style_row.style_code, line), "STYLE_DATA_MISSING")
	review = [row for row in imp.materials if not row.item]
	if review and imp.plan_production:
		c.add(WARNING, _("Materials"), _("{0} fabrics and accessories from the file have no Item: {1}").format(
			len(review), ", ".join(r.excel_description[:40] for r in review[:5])), "MATCH_MATERIAL_NO_ITEM", category=MATCHING)

	order = {CRITICAL: 0, "Error": 0, WARNING: 1, INFO: 2}
	rows = sorted(c.rows, key=lambda r: order.get(r["level"], 3))  # stable: same order within a level
	return rows


def blocking(checks):
	return [ch for ch in checks if ch["level"] in BLOCKING]
