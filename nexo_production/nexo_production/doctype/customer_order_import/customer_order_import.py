import hashlib
import json
import os

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt, getdate

from .excel_reader import ExcelReadError, read_workbook
from .calculations import calculate, prepare_styles
from .matcher import DEFAULT_THRESHOLD, NameIndex, match_material, match_text
from . import learning
from . import validation
from .extractor import (
	Issue,
	interpret_date,
	is_no_date,
	must_fix,
	split_style_endings,
	split_tables,
	COLUMN_TARGETS,
	detect_columns,
	extract_sheet,
	find_document_fields,
	find_sheet_fields,
	is_summary_sheet,
	leftover_cells,
	normalize,
	repeated_rows,
	sheet_defaults,
	size_names,
)

# "Must fix: ..." or "Must fix (Ship Date): ..." in the warnings: an Error check (the second only while
# that field is empty). Written by the extractor and by extract_rows.
MUST_FIX_FIELDS = {"Order Date": "order_date", "Ship Date": "ship_date"}

# Fields of an order row matched to a record: (link field, text field, DocType).
MATCH_FIELDS = (("style", "style_code", "Style"), ("team", "team_text", "Team"), ("color", "color_text", "Color"), ("size", "size_text", "Size"))
# Decisions only a user makes; they are kept when the rows are matched again.
USER_DECISIONS = ("Confirmed", "Rejected", "Left Unmatched")
# Decisions that link the rows to the record.
LINKING_DECISIONS = ("Linked by Rule", "Confirmed")

# Files larger than this are read in a background job so the page does not freeze.
BACKGROUND_FILE_SIZE = 2 * 1024 * 1024
MAX_UNMAPPED_ROWS = 2000

# Label shown in the Column Mapping table -> target key used by the extractor.
TARGET_BY_LABEL = {label: key for key, (label, _syns) in COLUMN_TARGETS.items()}
LABEL_BY_TARGET = {key: label for key, (label, _syns) in COLUMN_TARGETS.items()}

# An import in these statuses is not edited any more.
LOCKED_STATUSES = ("Approved", "Order Created", "Generating", "Completed")

# Imports in these statuses are history; a new import of the same file or PO is not a duplicate of them.
CLOSED_STATUSES = ("Cancelled",)


