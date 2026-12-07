"""Read-only data for the Order Summary page (Phase 6).

Everything here reads: the import's rows, its Matches, the checks of validation.py run afresh (not
saved), and the user's permissions. Nothing is changed. Changes go through the import's own methods
(decide_matches, validate_import, accept_quantity_differences) and generation.generate, which check
everything again on the server.
"""

import re

import frappe
from frappe import _
from frappe.utils import cint

from . import validation

SIZE_ORDER = [
	"2T", "3T", "4T", "5T", "6T", "YXXS", "YXS", "YS", "YM", "YL", "YXL", "2Y", "4Y", "6Y", "8Y", "10Y", "12Y", "14Y", "16Y",
	"XXS", "AXXS", "XS", "AXS", "XS/S", "S", "AS", "S/M", "M", "AM", "M/L", "L", "AL", "LT", "L/XL", "XL", "AXL", "XLT",
	"XL/2XL", "XXL", "2XL", "A2XL", "2XLT", "XXXL", "3XL", "A3XL", "3XLT", "4XL", "4XLT", "5XL", "6XL",
]
ITEM_FIELDS = [
	"idx", "sheet", "row_no", "source", "original_style_code", "normalized_style_code", "style_code", "style",
	"product_description", "colorway", "team_text", "team", "color_text", "color", "size_text", "size", "qty",
]
PAGE_LENGTH = 50
OVERVIEW_CHECKS = 200
MAX_PAGE_LENGTH = 500
FILE_CODES = ("FILE_CHANGED", "FILE_MISSING", "READ_STALE")
DUPLICATE_CODES = ("DUP_ORDER_EXISTS",)
QUANTITY_CODES = ("QTY_SIZE_TOTAL_MISMATCH", "QTY_TOTAL_ROW_MISMATCH", "ITEMS_QTY_NOT_POSITIVE", "ITEMS_REPEATED")
MAPPING_CODES = ("MATCH_STYLE_MISSING", "MATCH_SIZE_MISSING", "MATCH_COLOR_MISSING", "MATCH_TEAM_MISSING")
LEVEL_RANK = {"Critical": 0, "Error": 0, "Warning": 1, "Info": 2}


# ------------------------------------------------------------------ loading


def load(name):
	"""The import, if the user may read it."""
	imp = frappe.get_doc("Customer Order Import", name)
	imp.check_permission("read")
	return imp


def rows_of(name):
	"""The import's order rows as plain dicts, in file order (read straight from the table: no document)."""
	return frappe.get_all(
		"Customer Order Import Item",
		filters={"parent": name, "parenttype": "Customer Order Import", "parentfield": "items"},
		fields=ITEM_FIELDS,
		order_by="idx asc",
		limit_page_length=0,
	)


def style_key(row):
	"""Rows of one style: the code as the customer wrote it."""
	return row.get("original_style_code") or row.get("style_code") or ""


def color_label(row):
	return row.get("color") or row.get("color_text") or ""


def size_label(row):
	return row.get("size") or row.get("size_text") or ""


def size_rank(sizes):
	"""Sizes in garment order (S before M), then as they came; uses each Size's Sort Order when it has one."""
	sort_orders = {}
	linked = [s for s in sizes if s]
	if linked:
		for r in frappe.get_all("Size", filters={"name": ("in", linked)}, fields=["name", "sort_order"]):
			if cint(r.sort_order):
				sort_orders[r.name] = cint(r.sort_order)
	first_seen = {s: i for i, s in enumerate(sizes)}
	upper = [s.upper() for s in SIZE_ORDER]

	def rank(size):
		if size in sort_orders:
			return (0, sort_orders[size], first_seen[size])
		text = str(size).upper()
		if text in upper:
			return (1, upper.index(text), first_seen[size])
		return (2, 0, first_seen[size])

	return sorted(sizes, key=rank)


def unique(values):
	return list(dict.fromkeys(v for v in values if v not in (None, "")))


# ------------------------------------------------------------------ matches and checks per style


def match_lines(imp):
	"""Matches by (kind, text in file)."""
	out = {}
	for m in imp.get("matches") or []:
		out[(m.match_for, (m.text_in_file or "").strip().lower())] = m
	return out


def match_state(line, linked):
	"""One word for a text of the file: what the user sees in the Match Status column."""
	if linked:
		if line is None:
			return "Matched"
		if line.decision == "Confirmed":
			return "Confirmed"
		return "Matched"  # Linked by Rule: an exact or approved match
	if line is None:
		return "Not Found"
	if line.decision in ("Rejected", "Left Unmatched"):
		return line.decision
	if line.category == "Ambiguous":
		return "Ambiguous"
	if line.decision == "Suggested":
		return "Suggested"
	return "Not Found"


def worst(levels):
	levels = [lvl for lvl in levels if lvl]
	if not levels:
		return "OK"
	level = min(levels, key=lambda lvl: LEVEL_RANK.get(lvl, 3))
	return "Critical" if level in ("Critical", "Error") else level


def checks_by_row(checks):
	by_row = {}
	for c in checks:
		if c.get("item_row"):
			by_row.setdefault(cint(c["item_row"]), []).append(c)
	return by_row


def quantity_rows(issues):
	"""Sheet rows whose stated total differs from what was read: (sheet, row_no) -> {expected, actual, code}."""
	out = {}
	for issue in issues:
		if issue.get("code") == "QTY_SIZE_TOTAL_MISMATCH":
			for r in issue.get("rows") or ([{"row_no": issue.get("row_no"), "expected": issue.get("expected"), "actual": issue.get("actual")}] if issue.get("row_no") else []):
				out[(issue.get("sheet"), cint(r["row_no"]))] = {"expected": r["expected"], "actual": r["actual"], "code": issue["code"]}
	return out


# ------------------------------------------------------------------ readiness


def readiness(imp, checks):
	"""What Generate would decide now, explained item by item. Generate checks all of it again itself."""
	critical = [c for c in checks if c["level"] in validation.BLOCKING]
	warnings = [c for c in checks if c["level"] == validation.WARNING]
	made = bool(imp.customer_order and frappe.db.exists("Customer Order", imp.customer_order))
	may_create = bool(frappe.has_permission("Customer Order", "create")) and bool(imp.has_permission("write"))

	def item(key, label, ok, detail):
		return {"key": key, "label": label, "ok": bool(ok), "detail": detail}

	def problems(code_list):
		return [c["message"] for c in critical if c["issue_code"] in code_list]

	def short(messages, empty):
		"""The first problems and how many more: the full list is in Validation."""
		if not messages:
			return empty
		shown = "; ".join(messages[:2])
		return shown + (" " + _("and {0} more (see Validation).").format(len(messages) - 2) if len(messages) > 2 else "")

	other = [c["message"] for c in critical if c["issue_code"] not in FILE_CODES + DUPLICATE_CODES + QUANTITY_CODES + MAPPING_CODES]
	items = [
		item("file", _("Source file is the one that was read"), not problems(FILE_CODES),
			short(problems(FILE_CODES), _("SHA-256 {0}… matches.").format((imp.file_hash or "")[:12]) if imp.file_hash else _("No file fingerprint."))),
		item("duplicate", _("No Customer Order exists for this PO"), not problems(DUPLICATE_CODES), short(problems(DUPLICATE_CODES), _("Checked now."))),
		item("quantity", _("Quantities and rows are consistent"), not problems(QUANTITY_CODES), short(problems(QUANTITY_CODES), _("No differences, no repeated rows."))),
		item("mapping", _("Styles, colors, sizes and teams are linked"), not problems(MAPPING_CODES), short(problems(MAPPING_CODES), _("All rows are linked."))),
		item("critical", _("No other critical checks"), not other, short(other, _("None."))),
		item("permission", _("You may create Customer Orders"), may_create, _("Yes.") if may_create else _("You don't have permission to create Customer Orders from this import.")),
	]
	approval_needed = bool(imp.plan_production and not (imp.status in ("Approved", "Failed") and imp.approved_by))
	if imp.plan_production:
		items.append(item("approval", _("Approved for production planning"), not approval_needed,
			_("Approved by {0}.").format(imp.approved_by) if not approval_needed else _("Approve it in the import form first.")))

	if made:
		state = "Already Generated"
	elif critical or not may_create or imp.status == "Cancelled":
		state = "Generation Blocked"
	elif approval_needed or warnings:
		state = "Review Required"
	else:
		state = "Ready for Generation"
	return {
		"state": state,
		"can_generate": state in ("Ready for Generation", "Review Required") and not approval_needed,
		"items": items,
		"critical": len(critical),
		"warnings": len(warnings),
		"customer_order": imp.customer_order if made else None,
		"customer_order_status": frappe.db.get_value("Customer Order", imp.customer_order, "status") if made else None,
	}


# ------------------------------------------------------------------ API