class CustomerOrderImport(Document):
	def validate(self):
		self.validate_not_locked()
		self.validate_file()
		self.set_material_status()
		self.total_qty = sum(cint(row.qty) for row in self.items)
		if self.plan_production and self.get("style_rows"):
			self.set_calculation_warnings(calculate(self))

	def on_update(self):
		self.record_learning()

	def validate_not_locked(self):
		"""An approved import is what will be made; it is changed only after Reopen."""
		before = self.get_doc_before_save()
		if before and is_locked(before) and not self.flags.status_change:
			frappe.throw(_("This import is {0}. Click Reopen to change it.").format(_(before.status)))

	# ------------------------------------------------------------------ validation and approval

	def run_checks(self):
		"""Every check of the import (see validation.py); sets the Checks table and returns the checks that
		stop the Customer Order (Critical)."""
		checks = validation.run_checks(self)
		self.set("checks", checks)
		return validation.blocking(checks)

	@frappe.whitelist()
	def validate_import(self):
		self.check_permission("write")
		had_errors = any(c.level in validation.BLOCKING for c in self.get("checks") or [])
		errors = self.run_checks()
		if self.status not in LOCKED_STATUSES:
			self.status = "Matched" if errors else "Validated"
		self.save()
		warnings = len([c for c in self.checks if c.level == validation.WARNING])
		audit(self, _("Validated: {0} critical, {1} warnings.").format(len(errors), warnings))
		if had_errors and not errors:
			audit(self, _("All critical checks are solved."))
		return {"errors": len(errors), "warnings": warnings}

	@frappe.whitelist()
	def accept_quantity_differences(self, reason):
		"""Accept that the quantities read differ from the file's own totals (QTY_* checks), with a reason.
		Only a user with the role set in Customer Order Import Settings (or a System Manager) can; it is
		recorded with the user and time, and holds only for the differences there are now: if the file is
		read again and they change, they stop the order again."""
		self.check_permission("write")
		if is_locked(self):
			frappe.throw(_("This import is {0}. Click Reopen to change it.").format(_(self.status)))
		role = frappe.db.get_single_value("Customer Order Import Settings", "mismatch_approver_role")
		roles = frappe.get_roles()
		if "System Manager" not in roles and not (role and role in roles):
			frappe.throw(
				_("Only a user with the role {0} can accept quantity differences.").format(role or "System Manager"),
				frappe.PermissionError,
			)
		reason = (reason or "").strip()
		if len(reason) < 10:
			frappe.throw(_("Write why the quantities may differ from the file's totals (at least 10 characters)."))
		issues = validation.read_issues(self)
		key = validation.mismatch_key(issues)
		if not key:
			frappe.throw(_("There are no quantity differences to accept."))
		self.accepted_mismatch_reason = reason[:1000]
		self.accepted_mismatch_key = key
		self.mismatch_accepted_by = frappe.session.user
		self.mismatch_accepted_on = frappe.utils.now_datetime()
		self.run_checks()
		self.save()
		audit(self, _("Quantity differences accepted: {0}").format(reason))
		return True



	@frappe.whitelist()
	def approve(self):
		self.check_permission("write")
		errors = self.run_checks()
		if errors:
			self.status = "Matched"
			self.save()
			frappe.msgprint(
				_("Fix these first:") + "<br>" + "<br>".join(frappe.utils.escape_html(e["message"]) for e in errors),
				title=_("Can't Approve"),
				indicator="red",
			)
			return False
		self.status = "Approved"
		self.approved_by = frappe.session.user
		self.approved_on = frappe.utils.now_datetime()
		self.flags.status_change = True
		self.save()
		return True

	@frappe.whitelist()
	def get_missing(self):
		"""Values of the file that are not in the Style, Color and Size lists, to create or link."""
		out = {}
		for doctype, field, text_field in (("Style", "style", "style_code"), ("Color", "color", "color_text"), ("Size", "size", "size_text")):
			values = []
			for row in self.items:
				text = row.get(text_field)
				if text and not row.get(field) and text not in values:
					values.append(text)
			if values:
				out[doctype] = values
		if "Style" in out:
			out["style_descriptions"] = {
				row.style_code: row.product_description for row in self.items if row.style_code in out["Style"]
			}
		return out

	@frappe.whitelist()
	def create_missing(self, entries, dress_category=None):
		"""entries: [{"doctype", "text", "link"}]. With a link the file's text is saved as an alias of that
		record, so the next file matches it at once; without one a new record is made with the file's text."""
		self.check_permission("write")
		if is_locked(self):
			frappe.throw(_("This import is {0}. Click Reopen to change it.").format(_(self.status)))
		entries = frappe.parse_json(entries) or []
		descriptions = (self.get_missing() or {}).get("style_descriptions") or {}
		made, linked = 0, 0
		for entry in entries:
			doctype, text, link = entry.get("doctype"), (entry.get("text") or "").strip(), entry.get("link")
			if doctype not in ("Style", "Color", "Size") or not text:
				continue
			if link:
				linked += save_alias(doctype, text, link, self.customer, "Confirmed in an Import", self.name, "Fix Missing")
				self.learning_event("Linked in Fix Missing", "Fix Missing", mapping_type=doctype, text=text, chosen=link,
					link_doctype=doctype, record_name=link)
				continue
			if frappe.db.exists(doctype, text):
				continue
			if doctype == "Size":
				frappe.get_doc({"doctype": "Size", "size_name": text}).insert()
			elif doctype == "Color":
				# ERPNext's Color needs a shade; grey until someone sets the real one.
				frappe.get_doc({"doctype": "Color", "name": text, "__newname": text, "color_name": text, "color": "#808080"}).insert()
			else:
				if not dress_category:
					frappe.throw(_("Select the Dress Category for the new styles."))
				frappe.get_doc(
					{
						"doctype": "Style",
						"style_code": text,
						"style_name": (descriptions.get(text) or text)[:140],
						"customer": self.customer,
						"dress_category": dress_category,
					}
				).insert()
			made += 1
		self._matching_profile = None  # the records and aliases just made are matched with
		self.match_only()
		self.save()
		frappe.msgprint(_("{0} made, {1} linked to existing records.").format(made, linked), indicator="green", alert=True)
		return {"made": made, "linked": linked}

	@frappe.whitelist()
	def cancel_import(self):
		"""Close an import that will not be used, e.g. a test or a file sent twice. Nothing is deleted."""
		self.check_permission("write")
		if self.customer_order:
			frappe.throw(_("Customer Order {0} is made from this import; it can't be cancelled.").format(self.customer_order))
		self.status = "Cancelled"
		self.flags.status_change = True
		self.save()

	@frappe.whitelist()
	def accept_suggestions(self):
		"""Use the best suggested Item for every fabric and accessory that has none. The user asks for this;
		the chosen Items are marked Confirmed and can still be changed."""
		self.check_permission("write")
		count = 0
		self._bulk_accepted = set()
		for row in self.materials:
			suggestions = json.loads(row.suggestions or "[]")
			if not row.item and suggestions:
				row.item = suggestions[0]["item_code"]
				row.match_status = "Confirmed"
				row.confidence = suggestions[0]["score"]
				count += 1
				# Accepted without a look at each one: used for this order, never learned as an alias.
				self._bulk_accepted.add(row.name)
				self.learning_event("Suggestions Accepted", "Accept Suggestions", mapping_type="Item", text=row.excel_description,
					suggested=row.item, chosen=row.item, link_doctype="Item", record_name=row.item,
					context={"material_type": row.material_type, "score": suggestions[0]["score"]})
		self.save()
		return count

	@frappe.whitelist()
	def reopen(self):
		self.check_permission("write")
		if self.status not in ("Approved", "Failed") or self.customer_order:
			frappe.throw(_("Only an approved import whose Customer Order is not made yet can be reopened."))
		self.status = "Validated"
		self.approved_by = None
		self.approved_on = None
		self.flags.status_change = True
		self.save()

	def set_calculation_warnings(self, new):
		"""Replace the style lines of the warnings with the ones of this calculation."""
		prefixes = tuple(_("Style {0}: ").format(row.style_code) for row in self.style_rows)
		kept = [w for w in (self.warnings or "").split("\n") if w and not w.startswith(prefixes)]
		self.warnings = "\n".join(dict.fromkeys(kept + new))

	def set_material_status(self):
		"""An item picked or changed by the user is Confirmed; a cleared one goes back to the suggestions."""
		before = self.get_doc_before_save()
		old = {row.name: row.item for row in before.materials} if before else {}
		bulk = getattr(self, "_bulk_accepted", None) or set()
		for row in self.materials:
			changed = row.name in old and old[row.name] != row.item
			if row.item and (changed or row.match_status not in ("Exact", "Alias", "Confirmed")):
				if changed and row.name not in bulk and not self.flags.from_reading:
					self.learning_event("Item Chosen", "Item Choice", mapping_type="Item", text=row.excel_description,
						suggested=old.get(row.name), chosen=row.item, link_doctype="Item", record_name=row.item,
						context={"material_type": row.material_type})
				row.match_status = "Confirmed"
			elif not row.item and row.match_status in ("Exact", "Alias", "Confirmed"):
				row.match_status = "Suggested" if json.loads(row.suggestions or "[]") else "Missing"

	def validate_file(self):
		if not self.import_file:
			return
		name = self.import_file.rsplit("/", 1)[-1]
		if not name.lower().endswith((".xlsx", ".xlsm", ".xls")):
			frappe.throw(_("Attach an Excel file (.xlsx or .xls)."))
		self.file_name = name

	# ------------------------------------------------------------------ reading the file

	def file_path(self):
		file_name = frappe.db.get_value("File", {"file_url": self.import_file}, "name", order_by="creation desc")
		if not file_name:
			frappe.throw(_("The attached file {0} could not be found.").format(self.import_file))
		path = frappe.get_doc("File", file_name).get_full_path()
		if not os.path.exists(path):
			frappe.throw(_("The attached file {0} is missing on the server.").format(self.import_file))
		return path

	def read_sheets(self):
		with open(self.file_path(), "rb") as f:
			content = f.read()
		self.file_hash = hashlib.sha256(content).hexdigest()
		try:
			return read_workbook(
				content,
				self.file_name or self.import_file,
				max_rows=cint(frappe.conf.get("customer_order_import_max_rows")) or None,
				max_cols=cint(frappe.conf.get("customer_order_import_max_columns")) or None,
			)
		except ExcelReadError as e:
			frappe.throw(str(e))

	def needs_background(self):
		return os.path.getsize(self.file_path()) > BACKGROUND_FILE_SIZE

	# ------------------------------------------------------------------ actions

	@frappe.whitelist()
	def analyze(self):
		"""Read the file: find each sheet's table, suggest the column mapping, pick up the order details
		written above the table, and extract the rows."""
		self.check_permission("write")
		if is_locked(self):
			frappe.throw(_("This import is {0}. Click Reopen to change it.").format(_(self.status)))
		if not self.import_file:
			frappe.throw(_("Attach the Excel file first."))
		self.flags.from_reading = True  # what changes now is read from the file, not corrected by a user
		sheets = self.read_sheets()
		if not sheets:
			frappe.throw(_("The file has no visible worksheets."))
		sizes = size_names(frappe.get_all("Size", pluck="name"))
		# Analyze looks at the file afresh: header rows set before in the Sheets tab are not used.
		sheets = [table for sheet in sheets for table in split_tables(sheet, sizes)]

		header_rows = {sheet["name"]: sheet["header_row"] for sheet in sheets}
		found_dates = self.set_document_fields(sheets, header_rows)
		template = self.get_template() or self.template_by_headers(sheets, header_rows)
		self.set_dates(found_dates, template)
		if template and cint(template.header_row) > 0:
			# The template's header row is that of each sheet's first table.
			header_rows.update({sheet["name"]: cint(template.header_row) - 1 for sheet in sheets if sheet["table"] == 1})
		skip = template_skip_sheets(template)

		self.set("sheets", [])
		self.set("mappings", [])
		saved = self.saved_mapping(template)
		known = known_values(self.customer)
		for sheet in sheets:
			header = header_rows[sheet["name"]]
			include = 1
			if sheet.get("hidden") or normalize(sheet["source_sheet"]) in skip:
				include = 0  # a sheet hidden in Excel is listed, not read, until Read is ticked
			elif is_summary_sheet(sheet["source_sheet"]) and len(sheets) > 1:
				include = 0
			self.append(
				"sheets",
				{
					"sheet_name": sheet["name"],
					"header_row": (header + 1) if header is not None else 0,
					"total_rows": len(sheet["rows"]),
					"merged_cells": sheet["merged"],
					"include": include,
				},
			)
			if header is None or header >= len(sheet["rows"]):
				continue
			sheet_saved = merge_saved(saved.get(""), saved.get(sheet["name"]))
			for col in detect_columns(sheet, header, sizes, sheet_saved, known):
				self.append(
					"mappings",
					{
						"sheet_name": sheet["name"],
						"column_letter": col["column"],
						"header": col["header"][:140],
						"sample_value": col["sample_value"],
						"target": LABEL_BY_TARGET.get(col["target"], ""),
						"size": col["size"],
						"confidence": col["confidence"],
						"source": col["source"],
					},
				)
		self.extract_rows(sheets)
		self.status = "Matched"
		self.save()
		audit(self, _("Analyzed: {0} rows, {1} pieces (file {2}).").format(len(self.items), self.total_qty, (self.file_hash or "")[:12]))
		return self.summary()

	@frappe.whitelist()
	def extract(self):
		"""Read the rows again with the header rows and column mapping as corrected by the user."""
		self.check_permission("write")
		if is_locked(self):
			frappe.throw(_("This import is {0}. Click Reopen to change it.").format(_(self.status)))
		if not self.sheets:
			frappe.throw(_("Click Analyze File first."))
		self.extract_rows(self.read_sheets())
		self.status = "Matched"
		self.save()
		return self.summary()

	@frappe.whitelist()
	def save_as_template(self, template_name=None):
		"""Keep this file's header rows and column mapping for the customer, so the next file is read
		without help. A column is saved by its header; where two columns share a header (e.g. 'PO Qty' and
		'Shipped' under one merged size) or there is none, it is saved by its column letter."""
		self.check_permission("write")
		if not self.mappings:
			frappe.throw(_("There is no column mapping to save."))
		template = self.get_template()
		known_before = learning.template_snapshot(template)
		if not template:
			name = (template_name or "").strip() or self.customer_name or self.customer
			if not name:
				frappe.throw(_("Enter a template name or select the Customer first."))
			template = frappe.new_doc("Customer Order Import Template")
			template.template_name = name
			template.customer = self.customer

		header_rows ={cint(row.header_row) for row in self.sheets if row.include and cint(row.header_row) > 0}
		if len(header_rows) == 1:
			template.header_row = header_rows.pop()
		skipped = [row.sheet_name for row in self.sheets if not row.include]
		if skipped:
			template.skip_sheets = "\n".join(skipped)

		# A layout repeated on every sheet is saved once, for all sheets.
		per_sheet = {}
		for row in self.mappings:
			per_sheet.setdefault(row.sheet_name, []).append((row.column_letter, row.header, row.target, row.size))
		layouts = {tuple(rows) for rows in per_sheet.values()}
		same_layout = len(layouts) == 1

		existing = {(r.sheet_name or "", r.column_letter or "", normalize(r.header)): r for r in template.columns}
		for sheet_name, rows in per_sheet.items():
			if same_layout and sheet_name != next(iter(per_sheet)):
				continue
			counts = {}
			for _letter, header, _t, _s in rows:
				counts[normalize(header)] = counts.get(normalize(header), 0) + 1
			for letter, header, target, size in rows:
				if not target:
					continue
				by_letter = not normalize(header) or counts[normalize(header)] > 1
				values = {
					"sheet_name": None if same_layout else sheet_name,
					"column_letter": letter if by_letter else None,
					"header": header or letter,
					"target": target,
					"size": size,
				}
				key = (values["sheet_name"] or "", values["column_letter"] or "", normalize(values["header"]))
				if key in existing:
					existing[key].update(values)
				else:
					template.append("columns", values)
		template.flags.from_learning = True  # its events are written here, with this import
		template.save()
		self.db_set("template", template.name)
		learning.record_template_changes(template, known_before, "Save as Template",
			self.name if not template.customer or template.customer == self.customer else None)
		frappe.msgprint(_("Column mapping saved in template {0}.").format(template.name), indicator="green", alert=True)
		return template.name

	def learn(self):
		"""Called when the Customer Order is made: keep what the user taught on this import, so the next
		file of this layout is read without help. Never stops the order; a failure is only logged.
		- the Styles, Teams, Colors, Sizes, Items and Customer the user matched by hand, as aliases;
		- the meaning of every column (as confirmed by making the order) and the sheets the user left
		  out, in the customer's template (made if there is none). The saved headers also let a later
		  file with no customer name in it be recognised by its layout."""
		frappe.db.savepoint("customer_order_import_learn")
		try:
			self.save_matches()
			if self.customer_text and self.customer and normalize(self.customer_text) != normalize(self.customer):
				save_alias("Customer", self.customer_text, self.customer, source="Saved When an Order Was Made", import_name=self.name,
					decision_source="Customer Order Made")
			included = {row.sheet_name for row in self.sheets if row.include}
			counts = {}
			for row in self.mappings:
				key = (row.sheet_name, normalize(row.header))
				counts[key] = counts.get(key, 0) + 1
			# A header used twice on a sheet (e.g. 'S' over 'PO Qty | Shipped') is left to detection.
			taught = [
				row
				for row in self.mappings
				if row.target and row.sheet_name in included and counts[(row.sheet_name, normalize(row.header))] == 1
			]
			skipped = [row.sheet_name for row in self.sheets if not row.include and not is_summary_sheet(row.sheet_name)]
			if not self.customer or not (taught or skipped):
				return
			template = self.get_template()
			known_before = learning.template_snapshot(template)
			if not template:
				template = frappe.new_doc("Customer Order Import Template")
				template.template_name = self.customer_name or self.customer
				if frappe.db.exists("Customer Order Import Template", template.template_name):
					template.template_name = f"{template.template_name} ({self.customer})"
				template.customer = self.customer
			if skipped:
				old = [l for l in (template.skip_sheets or "").splitlines() if l.strip()]
				template.skip_sheets = "\n".join(old + [s for s in skipped if s not in old])
			existing = {normalize(r.header): r for r in template.columns if not r.column_letter and not r.sheet_name}
			for row in taught:
				key = normalize(row.header)
				if not key:
					continue
				values = {"header": row.header, "target": row.target, "size": row.size}
				if key in existing:
					existing[key].update(values)
				else:
					template.append("columns", values)
			template.flags.ignore_permissions = True
			template.flags.from_learning = True  # its events are written here, with this import
			template.save()
			self.db_set("template", template.name)
			learning.record_template_changes(template, known_before, "Customer Order Made",
				self.name if not template.customer or template.customer == self.customer else None)
			if self.file_hash and self.extraction_key:
				# The template now holds what this import was read with: its own reading is not out of date.
				self.db_set("extraction_key", self.extraction_inputs_key(self.file_hash))
		except Exception:
			frappe.db.rollback(save_point="customer_order_import_learn")
			frappe.log_error(title=f"Customer Order Import {self.name}: learning failed")

	def template_by_headers(self, sheets, header_rows):
		"""A file with no customer found: the template whose saved headers are (nearly all) in this file's
		header rows, if one clearly fits best. Its customer is then used."""
		headers = set()
		for sheet in sheets:
			r = header_rows.get(sheet["name"])
			if r is not None and r < len(sheet["rows"]):
				headers |= {normalize(v) for v in sheet["rows"][r] if normalize(v)}
		if not headers:
			return None
		fits = []
		for name in frappe.get_all("Customer Order Import Template", filters={"disabled": 0}, pluck="name"):
			template = frappe.get_doc("Customer Order Import Template", name)
			saved = {normalize(r.header) for r in template.columns if not r.column_letter and normalize(r.header)}
			if len(saved) >= 3:
				share = len(saved & headers) / len(saved)
				if share >= 0.8:
					fits.append((share, template))
		fits.sort(key=lambda f: f[0], reverse=True)
		if not fits or (len(fits) > 1 and fits[1][0] == fits[0][0]):
			return None
		template = fits[0][1]
		self.template = template.name
		if not self.customer and template.customer:
			self.customer = template.customer
		return template

	# ------------------------------------------------------------------ helpers

	def get_template(self):
		"""The chosen template, else the customer's."""
		if not self.template and self.customer:
			self.template = frappe.db.get_value(
				"Customer Order Import Template", {"customer": self.customer, "disabled": 0}, "name", order_by="modified desc"
			)
		return frappe.get_doc("Customer Order Import Template", self.template) if self.template else None

	def saved_mapping(self, template):
		"""{sheet name or "": {"letters": {letter: (target, size)}, "headers": {header: (target, size)}}}."""
		out = {}
		for row in template.columns if template else []:
			target = TARGET_BY_LABEL.get(row.target)
			if not target:
				continue
			entry = out.setdefault(row.sheet_name or "", {"letters": {}, "headers": {}})
			if row.column_letter:
				entry["letters"][row.column_letter.strip().upper()] = (target, row.size or "")
			elif row.header:
				entry["headers"][normalize(row.header)] = (target, row.size or "")
		return out

	def set_document_fields(self, sheets, header_rows):
		"""Customer, PO and dates written above the table. A value already entered by the user is kept."""
		found = {}
		for sheet in sheets:
			fields, _used = find_document_fields(sheet, header_rows.get(sheet["name"]))
			for field, (value, cell) in fields.items():
				found.setdefault(field, (value, f"{sheet['name']}!{cell}"))
		if len(found) < 4:
			# Some files keep customer or delivery beside the table, e.g. 'CUSTOMER | CASUAL MALE' at its right.
			for sheet in sheets:
				fields, _used = find_document_fields(sheet, len(sheet["rows"]))
				for field, (value, cell) in fields.items():
					found.setdefault(field, (value, f"{sheet['name']}!{cell}"))

		if "customer" in found:
			self.customer_text = found["customer"][0][:140]
			if not self.customer:
				self.customer = find_customer(self.customer_text)
		if "customer_po_number" in found and not self.customer_po_number:
			self.customer_po_number = found["customer_po_number"][0][:140]
		dates = {field: found[field] for field in ("order_date", "ship_date") if field in found}
		self.set_dates(dates, self.get_template() if (self.template or self.customer) else None)
		return dates

	def set_dates(self, found, template=None):
		"""Order and ship date from the file, read as the customer's template says (Date Order). A date that
		is not clear (05/12/2026 with no Date Order) or not a date is left empty and named in the warnings
		(extract_rows names it again on every read while the field is empty)."""
		date_order = template.get("date_order") if template else None
		labels = {"order_date": "Order Date", "ship_date": "Ship Date"}
		problems = []
		for field, (value, cell) in found.items():
			if self.get(field):
				continue
			date, problem = interpret_date(value, date_order)
			if date:
				self.set(field, date)
			elif problem:
				problems.append(date_message(labels[field], cell, value, problem))
		if problems:
			self.warnings = "\n".join(dict.fromkeys([w for w in (self.warnings or "").split("\n") if w] + problems))

	def date_problems(self, sheets):
		"""Order or ship date in the file that could not be read, while the field is still empty."""
		found = {}
		# Where set_document_fields looks: above each table, then (for what is still missing) the whole sheet.
		for whole in (False, True):
			for sheet in sheets:
				fields, _used = find_document_fields(sheet, len(sheet["rows"]) if whole else sheet.get("header_row"))
				for field in ("order_date", "ship_date"):
					if field in fields:
						found.setdefault(field, (fields[field][0], f"{sheet['name']}!{fields[field][1]}"))
		template = self.get_template() if (self.template or self.customer) else None
		date_order = template.get("date_order") if template else None
		labels = {"order_date": "Order Date", "ship_date": "Ship Date"}
		out = []
		for field, (value, cell) in found.items():
			if self.get(field):
				continue
			_date, problem = interpret_date(value, date_order)
			if problem:
				out.append(date_message(labels[field], cell, value, problem))
		return out

	def tables_of(self, sheets, sizes):
		"""Each order table of each sheet (see split_tables). The first table of a sheet starts at the
		header row the user set in the Sheets tab, if any."""
		set_rows = {row.sheet_name: cint(row.header_row) - 1 for row in self.get("sheets") or [] if cint(row.header_row) > 0}
		out = []
		for sheet in sheets:
			if "table" in sheet:
				out.append(sheet)
				continue
			header = set_rows.get(sheet["name"])
			if header is not None and header >= len(sheet["rows"]):
				header = None
			out += split_tables(sheet, sizes, header)
		return out

	def extract_rows(self, sheets):
		self.flags.from_reading = True  # the rows are read from the file, not corrected by a user
		sheets = self.tables_of(sheets, size_names(frappe.get_all("Size", pluck="name")))
		by_name = {s["name"]: s for s in sheets}
		template = self.get_template() if (self.template or self.customer) else None
		read_hidden = cint(template.get("read_hidden_rows")) if template else 0
		mappings = {}
		for row in self.mappings:
			mappings.setdefault(row.sheet_name, []).append(row)

		items, materials, unmapped, warnings = [], [], [], []
		for sheet_row in self.sheets:
			sheet = by_name.get(sheet_row.sheet_name)
			if not sheet:
				warnings.append(_("Sheet {0} is no longer in the file.").format(sheet_row.sheet_name))
				continue
			if not sheet_row.include:
				if sheet.get("hidden"):
					warnings.append(
						_("Sheet {0} is hidden in Excel and is not read. Tick Read in the Sheets tab and click Read Again to read it.").format(
							sheet_row.sheet_name
						)
					)
				else:
					warnings.append(_("Sheet {0} is not read: Read is unticked in the Sheets tab.").format(sheet_row.sheet_name))
				continue
			header = cint(sheet_row.header_row) - 1
			if header >= len(sheet["rows"]):
				warnings.append(
					_("Sheet {0}: Header Row {1} is past the last row ({2}).").format(
						sheet["name"], sheet_row.header_row, len(sheet["rows"])
					)
				)
				continue
			if header < 0:
				warnings.append(
					_("Sheet {0}: no table found. Its values are listed under Unmapped Values; enter the Header Row to read it.").format(
						sheet["name"]
					)
				)
				unmapped += leftover_cells(sheet, len(sheet["rows"]), set(), _("No table found in sheet"))
				continue

			columns = [
				{
					"col_index": column_index(m.column_letter),
					"column": m.column_letter,
					"header": m.header,
					"target": TARGET_BY_LABEL.get(m.target or "", ""),
					"size": (m.size or m.header or "").strip(),
				}
				for m in mappings.get(sheet["name"], [])
			]
			if not columns:
				warnings.append(_("Sheet {0}: no column mapping. Click Analyze File again.").format(sheet["name"]))
				continue
			sheet_fields, sheet_used = find_sheet_fields(sheet, header)
			s_items, s_materials, s_unmapped, s_warnings = extract_sheet(
				sheet, header, columns, sheet_defaults(sheet_fields), read_hidden
			)
			items += s_items
			materials += s_materials
			unmapped += s_unmapped
			warnings += s_warnings

			doc_fields, used = find_document_fields(sheet, header)
			unmapped += self.differing_values(sheet["name"], doc_fields)
			used |= sheet_used
			used |= {(header, c) for c in range(len(sheet["rows"][header]))}
			unmapped += leftover_cells(sheet, header, used, _("Text above the table"))

		for row in items:
			# The code exactly as the file has it, before any team or color part is taken off (D10).
			row["original_style_code"] = row.get("style_code")
			row["normalized_style_code"] = normalize(row.get("style_code")) or None
		if not self.keep_style_codes:
			aliases = load_aliases(self.customer).get("Style", {})
			system_styles = {normalize(n): n for n in active_names("Style")}
			system_styles.update({k: v for k, v in aliases.items()})
			base_of = split_style_endings(items, system_styles)
			if base_of:
				for row in items + materials:
					if row.get("style_code") in base_of:
						row["style_code"] = base_of[row["style_code"]]
				for base in sorted(set(base_of.values())):
					codes = sorted(c for c, b in base_of.items() if b == base)
					warnings.append(
						_("Read as style {0}: {1}. The rest of each code is its team or color. Tick Keep Full Style Codes and click Read Again to keep the codes as they are.").format(
							base, ", ".join(codes[:6]) + (" ..." if len(codes) > 6 else "")
						)
					)

		for cells in repeated_rows(items).values():
			warnings.append(
				_("The same style, team, color and size is in {0} places ({1}). Untick Read for a sheet that repeats others, e.g. a total sheet.").format(
					len(cells), ", ".join(cells[:4]) + (" ..." if len(cells) > 4 else "")
				)
			)
			if len(warnings) > 50:
				break

		warnings += self.set_items(items)
		self.set_materials(materials)
		unmapped = collapse_repeats(unmapped)
		if len(unmapped) > MAX_UNMAPPED_ROWS:
			warnings.append(
				_("{0} unmapped values found; only the first {1} are listed.").format(len(unmapped), MAX_UNMAPPED_ROWS)
			)
			unmapped = unmapped[:MAX_UNMAPPED_ROWS]
		self.set("unmapped", [])
		for row in unmapped:
			self.append("unmapped", row)

		warnings += self.date_problems([sheet for sheet in sheets if sheet["name"] in {r.sheet_name for r in self.sheets if r.include}])
		if not items:
			warnings.append(_("No order rows were read. Check the Header Row and Column Mapping in the Sheets tab."))
		self.extraction_warnings = "\n".join(dict.fromkeys(warnings))
		issues = []
		for w in dict.fromkeys(warnings):
			issues.append(w.as_dict() if isinstance(w, Issue) else {"message": str(w), "code": "READ_NOTE", "level": "Warning"})
		for sheet in sheets:
			if sheet.get("totals_checked") and sheet.get("file_totals"):
				# Not a check: the file's own totals, for the Order Summary's quantity view.
				issues.append({"message": _("Totals stated in sheet {0}.").format(sheet["name"]), "code": "READ_FILE_TOTALS",
					"level": "Info", "sheet": sheet["name"], **sheet["file_totals"]})
			if sheet.get("totals_checked") == 0 and any(i.get("sheet") == sheet["name"] for i in items):
				issues.append({"message": _("Sheet {0} gives no total to check the quantities against.").format(sheet["name"]),
					"code": "READ_NO_FILE_TOTAL", "level": "Info", "sheet": sheet["name"]})
		self.read_issues = json.dumps(issues, default=str)
		if self.accepted_mismatch_reason and self.accepted_mismatch_key != validation.mismatch_key(issues):
			# The differences accepted are not the ones there are now: the acceptance no longer holds.
			audit(self, _("The quantity differences changed after they were accepted; they must be checked again."))
		self.extraction_key = self.extraction_inputs_key(self.file_hash)
		self.extracted_on = frappe.utils.now_datetime()
		self.match_only()

	def match_only(self):
		"""Match what was read: Styles, Teams, Colors, Sizes and Items. The file is not read here."""
		warnings = self.match_records()
		if self.plan_production:
			prepare_styles(self)
		else:
			for table in ("style_rows", "consumption", "requirements", "bom_preview"):
				self.set(table, [])
		warnings += self.duplicate_warnings()
		self.matched_on = frappe.utils.now_datetime()
		read = [w for w in (self.extraction_warnings or "").split("\n") if w]
		self.warnings = "\n".join(dict.fromkeys(read + warnings))

	# ------------------------------------------------------------------ Match Again without reading again (D16)

	def current_file_hash(self):
		with open(self.file_path(), "rb") as f:
			return hashlib.sha256(f.read()).hexdigest()

	def extraction_inputs(self, file_hash):
		"""What the rows read from the file depend on, in three parts: the file itself; the sheets, column
		mapping and template; and (when style codes are split) the Styles and Style aliases in the system."""
		layout = {
			"sheets": [(r.sheet_name, cint(r.header_row), cint(r.include)) for r in self.get("sheets") or []],
			"mappings": [(r.sheet_name, r.column_letter, r.target or "", r.size or "") for r in self.get("mappings") or []],
			"keep_style_codes": cint(self.keep_style_codes),
			"template": self.template or "",
			"template_modified": str(frappe.db.get_value("Customer Order Import Template", self.template, "modified") or "") if self.template else "",
		}
		styles = ""
		if not cint(self.keep_style_codes):
			styles = json.dumps(
				[
					frappe.db.sql("select count(*), max(modified) from `tabStyle`"),
					frappe.db.sql(
						"select count(*), max(modified) from `tabCustomer Order Import Alias` where alias_for = 'Style'"
					),
				],
				default=str,
			)
		return {
			"file": file_hash or "",
			"layout": hashlib.sha256(json.dumps(layout, sort_keys=True, default=str).encode()).hexdigest()[:16],
			"styles": hashlib.sha256(styles.encode()).hexdigest()[:16],
		}

	def extraction_inputs_key(self, file_hash):
		parts = self.extraction_inputs(file_hash)
		return "|".join(f"{k}:{parts[k]}" for k in ("file", "layout", "styles"))

	def read_again_reasons(self):
		"""Why the file must be read again before matching, or [] when what was read is still valid."""
		if not self.extraction_key:
			return [_("it was read before this import kept track of what it was read with")]
		saved = dict(part.split(":", 1) for part in self.extraction_key.split("|") if ":" in part)
		now = self.extraction_inputs(self.current_file_hash())
		reasons = []
		if saved.get("file") != now["file"]:
			reasons.append(_("the attached file is not the one that was read"))
		if saved.get("layout") != now["layout"]:
			reasons.append(_("the sheets, column mapping or template changed"))
		if saved.get("styles") != now["styles"]:
			reasons.append(_("Styles or Style aliases changed, and style codes with a team or color are read with them"))
		return reasons

	def set_items(self, items, lookups=None):
		"""Order rows of the file. Links the user set on a row before (same sheet, row and size) are kept."""
		warnings = []
		kept = {
			(row.sheet, cint(row.row_no), row.size_text or ""): {f: row.get(f) for f in ("style", "team", "color", "size")}
			for row in self.items
		}
		self.set("items", [])
		for row in items:
			links = kept.get((row["sheet"], cint(row["row_no"]), row.get("size_text") or ""), {})
			values = {**row, **links, "qty": cint(row["qty"])}
			# Short text fields hold 140 characters; a longer value in the file is cut, never refused.
			for field in ("style_code", "colorway", "team_text", "color_text", "size_text", "sheet", "source"):
				if isinstance(values.get(field), str):
					values[field] = values[field][:140]
			self.append("items", values)
			if flt(row["qty"]) != cint(row["qty"]):
				warnings.append(
					_("Sheet {0}, row {1}: Qty {2} is not a whole number and was cut to {3}.").format(
						row["sheet"], row["row_no"], row["qty"], cint(row["qty"])
					)
				)
		return warnings

	# ------------------------------------------------------------------ matching

	@frappe.whitelist()
	def match(self):
		"""Match the rows and materials again, e.g. after new Items, Teams or aliases were added. What was
		read from the file is used as it is; the file is read again only when it, the sheets, the column
		mapping, the template or (for style codes with a team or color) the Styles changed, and the user
		is told why."""
		self.check_permission("write")
		if is_locked(self):
			frappe.throw(_("This import is {0}. Click Reopen to change it.").format(_(self.status)))
		if not self.items and not self.materials:
			frappe.throw(_("Click Analyze File first."))
		reasons = self.read_again_reasons()
		if reasons:
			self.extract_rows(self.read_sheets())
			audit(self, _("Read again before matching, because {0}.").format(", ".join(reasons)))
			frappe.msgprint(
				_("The file was read again before matching, because {0}.").format(", ".join(reasons)),
				title=_("Read Again"),
				indicator="blue",
			)
		else:
			self.match_only()
		self.status = "Matched"
		self.save()
		return self.summary()

	def match_records(self):
		"""Link Style, Team, Color and Size of every row, and find the Item of every fabric and accessory.
		Each text of the file gets one line in Matches with the record, how sure the match is and why.
		Only Exact Match and High Confidence are linked without the user; the others wait for a decision.
		A decision the user made (Confirmed, Rejected, Left Unmatched) is kept when the rows are matched
		again. Close Items are kept as suggestions."""
		profile = self.matching_profile()
		aliases = load_aliases(self.customer)
		previous = {(m.match_for, normalize(m.text_in_file)): m for m in self.get("matches") or []}
		old_proposed = {key: m.proposed for key, m in previous.items()}
		order, counts, originals = [], {}, {}
		for row in self.items:
			for _field, text_field, doctype in MATCH_FIELDS:
				text = row.get(text_field)
				if not text:
					continue
				key = (doctype, normalize(text))
				if key not in counts:
					order.append((doctype, text))
				counts[key] = counts.get(key, 0) + 1
				if doctype == "Style" and row.get("original_style_code") and row.get("original_style_code") != text:
					originals.setdefault(key, set()).add(row.get("original_style_code"))

		matches = []
		for doctype, text in order:
			key = (doctype, normalize(text))
			result = match_text(
				text,
				profile["indexes"][doctype],
				profile["customer_aliases"].get(doctype),
				profile["general_aliases"].get(doctype),
				profile["affixes"] if doctype == "Style" else None,
				profile["owners"] if doctype == "Style" else None,
				self.customer,
			)
			values = {
				"match_for": doctype,
				"text_in_file": text[:140],
				"normalized_text": result["normalized"][:140],
				"rows": counts[key],
				"proposed": result["proposed"],
				"category": result["category"],
				"method": result["method"],
				"reason": result["reason"],
				"alternatives": ", ".join(f"{a['name']} ({a['method'].lower()})" for a in result["alternatives"]),
				"alias": profile["alias_names"].get((doctype, result["method"], result["normalized"])),
				"decision": "Linked by Rule" if result["auto"] else "Suggested" if result["proposed"] else "Not Found",
				"remember": 1,
				"decided_by": None,
				"decided_on": None,
			}
			if key in originals:
				values["reason"] = _("Read from {0} in the file (the rest of each code is the team or color). ").format(
					", ".join(sorted(originals[key])[:6])
				) + values["reason"]
			if doctype == "Team" and not result["proposed"]:
				values["reason"] = (
					_("No Team is named '{0}': a new Team is made with the Customer Order.").format(text)
					if self.create_missing_teams
					else _("No Team is named '{0}'. Link it, or tick Create Missing Teams.").format(text)
				)
			old = previous.get(key)
			if old and old.decision in USER_DECISIONS:
				# The user's decision stands; the system's view is shown beside it.
				kept_link = old.proposed if old.decision == "Confirmed" else values["proposed"]
				if old.decision == "Confirmed" and kept_link not in profile["indexes"][doctype]:
					values["reason"] = _("The record {0} confirmed before is gone or disabled. ").format(kept_link) + values["reason"]
				else:
					values.update(
						decision=old.decision,
						proposed=old.proposed if old.decision != "Left Unmatched" else values["proposed"],
						reason=old.reason,
						remember=old.remember,
						decided_by=old.decided_by,
						decided_on=old.decided_on,
						alias=old.alias,
					)
			matches.append(values)
		self.set("matches", matches)
		self.apply_matches(old_proposed)
		used = [v["alias"] for v in matches if v["alias"] and v["decision"] == "Linked by Rule"]

		threshold = cint(frappe.db.get_single_value("Customer Order Import Settings", "match_threshold")) or DEFAULT_THRESHOLD
		threshold = cint(frappe.db.get_single_value("Customer Order Import Settings", "match_threshold")) or DEFAULT_THRESHOLD
		candidates = {"Fabric": candidate_items("Fabric"), "Accessory": candidate_items("Accessory")}
		for row in self.materials:
			if row.item and row.match_status == "Confirmed":
				continue
			result = match_material(
				{
					"material_type": row.material_type,
					"excel_description": row.excel_description,
					"gsm_range": (flt(row.gsm), flt(row.gsm_to) or flt(row.gsm)) if row.gsm else None,
					"width": row.width,
					"composition": row.composition,
				},
				candidates[row.material_type],
				aliases.get("Item"),
				threshold,
			)
			row.match_status = result["status"]
			row.confidence = result["confidence"]
			row.item = result["item"]
			row.suggestions = json.dumps(result["suggestions"])
			if result["status"] == "Alias":
				key = normalize(row.excel_description)
				names = profile["alias_names"]
				used.append(names.get(("Item", "Customer alias", key)) or names.get(("Item", "General alias", key)))
		if self.name and not self.get("__islocal"):
			learning.note_usage(self.name, self.customer, used)
		return self.match_warnings()

	def apply_matches(self, old_proposed=None):
		"""Link every order row as its line in Matches says. A row the user linked by hand to another
		record (in the Items table) keeps that link."""
		old_proposed = old_proposed or {}
		by_key = {(m.match_for, normalize(m.text_in_file)): m for m in self.matches}
		names = self.matching_profile()["indexes"]
		default_color = (
			frappe.db.get_value("Customer Order Import Template", self.template, "default_color") if self.template else None
		)
		for row in self.items:
			for field, text_field, doctype in MATCH_FIELDS:
				text = row.get(text_field)
				current = row.get(field)
				m = by_key.get((doctype, normalize(text))) if text else None
				if not m:
					if not current or current not in names[doctype]:
						row.set(field, None)
					continue
				link = m.proposed if m.decision in LINKING_DECISIONS else None
				was = old_proposed.get((doctype, normalize(text)))
				if current and current in names[doctype] and current not in (m.proposed, was):
					continue  # linked by hand to another record on this row
				row.set(field, link)
			if not row.color and not row.color_text and default_color:
				row.color = default_color

	def matching_profile(self):
		"""What this import is matched with, read once and kept for the request: the records of each
		DocType, this customer's approved aliases apart from the general ones, the customer's style code
		prefixes and suffixes (template) and the Styles that belong to one customer."""
		cached = getattr(self, "_matching_profile", None)
		if cached is not None:
			return cached
		customer_aliases, general_aliases, alias_names = load_alias_sets(self.customer)
		template = self.get_template() if (self.template or self.customer) else None
		affixes = [l.strip() for l in ((template.get("style_code_affixes") if template else None) or "").splitlines() if l.strip()]
		owners = {}
		if frappe.get_meta("Style").has_field("customer"):
			owners = {r.name: r.customer for r in frappe.get_all("Style", filters={"customer": ["is", "set"]}, fields=["name", "customer"])}
		self._matching_profile = {
			"indexes": {doctype: NameIndex(active_names(doctype)) for doctype in ("Style", "Team", "Color", "Size")},
			"customer_aliases": customer_aliases,
			"general_aliases": general_aliases,
			"alias_names": alias_names,
			"affixes": affixes,
			"owners": owners,
		}
		return self._matching_profile

	@frappe.whitelist()
	def decide_matches(self, names, decision, link=None):
		"""The user's decision on lines of Matches: Confirmed (the proposed record, or `link` when the user
		chose another), Rejected, or Left Unmatched. A confirmed line with Remember ticked is saved as this
		customer's approved alias, unless an approved alias already links the text elsewhere: that is
		reported, never overwritten. Nothing is learned from a rejected or unconfirmed match."""
		self.check_permission("write")
		if is_locked(self):
			frappe.throw(_("This import is {0}. Click Reopen to change it.").format(_(self.status)))
		names = frappe.parse_json(names) if isinstance(names, str) else names
		if decision not in USER_DECISIONS:
			frappe.throw(_("Unknown decision."))
		lines = [m for m in self.matches if m.name in set(names or [])]
		if not lines:
			frappe.throw(_("Select the lines in Matches first."))
		if link and len({m.match_for for m in lines}) > 1:
			frappe.throw(_("Choose a record for lines of one kind at a time (Style, Team, Color or Size)."))
		user, now = frappe.session.user, frappe.utils.now_datetime()
		old_proposed = {(m.match_for, normalize(m.text_in_file)): m.proposed for m in self.matches}
		notes = []
		for m in lines:
			suggestion = m.proposed
			if decision == "Confirmed":
				target = link or m.proposed
				if not target:
					frappe.throw(_("{0} '{1}' has no record to confirm. Choose a record.").format(_(m.match_for), m.text_in_file))
				if not frappe.db.exists(m.match_for, target):
					frappe.throw(_("{0} {1} does not exist.").format(_(m.match_for), target))
				if target not in self.matching_profile()["indexes"][m.match_for]:
					frappe.throw(_("{0} {1} is disabled.").format(_(m.match_for), target))
				was = m.proposed
				m.proposed = target
				m.reason = (
					_("{0}: chosen by {1}.").format(target, user)
					+ (" " + _("The system had proposed {0} ({1}).").format(was, _(m.category)) if was and was != target else "")
					if link and link != was
					else _("{0}: confirmed by {1}. {2}").format(target, user, m.reason or "")
				)[:1000]
				if cint(m.remember) and self.customer and normalize(m.text_in_file) != normalize(target):
					result, alias_name, other = remember_alias(
						m.match_for, m.text_in_file, target, self.customer, "Confirmed in an Import", self.name, "Import Review"
					)
					if result == "conflict":
						note = _("'{0}' was not saved as an alias: the approved alias {1} links it to {2}. Disable or correct that alias first.").format(
							m.text_in_file, alias_name, other
						)
						notes.append(note)
						m.reason = (m.reason + " " + note)[:1000]
					elif alias_name:
						m.alias = alias_name
			m.decision = decision
			m.decided_by = user
			m.decided_on = now
			if decision == "Confirmed":
				event = "Alternative Chosen" if suggestion and m.proposed != suggestion else "Match Confirmed"
				event = "Alternative Chosen" if not suggestion else event
			else:
				event = "Match Rejected" if decision == "Rejected" else "Left Unmatched"
			self.learning_event(event, "Import Review", mapping_type=m.match_for, text=m.text_in_file, suggested=suggestion,
				chosen=m.proposed if decision == "Confirmed" else None, link_doctype=m.match_for,
				record_name=m.proposed if decision == "Confirmed" else None, alias=m.alias if decision == "Confirmed" else None,
				context={"category": m.category, "method": m.method, "rows": m.rows})
		self.apply_matches(old_proposed)
		self.match_only()
		self.save()
		if notes:
			frappe.msgprint("<br>".join(notes), title=_("Not Saved as Alias"), indicator="orange")
		return {"decided": len(lines), "notes": notes}

	def match_warnings(self):
		warnings = []
		for field, text_field, label in (
			("style", "style_code", _("Styles")),
			("color", "color_text", _("Colors")),
			("size", "size_text", _("Sizes")),
		):
			missing = sorted({row.get(text_field) or _("(empty)") for row in self.items if not row.get(field)})
			if missing:
				warnings.append(
					_("{0} not found ({1}): {2}. Click Fix Missing to create or link them.").format(
						label, len(missing), ", ".join(missing[:10]) + (" ..." if len(missing) > 10 else "")
					)
				)
		teams = sorted({row.team_text for row in self.items if row.team_text and not row.team})
		if teams:
			warnings.append(_("{0} new Teams will be made with the Customer Order.").format(len(teams)))
		review = [row for row in self.materials if row.match_status in ("Suggested", "Ambiguous", "Missing")]
		if review and self.plan_production:
			warnings.append(
				_("{0} fabrics and accessories need an Item. Select them in the Materials tab and click Choose Item.").format(
					len(review)
				)
			)
		return warnings

	@frappe.whitelist()
	def remember_matches(self):
		"""Save the matches the user chose as aliases, so the same text in the next file is matched at once."""
		self.check_permission("write")
		made = self.save_matches()
		frappe.msgprint(_("{0} matches saved for the next files.").format(made), indicator="green", alert=True)
		return made

	def save_matches(self):
		"""Aliases from what the user confirmed: Items of fabrics and accessories marked Confirmed, and
		lines of Matches the user confirmed with Remember ticked (normally saved when confirmed). A link
		made by a rule, a suggestion nobody confirmed and a rejected match are never saved."""
		made = 0
		accepted_in_bulk = self.accepted_in_bulk()
		for row in self.materials:
			if row.item and row.match_status == "Confirmed":
				if (normalize(row.excel_description), row.item) in accepted_in_bulk:
					continue  # accepted with Accept Suggestions, without a look: not learned
				made += save_alias("Item", row.excel_description, row.item, self.customer, "Confirmed in an Import", self.name, "Item Choice")
		for m in self.get("matches") or []:
			if m.decision == "Confirmed" and cint(m.remember) and m.proposed and normalize(m.text_in_file) != normalize(m.proposed):
				result, alias_name, _other = remember_alias(m.match_for, m.text_in_file, m.proposed, self.customer,
					"Confirmed in an Import", self.name, "Import Review")
				if result == "saved":
					made += 1
					m.alias = alias_name
		return made

	def accepted_in_bulk(self):
		"""{(normalized text, item)} of fabrics and accessories whose Item came from Accept Suggestions and
		that no user chose one by one afterwards."""
		if not self.name:
			return set()
		events = frappe.get_all(
			"Customer Order Import Learning Event",
			filters={"customer_order_import": self.name, "event_type": ["in", ["Suggestions Accepted", "Item Chosen"]]},
			fields=["event_type", "normalized_text", "chosen", "creation"],
			order_by="creation asc",
		)
		out = set()
		for e in events or []:
			key = (e.normalized_text, e.chosen)
			if e.event_type == "Suggestions Accepted":
				out.add(key)
			else:
				out.discard(key)
		pending = getattr(self, "_learning_events", None) or []
		for event_type, _source, values in pending:
			key = (normalize(values.get("text")), values.get("chosen"))
			if event_type == "Suggestions Accepted":
				out.add(key)
			elif event_type == "Item Chosen":
				out.discard(key)
		return out

	# ------------------------------------------------------------------ learning events

	def learning_event(self, event_type, source, **values):
		"""Keep a learning event of this import; it is written when the import is saved (on_update), with
		the customer as the database has it."""
		if not hasattr(self, "_learning_events") or self._learning_events is None:
			self._learning_events = []
		self._learning_events.append((event_type, source, values))

	def record_learning(self):
		"""Write the learning events kept during this request, and the corrections a user made by hand to
		the order details and the rows (a value read from the file changed, or a row linked by hand to another
		record than its line in Matches says). Corrections are Recorded Only: one row's correction is not a
		rule for the next file."""
		if not self.flags.from_reading:
			self.collect_corrections()
		pending, self._learning_events = getattr(self, "_learning_events", None) or [], []
		for event_type, source, values in pending:
			learning.record(event_type, source, customer=self.customer, import_name=self.name, **values)

	def collect_corrections(self):
		before = self.get_doc_before_save()
		if not before:
			return
		for field, label, mapping_type, event in (
			("customer", "Customer", "Customer", "Value Corrected"),
			("customer_po_number", "Customer's PO No", "Order Details", "Value Corrected"),
			("order_date", "Order Date", "Date Format", "Date Corrected"),
			("ship_date", "Ship Date", "Date Format", "Date Corrected"),
		):
			old, new = before.get(field), self.get(field)
			if str(old or "") == str(new or "") or not new:
				continue
			self.learning_event(event, "Order Details", mapping_type=mapping_type, text=label, suggested=str(old) if old else None,
				chosen=str(new), key=(self.name, field, str(old or ""), str(new)),
				context={"field": field, "read_from_file": self.customer_text if field == "customer" else None})
		old_rows = {row.name: row for row in before.get("items") or []}
		lines = {(m.match_for, normalize(m.text_in_file)): m for m in self.get("matches") or []}
		for row in self.get("items") or []:
			old = old_rows.get(row.name)
			if not old:
				continue
			for field, text_field, doctype in MATCH_FIELDS:
				place = {"row": row.get("idx"), "sheet": row.get("sheet"), "file_row": row.get("row_no")}
				if (old.get(text_field) or "") != (row.get(text_field) or "") and row.get(text_field):
					self.learning_event("Value Corrected", "Import Items", mapping_type=doctype, text=row.get(text_field),
						suggested=old.get(text_field), chosen=row.get(text_field),
						key=(self.name, row.name, text_field, old.get(text_field), row.get(text_field)), context=place)
				link = row.get(field)
				if not link or link == old.get(field):
					continue
				line = lines.get((doctype, normalize(row.get(text_field)))) if row.get(text_field) else None
				if line and line.decision in LINKING_DECISIONS and line.proposed == link:
					continue  # linked as Matches says, not by hand
				self.learning_event("Value Corrected", "Import Items", mapping_type=doctype, text=row.get(text_field) or "",
					suggested=old.get(field), chosen=link, link_doctype=doctype, record_name=link,
					key=(self.name, row.name, field, old.get(field), link), context=place)

	def set_materials(self, materials):
		"""Keep the item already chosen for a material when the file is read again."""
		chosen = {
			(m.material_type, m.style_code or "", normalize(m.excel_description)): (m.item, m.match_status, m.confidence)
			for m in self.materials
			if m.item
		}
		self.set("materials", [])
		seen = set()
		for row in materials:
			key = (row["material_type"], row.get("style_code") or "", normalize(row["excel_description"]))
			# The same fabric written on every sheet of the order is one material.
			same = key + (row.get("gsm"), normalize(row.get("width")), normalize(row.get("composition")), normalize(row.get("color_text")) if row["material_type"] == "Accessory" else "")
			if same in seen:
				continue
			seen.add(same)
			item, status, confidence = chosen.get(key, (None, None, None))
			self.append(
				"materials",
				{
					**row,
					"excel_description": row["excel_description"][:1000],
					**{
						f: row[f][:140]
						for f in ("style_code", "color_text", "width", "composition", "uom", "source")
						if isinstance(row.get(f), str)
					},
					"item": item,
					"match_status": status,
					"confidence": confidence,
				},
			)

	def differing_values(self, sheet_name, fields):
		"""A sheet whose own PO, customer or date differs from the order's (e.g. sub-PO 40309-3) is listed,
		so the value is not lost."""
		out = []
		labels = {
			"customer": _("Customer"),
			"customer_po_number": _("Customer PO Number"),
			"order_date": _("Order Date"),
			"ship_date": _("Ship Date"),
		}
		for field, (value, cell) in fields.items():
			current = self.customer_text if field == "customer" else self.get(field)
			if current is None or str(value).strip() == str(current).strip():
				continue
			if field in ("order_date", "ship_date"):
				date, _problem = interpret_date(value, (self.get_template() or {}).get("date_order") if self.template else None)
				if date and date == getdate(current):
					continue
			out.append(
				{
					"sheet": sheet_name,
					"cell": cell,
					"header": labels[field],
					"cell_value": str(value)[:140],
					"reason": _("Differs from the order's {0} ({1})").format(labels[field], current),
				}
			)
		return out

	def duplicate_warnings(self):
		"""Same file or same customer PO imported before, or already made as a Customer Order (looked up now;
		Validate and Generate look again)."""
		warnings = []
		orders = validation.find_existing_orders(self.customer, self.customer_po_number)
		self.existing_customer_order = orders[0].name if orders else None
		for order in orders:
			warnings.append(_("Customer Order {0} already exists for PO {1}.").format(order.name, self.customer_po_number))
		others = validation.find_other_imports(self)
		self.duplicate_of = others[0][0] if others else None
		for name, how in others:
			warnings.append(
				_("This file was already imported in {0}.").format(name)
				if how == "file"
				else _("PO {0} is also being imported in {1}.").format(self.customer_po_number, name)
			)
		return warnings

	def summary(self):
		return {
			"items": len(self.items),
			"qty": self.total_qty,
			"styles": len({row.style_code for row in self.items if row.style_code}),
			"materials": len(self.materials),
			"unmapped": len(self.unmapped),
			"warnings": [w for w in (self.warnings or "").split("\n") if w],
			"missing": sum(1 for row in self.get("style_rows") or [] if row.missing),
		}


@frappe.whitelist()
def prepare_for_approval(po):
	"""Admin helper, run from bench: bring the latest open import of a PO to the point of approval.
	Older imports of the same PO that made no Customer Order are cancelled (not deleted), the file is read
	and matched again, the best suggestion is used for fabrics and accessories without an Item, and the
	import is validated. Nothing is approved or generated; the result is returned for review."""
	open_imports = frappe.get_all(
		"Customer Order Import",
		filters={"customer_po_number": po, "status": ["not in", ["Cancelled", "Order Created", "Completed"]]},
		fields=["name", "customer_order"],
		order_by="creation desc",
	)
	if not open_imports:
		frappe.throw(_("No open import for PO {0}.").format(po))
	latest = open_imports[0].name
	cancelled = []
	for row in open_imports[1:]:
		if not row.customer_order:
			frappe.get_doc("Customer Order Import", row.name).cancel_import()
			cancelled.append(row.name)

	doc = frappe.get_doc("Customer Order Import", latest)
	if is_locked(doc):
		frappe.throw(_("{0} is {1}; nothing to prepare.").format(latest, doc.status))
	doc.match()
	accepted = doc.accept_suggestions()
	result = doc.validate_import()
	frappe.db.commit()
	return {
		"import": latest,
		"status": doc.status,
		"cancelled": cancelled,
		"items": len(doc.items),
		"qty": doc.total_qty,
		"styles": [
			{
				"style": r.style_code,
				"status": r.style_status,
				"copy_from_style": r.copy_from_style,
				"dress_category": r.dress_category,
				"source": r.source,
				"planned_qty": r.planned_qty,
				"cost_per_piece": r.cost_per_piece,
			}
			for r in doc.style_rows
		],
		"consumption": [{"style": c.style_code, "marker": c.marker, "fabric": c.fabric, "consumption": c.consumption, "uom": c.uom} for c in doc.consumption],
		"materials": [{"file": m.excel_description, "item": m.item, "status": m.match_status, "score": m.confidence} for m in doc.materials],
		"suggestions_used": accepted,
		"errors": [c.message for c in doc.checks if c.level in validation.BLOCKING],
		"warnings": [c.message for c in doc.checks if c.level == "Warning"],
	}