@frappe.whitelist()
def get_overview(name):
	"""Header, metrics, readiness and the checks of the import as they are now (checked afresh, not saved)."""
	imp = load(name)
	rows = rows_of(name)
	checks = validation.run_checks(imp)
	row_styles = {r.idx: style_key(r) for r in rows}
	for c in checks:
		c["style"] = row_styles.get(cint(c.get("item_row"))) if c.get("item_row") else None
	linked = [r for r in rows if r.style and r.color and r.size and (r.team or not r.team_text)]
	saved = [(c.level, c.issue_code, c.message) for c in imp.get("checks") or []]
	return {
		"header": {
			"name": imp.name,
			"customer": imp.customer,
			"customer_name": imp.customer_name or imp.customer_text,
			"customer_po_number": imp.customer_po_number,
			"order_date": imp.order_date,
			"ship_date": imp.ship_date,
			"file_name": imp.file_name,
			"import_file": imp.import_file,
			"status": imp.status,
			"plan_production": cint(imp.plan_production),
			"template": imp.template,
			"extracted_on": imp.extracted_on,
			"matched_on": imp.matched_on,
			"locked": imp.status in ("Approved", "Order Created", "Generating", "Completed", "Cancelled"),
			"can_write": bool(imp.has_permission("write")),
			"accepted_mismatch_reason": imp.accepted_mismatch_reason,
			"mismatch_accepted_by": imp.mismatch_accepted_by,
			"sheets": [
				{"sheet": r.sheet_name, "include": cint(r.include), "header_row": cint(r.header_row),
					"rows": len([x for x in rows if x.sheet == r.sheet_name])}
				for r in imp.get("sheets") or []
			],
			# the last failed step, as generation.run_step kept it: its first line only
			"error": (imp.error_log or "").split("\n")[0][:500] if imp.status == "Failed" else None,
		},
		"metrics": {
			"styles": len(unique(style_key(r) for r in rows)),
			"colors": len(unique(color_label(r) for r in rows)),
			"sizes": len(unique(size_label(r) for r in rows)),
			"qty": sum(cint(r.qty) for r in rows),
			"rows": len(rows),
			"matched_rows": len(linked),
			"unmatched_rows": len(rows) - len(linked),
			"critical": len([c for c in checks if c["level"] in validation.BLOCKING]),
			"warnings": len([c for c in checks if c["level"] == validation.WARNING]),
			"info": len([c for c in checks if c["level"] == validation.INFO]),
			"open_matches": len([m for m in imp.get("matches") or [] if m.decision in ("Suggested", "Not Found")]),
		},
		# the first checks only (Critical first) for Needs Attention; the Validation list pages them (get_checks)
		"checks": checks[:OVERVIEW_CHECKS],
		"checks_total": len(checks),
		"checks_saved_differ": saved != [(c["level"], c["issue_code"], c["message"]) for c in checks],
		"readiness": readiness(imp, checks),
	}


def style_summaries(imp, rows):
	lines = match_lines(imp)
	by_row = checks_by_row(validation.run_checks(imp)) if rows else {}
	styles = {}
	for r in rows:
		key = style_key(r)
		s = styles.setdefault(key, {"style_code": key, "styles": [], "description": None, "colors": [], "sizes": [], "qty": 0,
			"rows": 0, "unlinked": 0, "levels": [], "texts": set()})
		s["styles"].append(r.style)
		s["description"] = s["description"] or r.product_description
		s["colors"].append(color_label(r))
		s["sizes"].append(size_label(r))
		s["qty"] += cint(r.qty)
		s["rows"] += 1
		s["unlinked"] += 0 if r.style else 1
		s["texts"].add(r.style_code or key)
		s["levels"] += [c["level"] for c in by_row.get(cint(r.idx), [])]
		if not (r.style and r.color and r.size) or (r.team_text and not r.team and not cint(imp.create_missing_teams)):
			# MATCH_*_MISSING is one check for all such rows; each of them stops the order.
			s["levels"].append(validation.CRITICAL)
	out = []
	for s in styles.values():
		linked_styles = unique(s["styles"])
		states = [match_state(lines.get(("Style", (t or "").strip().lower())), not s["unlinked"]) for t in sorted(s["texts"])]
		state = next((st for st in ("Ambiguous", "Not Found", "Rejected", "Left Unmatched", "Suggested") if st in states), states[0] if states else "Not Found")
		if s["unlinked"] and state in ("Matched", "Confirmed"):
			state = "Not Found"
		out.append({
			"style_code": s["style_code"],
			"style": linked_styles[0] if len(linked_styles) == 1 else (_("{0} styles").format(len(linked_styles)) if linked_styles else None),
			"styles": linked_styles,
			"description": s["description"],
			"colors": len(unique(s["colors"])),
			"sizes": len(unique(s["sizes"])),
			"qty": s["qty"],
			"rows": s["rows"],
			"match_status": state,
			"validation": worst(s["levels"]),
		})
	return out