def audit(imp, text):
	"""A line in the import's timeline: who, when and what (Comment, as Frappe keeps them)."""
	if not imp.name or not hasattr(imp, "add_comment"):
		return
	imp.add_comment("Info", text[:1000])


def date_message(label, cell, value, problem):
	"""A date the file gives that was not read: Must fix while the field is empty; 'TBA' (no date yet in
	the file) is only a warning, as the order may have no date yet."""
	text = _("{0} in {1}: {2}").format(_(label), cell, problem)
	if is_no_date(value):
		return Issue(text, "DATE_NOT_GIVEN", "Warning", source_value=str(value))
	return must_fix(text, label, code="DATE_NOT_CLEAR", source_value=str(value), cell=cell,
		action=_("Enter the {0}; set Date Order in the customer's template for the next file.").format(_(label)))


def is_locked(doc):
	"""Approved and later, or a failed generation of an approved import."""
	return doc.status in LOCKED_STATUSES or (doc.status == "Failed" and bool(doc.approved_by))


def collapse_repeats(rows):
	"""The same text in the same cell of many sheets (a company heading, a printed note) is listed once."""
	groups = {}
	for row in rows:
		groups.setdefault((row["cell"], row["cell_value"], row["reason"]), []).append(row)
	out = []
	for same in groups.values():
		row = dict(same[0])
		if len(same) > 1:
			row["sheet"] = _("{0} and {1} more").format(row["sheet"], len(same) - 1)[:140]
		out.append(row)
	return out