SORTS = {"style_code": str, "style": str, "description": str, "colors": int, "sizes": int, "qty": int, "match_status": str, "validation": str}


@frappe.whitelist()
def get_styles(name, search=None, match_status=None, validation_status=None, sort_by="style_code", sort_order="asc", start=0, page_length=PAGE_LENGTH):
	"""One line per style of the file, filtered, sorted and paged on the server."""
	imp = load(name)
	rows = rows_of(name)
	styles = style_summaries(imp, rows)
	total_all = len(styles)
	if search:
		needle = str(search).strip().lower()
		styles = [s for s in styles if needle in " ".join(str(s.get(k) or "") for k in ("style_code", "style", "description")).lower()]
	if match_status:
		styles = [s for s in styles if s["match_status"] == match_status]
	if validation_status:
		styles = [s for s in styles if s["validation"] == validation_status]
	if sort_by not in SORTS:
		sort_by = "style_code"
	rank = {"Critical": 0, "Warning": 1, "Info": 2, "OK": 3}

	def key(s):
		value = s.get(sort_by)
		if sort_by == "validation":
			return (rank.get(value, 9), s["style_code"])
		if SORTS[sort_by] is int:
			return (cint(value), s["style_code"])
		return ((value or "").lower(), s["style_code"])

	styles.sort(key=key, reverse=sort_order == "desc")
	start = max(cint(start), 0)
	page_length = min(max(cint(page_length) or PAGE_LENGTH, 1), MAX_PAGE_LENGTH)
	return {
		"total": len(styles),
		"total_all": total_all,
		"start": start,
		"page_length": page_length,
		"rows": styles[start : start + page_length],
	}