def template_skip_sheets(template):
	if not template or not template.skip_sheets:
		return set()
	return {normalize(line) for line in template.skip_sheets.splitlines() if line.strip()}


def merge_saved(general, specific):
	"""Template columns for every sheet, overridden by the ones for this sheet."""
	out = {"letters": {}, "headers": {}}
	for part in (general, specific):
		for key in ("letters", "headers"):
			out[key].update((part or {}).get(key) or {})
	return out


def known_values(customer=None):
	"""{column target: normalized names} of what is already in the system, used to name a column from
	its values when its header is unclear."""
	aliases = load_aliases(customer)
	out = {}
	for target, doctype in (("style_code", "Style"), ("color", "Color"), ("team", "Team")):
		names = set(active_names(doctype))
		if doctype == "Team" and frappe.get_meta("Team").has_field("team_name"):
			names |= set(frappe.get_all("Team", pluck="team_name"))
		out[target] = {normalize(n) for n in names if normalize(n)} | set(aliases.get(doctype, {}))
	return out


def active_names(doctype):
	filters = {"disabled": 0} if frappe.get_meta(doctype).has_field("disabled") else {}
	return frappe.get_all(doctype, filters=filters, pluck="name")


def alias_filters(extra=None):
	filters = dict(extra or {})
	if frappe.get_meta("Customer Order Import Alias").has_field("status"):
		filters["status"] = "Approved"  # a Disabled alias is never used
	return filters


def load_aliases(customer=None):
	"""{alias_for: {normalized text: link}} of approved aliases; an alias for this customer wins over a
	general one. Another customer's aliases are never read."""
	customer_aliases, general_aliases, _names = load_alias_sets(customer)
	out = {}
	for part in (general_aliases, customer_aliases):
		for alias_for, values in part.items():
			out.setdefault(alias_for, {}).update(values)
	return out


def load_alias_sets(customer=None):
	"""(this customer's aliases, general aliases, {(alias_for, method, normalized text): alias name}),
	approved ones only, read in one query; see learning.approved_mappings."""
	return learning.approved_mappings(customer)


DECISION_SOURCES = {"Confirmed in an Import": "Import Review", "Saved When an Order Was Made": "Customer Order Made"}


def remember_alias(alias_for, text, link, customer=None, source="Entered by Hand", import_name=None, decision_source=None):
	"""Save an approved alias from a user's decision. Returns (result, alias name, link it already has):
	result is "saved", "exists" (the same link is already approved: one more confirmation is counted, once
	per import) or "conflict" (an approved alias links the text to another record; it is left as it is and
	the disagreement is recorded). The mapping is locked while it is checked and saved, so two users can't
	save two aliases for one text at once."""
	key = normalize(text)
	if not key:
		return "exists", None, None
	decision_source = decision_source or DECISION_SOURCES.get(source, "Import Review")
	learning.lock_mapping(alias_for, customer, text)
	existing = frappe.db.get_value(
		"Customer Order Import Alias",
		alias_filters({"alias_for": alias_for, "normalized_text": key, "customer": customer or ("is", "not set")}),
		["name", "link_name"],
		as_dict=True,
	)
	if existing:
		if existing.link_name == link:
			learning.confirmed_again(existing.name, alias_for, text, link, customer, import_name, decision_source)
			return "exists", existing.name, existing.link_name
		learning.mapping_conflict(existing.name, existing.link_name, alias_for, text, link, customer, import_name, decision_source)
		return "conflict", existing.name, existing.link_name
	values = {"doctype": "Customer Order Import Alias", "alias_for": alias_for, "text_in_file": text[:140], "link_name": link, "customer": customer}
	if frappe.get_meta("Customer Order Import Alias").has_field("status"):
		values.update(
			status="Approved",
			source=source,
			confirmed_by=frappe.session.user,
			confirmed_on=frappe.utils.now_datetime(),
			source_import=import_name,
		)
	if learning.has_learning_fields():
		values.update(times_confirmed=1)
	doc = frappe.get_doc(values)
	doc.flags.ignore_permissions = True  # the user's right to the import is checked by the caller
	doc.flags.from_learning = True
	doc.insert()
	learning.mapping_learned(doc.name, alias_for, text, link, customer, import_name, decision_source)
	return "saved", doc.name, link