@frappe.whitelist()
def get_style(name, style_code, start=0, page_length=PAGE_LENGTH, focus_row=None):
	"""One style: its codes, the size matrix by color, each color, the Matches of its texts, its checks and
	its rows (paged). With focus_row (an Items row number), the page of rows holding that row is returned."""
	imp = load(name)
	all_rows = rows_of(name)
	rows = [r for r in all_rows if style_key(r) == style_code]
	if not rows:
		frappe.throw(_("Style {0} is not in this import.").format(style_code))
	lines = match_lines(imp)
	checks = validation.run_checks(imp)
	idx = {cint(r.idx) for r in rows}
	style_checks = [c for c in checks if cint(c.get("item_row")) in idx]
	qty_rows = quantity_rows(validation.read_issues(imp))

	sizes = size_rank(unique(size_label(r) for r in rows))
	colors = unique(color_label(r) for r in rows)
	matrix = {c: {s: 0 for s in sizes} for c in colors}
	for r in rows:
		matrix[color_label(r)][size_label(r)] += cint(r.qty)
	color_rows = []
	for c in colors:
		sample = next(r for r in rows if color_label(r) == c)
		texts = unique(r.color_text for r in rows if color_label(r) == c)
		line = lines.get(("Color", (sample.color_text or "").strip().lower()))
		color_rows.append({
			"color": c,
			"color_text": ", ".join(texts) or None,
			"normalized": line.normalized_text if line else None,
			"linked": sample.color,
			"match_status": match_state(line, bool(sample.color)),
			"reason": line.reason if line else None,
			"sizes": matrix[c],
			"qty": sum(matrix[c].values()),
		})
	size_totals = {s: sum(matrix[c][s] for c in colors) for s in sizes}

	texts = {
		"Style": unique(r.style_code for r in rows),
		"Color": unique(r.color_text for r in rows),
		"Size": unique(r.size_text for r in rows),
		"Team": unique(r.team_text for r in rows),
	}
	matches = []
	for kind, values in texts.items():
		for t in values:
			m = lines.get((kind, t.strip().lower()))
			if m:
				matches.append(match_dict(m))
	start = max(cint(start), 0)
	page_length = min(max(cint(page_length) or PAGE_LENGTH, 1), MAX_PAGE_LENGTH)
	if focus_row:
		at = next((i for i, r in enumerate(rows) if cint(r.idx) == cint(focus_row)), None)
		if at is not None:
			start = (at // page_length) * page_length
	first = rows[0]
	levels = [c["level"] for c in style_checks]
	if any(not (r.style and r.color and r.size) for r in rows):
		levels.append(validation.CRITICAL)  # the same rule as the Styles list
	return {
		"style_code": style_code,
		"original_style_code": first.original_style_code or first.style_code,
		"normalized_style_code": first.normalized_style_code,
		"style_codes_read": texts["Style"],
		"styles": unique(r.style for r in rows),
		"description": next((r.product_description for r in rows if r.product_description), None),
		"teams": unique(r.team or r.team_text for r in rows),
		"qty": sum(cint(r.qty) for r in rows),
		"sizes": sizes,
		"colors": color_rows,
		"size_totals": size_totals,
		"matches": matches,
		"checks": style_checks,
		"validation": worst(levels),
		"linked": all(r.style and r.color and r.size for r in rows),
		"quantity_differences": [
			{"sheet": sheet, "row_no": row_no, **diff}
			for (sheet, row_no), diff in sorted(qty_rows.items(), key=lambda kv: (kv[0][0] or "", kv[0][1]))
			if any(r.sheet == sheet and cint(r.row_no) == row_no for r in rows)
		],
		"rows_total": len(rows),
		"rows": rows[start : start + page_length],
		"start": start,
		"page_length": page_length,
		"focus_row": cint(focus_row) or None,
	}


def match_dict(m):
	fields = ("name", "match_for", "text_in_file", "proposed", "category", "decision", "rows", "normalized_text", "method",
		"reason", "alternatives", "decided_by", "decided_on")
	return {**{f: m.get(f) for f in fields}, "remember": cint(m.get("remember"))}


@frappe.whitelist()
def get_colors(name):
	"""Every color of the order: the text in the file, normalized, the linked Color, sizes and quantity."""
	imp = load(name)
	rows = rows_of(name)
	lines = match_lines(imp)
	sizes = size_rank(unique(size_label(r) for r in rows))
	colors = {}
	for r in rows:
		key = (r.color_text or "", r.color or "")
		c = colors.setdefault(key, {"color_text": r.color_text, "linked": r.color, "styles": set(), "sizes": {s: 0 for s in sizes}, "qty": 0})
		c["styles"].add(style_key(r))
		c["sizes"][size_label(r)] += cint(r.qty)
		c["qty"] += cint(r.qty)
	out = []
	for c in colors.values():
		line = lines.get(("Color", (c["color_text"] or "").strip().lower()))
		out.append({
			"color_text": c["color_text"], "linked": c["linked"], "normalized": line.normalized_text if line else None,
			"match_status": match_state(line, bool(c["linked"])), "reason": line.reason if line else None,
			"alternatives": line.alternatives if line else None, "styles": len(c["styles"]), "sizes": c["sizes"], "qty": c["qty"],
		})
	order = {"Ambiguous": 0, "Not Found": 1, "Suggested": 2, "Rejected": 3, "Left Unmatched": 4}
	out.sort(key=lambda c: (order.get(c["match_status"], 9), (c["color_text"] or c["linked"] or "").lower()))
	return {"sizes": sizes, "colors": out, "size_totals": {s: sum(c["sizes"][s] for c in out) for s in sizes}}


@frappe.whitelist()
def get_quantities(name):
	"""Totals of the order computed three ways, the totals the file states, and every row that differs."""
	imp = load(name)
	rows = rows_of(name)
	issues = validation.read_issues(imp)
	by_size, by_color, by_sheet = {}, {}, {}
	for r in rows:
		by_size[size_label(r)] = by_size.get(size_label(r), 0) + cint(r.qty)
		by_color[color_label(r)] = by_color.get(color_label(r), 0) + cint(r.qty)
		by_sheet[r.sheet] = by_sheet.get(r.sheet, 0) + cint(r.qty)
	total = sum(cint(r.qty) for r in rows)
	stated = [i for i in issues if i.get("code") == "READ_FILE_TOTALS"]
	sheets = []
	for sheet in unique([r.sheet for r in rows] + [i.get("sheet") for i in stated]):
		info = next((i for i in stated if i.get("sheet") == sheet), {})
		total_rows = info.get("total_rows") or []
		sheets.append({
			"sheet": sheet,
			"read": by_sheet.get(sheet, 0),
			"file_total": sum(t["stated"] for t in total_rows) if total_rows else None,
			"file_total_rows": total_rows,
			"row_totals_stated": info.get("row_totals_stated") if info.get("rows_with_total") else None,
			"row_totals_read": info.get("row_totals_read") if info.get("rows_with_total") else None,
			"rows_with_total": info.get("rows_with_total") or 0,
			"no_total": any(i.get("code") == "READ_NO_FILE_TOTAL" and i.get("sheet") == sheet for i in issues),
		})
	differences = []
	row_by_sheet_row = {}
	for r in rows:
		row_by_sheet_row.setdefault((r.sheet, cint(r.row_no)), r)
	for (sheet, row_no), diff in sorted(quantity_rows(issues).items(), key=lambda kv: (kv[0][0] or "", kv[0][1])):
		r = row_by_sheet_row.get((sheet, row_no))
		differences.append({"kind": "row", "sheet": sheet, "row_no": row_no, "style_code": style_key(r) if r else None,
			"color": color_label(r) if r else None, "expected": diff["expected"], "actual": diff["actual"],
			"difference": (diff["actual"] or 0) - (diff["expected"] or 0) if isinstance(diff["actual"], int | float) and isinstance(diff["expected"], int | float) else None})
	for i in issues:
		if i.get("code") == "QTY_TOTAL_ROW_MISMATCH":
			differences.append({"kind": "total", "sheet": i.get("sheet"), "row_no": i.get("row_no"), "style_code": None, "color": None,
				"expected": number(i.get("expected")), "actual": number(i.get("actual")),
				"difference": (number(i.get("actual")) or 0) - (number(i.get("expected")) or 0)})
	file_totals = [s["file_total"] for s in sheets if s["file_total"] is not None]
	return {
		"total": total,
		"by_size_total": sum(by_size.values()),
		"by_color_total": sum(by_color.values()),
		"file_total": sum(file_totals) if file_totals else None,
		"file_total_sheets": len(file_totals),
		"sheets": sheets,
		"differences": differences,
		"accepted": {"reason": imp.accepted_mismatch_reason, "by": imp.mismatch_accepted_by, "on": imp.mismatch_accepted_on}
		if imp.accepted_mismatch_reason else None,
	}


def number(text):
	try:
		return float(re.sub(r"[^\d.\-]", "", str(text))) if text not in (None, "") else None
	except ValueError:
		return None


@frappe.whitelist()
def get_matches(name, match_for=None, state=None):
	"""Lines of Matches, the uncertain first."""
	imp = load(name)
	out = [match_dict(m) for m in imp.get("matches") or []]
	if match_for:
		out = [m for m in out if m["match_for"] == match_for]
	if state == "open":
		out = [m for m in out if m["decision"] in ("Suggested", "Not Found")]
	elif state:
		out = [m for m in out if m["decision"] == state]
	order = {"Not Found": 0, "Suggested": 1, "Rejected": 2, "Left Unmatched": 3, "Confirmed": 4, "Linked by Rule": 5}
	out.sort(key=lambda m: (order.get(m["decision"], 9), m["match_for"], (m["text_in_file"] or "").lower()))
	return {"matches": out, "locked": imp.status in ("Approved", "Order Created", "Generating", "Completed", "Cancelled"),
		"can_write": bool(imp.has_permission("write"))}


@frappe.whitelist()
def get_checks(name, level=None, category=None, search=None, start=0, page_length=100):
	"""The checks of the import as they are now, filtered and paged on the server (a file can give tens of
	thousands, e.g. one repeated row each)."""
	imp = load(name)
	checks = validation.run_checks(imp)
	row_styles = {cint(r.idx): style_key(r) for r in rows_of(name)}
	for c in checks:
		c["style"] = row_styles.get(cint(c.get("item_row"))) if c.get("item_row") else None
	counts = {"": len(checks), "Critical": len([c for c in checks if c["level"] in validation.BLOCKING]),
		"Warning": len([c for c in checks if c["level"] == validation.WARNING]), "Info": len([c for c in checks if c["level"] == validation.INFO])}
	if level == "Critical":
		checks = [c for c in checks if c["level"] in validation.BLOCKING]
	elif level:
		checks = [c for c in checks if c["level"] == level]
	if category:
		checks = [c for c in checks if c.get("category") == category]
	if search:
		needle = str(search).strip().lower()
		checks = [c for c in checks if needle in " ".join(str(c.get(k) or "") for k in ("issue_code", "message", "style", "sheet", "cell")).lower()]
	start = max(cint(start), 0)
	page_length = min(max(cint(page_length) or 100, 1), MAX_PAGE_LENGTH)
	return {"counts": counts, "total": len(checks), "start": start, "page_length": page_length, "rows": checks[start : start + page_length]}