def save_alias(alias_for, text, link, customer=None, source="Entered by Hand", import_name=None, decision_source=None):
	"""remember_alias, returning 1 when a new alias was saved."""
	return 1 if remember_alias(alias_for, text, link, customer, source, import_name, decision_source)[0] == "saved" else 0


DEFAULT_GROUPS = {"Fabric": ["Fabric"], "Accessory": ["Accessories", "Packing Material"]}


@frappe.whitelist()
def match_item_groups(material_type):
	"""Item Groups (with their sub-groups) a fabric or accessory is matched in, from Customer Order Import Settings."""
	field = "fabric_item_groups" if material_type == "Fabric" else "accessory_item_groups"
	groups = frappe.get_all(
		"Customer Order Import Item Group",
		filters={"parent": "Customer Order Import Settings", "parentfield": field},
		pluck="item_group",
	) or [g for g in DEFAULT_GROUPS.get(material_type, []) if frappe.db.exists("Item Group", g)]
	out = []
	for group in groups:
		out.append(group)
		out += frappe.db.get_descendants("Item Group", group) or []
	return list(dict.fromkeys(out))


def candidate_items(material_type):
	groups = match_item_groups(material_type)
	if not groups:
		return []
	meta = frappe.get_meta("Item")
	fields = ["name as item_code", "item_name", "description", "stock_uom"]
	fields += [f for f in ("gsm", "fabric_width", "composition") if meta.has_field(f)]
	items = frappe.get_all(
		"Item", filters={"disabled": 0, "has_variants": 0, "item_group": ["in", groups]}, fields=fields
	)
	for item in items:
		item["description"] = frappe.utils.strip_html(item.get("description") or "")[:300]
	return items


def column_index(letters):
	"""A -> 0, Z -> 25, AA -> 26."""
	index = 0
	for ch in (letters or "A").upper():
		index = index * 26 + ord(ch) - 64
	return index - 1


def find_customer(text):
	"""Customer whose ID or name is the text, ignoring case. Close names are left for the user to choose."""
	if not text:
		return None
	name = frappe.db.get_value("Customer", text, "name") or frappe.db.get_value("Customer", {"customer_name": text}, "name")
	if name:
		return name
	key = normalize(text)
	learned = load_aliases().get("Customer", {}).get(key)
	if learned and frappe.db.exists("Customer", learned):
		return learned
	customers = frappe.get_all("Customer", filters={"disabled": 0}, fields=["name", "customer_name"])
	for row in customers:
		if normalize(row.customer_name) == key or normalize(row.name) == key:
			return row.name
	# 'KAPPA' for 'Kappa Australia': used only when exactly one customer starts with it.
	starts = [row.name for row in customers if key and normalize(row.customer_name).startswith(key + " ")]
	return starts[0] if len(starts) == 1 else None


@frappe.whitelist()
def run_action(name, action):
	"""Analyze or extract; a large file is read in a background job."""
	if action not in ("analyze", "extract", "match"):
		frappe.throw(_("Unknown action."))
	doc = frappe.get_doc("Customer Order Import", name)
	doc.check_permission("write")
	if not doc.needs_background() or (action == "match" and not doc.read_again_reasons()):
		# Match Again without reading the file is quick, whatever the file's size.
		return {"done": 1, "summary": getattr(doc, action)()}

	key = "customer_order_import:" + name
	if frappe.cache().get_value(key):
		frappe.throw(_("{0} is already being read. Please wait.").format(name))
	frappe.cache().set_value(key, action, expires_in_sec=1800)
	frappe.enqueue(
		"nexo_production.nexo_production.doctype.customer_order_import.customer_order_import.run_action_job",
		queue="long",
		timeout=1800,
		enqueue_after_commit=True,
		name=name,
		action=action,
	)
	return {"done": 0, "message": _("The file is large, so it is being read in the background. This page refreshes when it is done.")}


@frappe.whitelist()
def set_sheets(name, included):
	"""Choose the sheets (tables) read for the order, then read the file again with that choice. The header
	rows and column mapping of each sheet are kept; only Include changes."""
	doc = frappe.get_doc("Customer Order Import", name)
	doc.check_permission("write")
	if is_locked(doc):
		frappe.throw(_("This import is {0}. Click Reopen to change it.").format(_(doc.status)))
	included = set(json.loads(included) if isinstance(included, str) else included or [])
	known = {row.sheet_name for row in doc.sheets}
	unknown = included - known
	if unknown:
		frappe.throw(_("Sheet {0} is not in this file.").format(", ".join(sorted(unknown))))
	if not included:
		frappe.throw(_("Choose at least one sheet."))
	changed = [row.sheet_name for row in doc.sheets if cint(row.include) != (row.sheet_name in included)]
	before = sorted(row.sheet_name for row in doc.sheets if cint(row.include))
	for row in doc.sheets:
		row.include = 1 if row.sheet_name in included else 0
	if not changed:
		return {"changed": 0}
	# Recorded only: the sheets left out are learned in the customer's template when the order is made.
	doc.learning_event("Sheets Chosen", "Sheet Choice", mapping_type="Worksheet", text=", ".join(sorted(included))[:140],
		suggested=", ".join(before)[:140], chosen=", ".join(sorted(included))[:140],
		context={"included": sorted(included), "left_out": sorted(known - included)})
	doc.save()
	return {"changed": len(changed), **run_action(name, "extract")}


@frappe.whitelist()
def reading_state(name):
	"""Whether the file of this import is being read in the background now (for the form, which also
	listens for the realtime event; this works where realtime is not running)."""
	frappe.get_doc("Customer Order Import", name).check_permission("read")
	action = frappe.cache().get_value("customer_order_import:" + name)
	return {"reading": 1 if action else 0, "action": action,
		"status": frappe.db.get_value("Customer Order Import", name, "status")}


def run_action_job(name, action):
	key = "customer_order_import:" + name
	try:
		summary = getattr(frappe.get_doc("Customer Order Import", name), action)()
		frappe.db.commit()
		frappe.publish_realtime("customer_order_import", {"name": name, "ok": 1, "summary": summary}, user=frappe.session.user)
	except Exception as e:
		frappe.db.rollback()
		frappe.log_error(title="Customer Order Import failed: " + name)
		frappe.db.set_value(
			"Customer Order Import", name, {"status": "Failed", "error_log": frappe.get_traceback()[-5000:]}
		)
		frappe.db.commit()
		frappe.publish_realtime(
			"customer_order_import",
			{"name": name, "ok": 0, "message": frappe.utils.strip_html(str(e))},
			user=frappe.session.user,
		)
	finally:
		frappe.cache().delete_value(key)
