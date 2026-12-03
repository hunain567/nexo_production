import hashlib
import os

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt, getdate

from .excel_reader import ExcelReadError, read_workbook
from .extractor import (
	COLUMN_TARGETS,
	detect_columns,
	extract_sheet,
	find_document_fields,
	find_header_row,
	leftover_cells,
	normalize,
	size_names,
)

# Files larger than this are read in a background job so the page does not freeze.
BACKGROUND_FILE_SIZE = 2 * 1024 * 1024
MAX_UNMAPPED_ROWS = 2000

# Label shown in the Column Mapping table -> target key used by the extractor.
TARGET_BY_LABEL = {label: key for key, (label, _syns) in COLUMN_TARGETS.items()}
LABEL_BY_TARGET = {key: label for key, (label, _syns) in COLUMN_TARGETS.items()}

# Imports in these statuses are history; a new import of the same file or PO is not a duplicate of them.
CLOSED_STATUSES = ("Cancelled",)


class CustomerOrderImport(Document):
	def validate(self):
		self.validate_file()
		self.total_qty = sum(cint(row.qty) for row in self.items)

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
			return read_workbook(content, self.file_name or self.import_file)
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
		if not self.import_file:
			frappe.throw(_("Attach the Excel file first."))
		sheets = self.read_sheets()
		if not sheets:
			frappe.throw(_("The file has no visible worksheets."))
		sizes = size_names(frappe.get_all("Size", pluck="name"))

		self.set("sheets", [])
		self.set("mappings", [])
		header_rows = {}
		for sheet in sheets:
			header = find_header_row(sheet["rows"], sizes)
			header_rows[sheet["name"]] = header
			self.append(
				"sheets",
				{
					"sheet_name": sheet["name"],
					"header_row": (header + 1) if header is not None else 0,
					"total_rows": len(sheet["rows"]),
					"merged_cells": sheet["merged"],
					"include": 1,
				},
			)

		self.set_document_fields(sheets, header_rows)
		saved = self.saved_mapping()
		for sheet in sheets:
			header = header_rows[sheet["name"]]
			if header is None:
				continue
			for col in detect_columns(sheet, header, sizes, saved.get(sheet["name"]) or saved.get("")):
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
		self.status = "Extracted"
		self.save()
		return self.summary()

	@frappe.whitelist()
	def extract(self):
		"""Read the rows again with the header rows and column mapping as corrected by the user."""
		self.check_permission("write")
		if not self.sheets:
			frappe.throw(_("Click Analyze File first."))
		self.extract_rows(self.read_sheets())
		self.status = "Extracted"
		self.save()
		return self.summary()

	@frappe.whitelist()
	def save_as_template(self, template_name=None):
		"""Keep this file's column mapping for the customer, so the next file is mapped without help."""
		self.check_permission("write")
		if not self.mappings:
			frappe.throw(_("There is no column mapping to save."))
		if self.template:
			template = frappe.get_doc("Customer Order Import Template", self.template)
		else:
			name = (template_name or "").strip() or self.customer_name or self.customer
			if not name:
				frappe.throw(_("Enter a template name or select the Customer first."))
			if frappe.db.exists("Customer Order Import Template", name):
				template = frappe.get_doc("Customer Order Import Template", name)
			else:
				template = frappe.new_doc("Customer Order Import Template")
				template.template_name = name
				template.customer = self.customer

		existing = {(row.sheet_name or "", normalize(row.header)): row for row in template.columns}
		for row in self.mappings:
			if not row.header or not row.target:
				continue
			key = (row.sheet_name or "", normalize(row.header))
			values = {"sheet_name": row.sheet_name, "header": row.header, "target": row.target, "size": row.size}
			if key in existing:
				existing[key].update(values)
			else:
				template.append("columns", values)
		template.save()
		self.db_set("template", template.name)
		frappe.msgprint(_("Column mapping saved in template {0}.").format(template.name), indicator="green", alert=True)
		return template.name

	# ------------------------------------------------------------------ helpers

	def saved_mapping(self):
		"""{sheet name or "": {normalized header: target key}} from the template."""
		template = self.template
		if not template and self.customer:
			template = frappe.db.get_value(
				"Customer Order Import Template", {"customer": self.customer, "disabled": 0}, "name", order_by="modified desc"
			)
			if template:
				self.template = template
		if not template:
			return {}
		out = {}
		for row in frappe.get_all(
			"Customer Order Import Template Column",
			filters={"parent": template, "parenttype": "Customer Order Import Template"},
			fields=["sheet_name", "header", "target", "size"],
		):
			target = TARGET_BY_LABEL.get(row.target)
			if target:
				out.setdefault(row.sheet_name or "", {})[normalize(row.header)] = target
		return out

	def set_document_fields(self, sheets, header_rows):
		"""Customer, PO and dates written above the table. A value already entered by the user is kept."""
		found = {}
		for sheet in sheets:
			fields, _used = find_document_fields(sheet, header_rows.get(sheet["name"]))
			for field, (value, cell) in fields.items():
				found.setdefault(field, (value, f"{sheet['name']}!{cell}"))

		if "customer" in found:
			self.customer_text = found["customer"][0][:140]
			if not self.customer:
				self.customer = find_customer(self.customer_text)
		if "customer_po_number" in found and not self.customer_po_number:
			self.customer_po_number = found["customer_po_number"][0][:140]
		for field in ("order_date", "ship_date"):
			if field in found and not self.get(field):
				try:
					self.set(field, getdate(found[field][0]))
				except Exception:
					pass

	def extract_rows(self, sheets):
		by_name = {s["name"]: s for s in sheets}
		lookups = master_lookups()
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
			s_items, s_materials, s_unmapped, s_warnings = extract_sheet(sheet, header, columns)
			items += s_items
			materials += s_materials
			unmapped += s_unmapped
			warnings += s_warnings

			_fields, used = find_document_fields(sheet, header)
			used |= {(header, c) for c in range(len(sheet["rows"][header]))}
			unmapped += leftover_cells(sheet, header, used, _("Text above the table"))

		warnings += self.set_items(items, lookups)
		self.set_materials(materials)
		if len(unmapped) > MAX_UNMAPPED_ROWS:
			warnings.append(
				_("{0} unmapped values found; only the first {1} are listed.").format(len(unmapped), MAX_UNMAPPED_ROWS)
			)
			unmapped = unmapped[:MAX_UNMAPPED_ROWS]
		self.set("unmapped", [])
		for row in unmapped:
			self.append("unmapped", row)

		warnings += self.duplicate_warnings()
		if not items:
			warnings.append(_("No order rows were read. Check the Header Row and Column Mapping in the Sheets tab."))
		self.warnings = "\n".join(dict.fromkeys(warnings))

	def set_items(self, items, lookups):
		warnings = []
		self.set("items", [])
		for row in items:
			self.append(
				"items",
				{
					**row,
					"qty": cint(row["qty"]),
					"style": lookups["Style"].get((row.get("style_code") or "").lower()),
					"team": lookups["Team"].get((row.get("team_text") or "").lower()),
					"color": lookups["Color"].get((row.get("color_text") or "").lower()),
					"size": lookups["Size"].get((row.get("size_text") or "").lower()),
				},
			)
			if flt(row["qty"]) != cint(row["qty"]):
				warnings.append(
					_("Sheet {0}, row {1}: Qty {2} is not a whole number and was cut to {3}.").format(
						row["sheet"], row["row_no"], row["qty"], cint(row["qty"])
					)
				)
		return warnings

	def set_materials(self, materials):
		"""Keep the item already chosen for a material when the file is read again."""
		chosen = {
			(m.material_type, m.style_code or "", normalize(m.excel_description)): (m.item, m.match_status, m.confidence)
			for m in self.materials
			if m.item
		}
		self.set("materials", [])
		for row in materials:
			key = (row["material_type"], row.get("style_code") or "", normalize(row["excel_description"]))
			item, status, confidence = chosen.get(key, (None, None, None))
			self.append(
				"materials",
				{
					**row,
					"excel_description": row["excel_description"][:1000],
					"item": item,
					"match_status": status,
					"confidence": confidence,
				},
			)

	def duplicate_warnings(self):
		"""Same file or same customer PO imported before, or already made as a Customer Order."""
		warnings = []
		self.duplicate_of = None
		self.existing_customer_order = None
		if self.file_hash:
			other = frappe.db.get_value(
				"Customer Order Import",
				{"file_hash": self.file_hash, "name": ("!=", self.name or ""), "status": ("not in", CLOSED_STATUSES)},
				"name",
			)
			if other:
				self.duplicate_of = other
				warnings.append(_("This file was already imported in {0}.").format(other))
		if self.customer_po_number:
			filters = {"customer_po_number": self.customer_po_number, "status": ("!=", "Cancelled")}
			if self.customer:
				filters["customer"] = self.customer
			order = frappe.db.get_value("Customer Order", filters, "name")
			if order:
				self.existing_customer_order = order
				warnings.append(_("Customer Order {0} already exists for PO {1}.").format(order, self.customer_po_number))
			import_filters = {
				"customer_po_number": self.customer_po_number,
				"name": ("!=", self.name or ""),
				"status": ("not in", CLOSED_STATUSES),
			}
			if self.customer:
				import_filters["customer"] = self.customer
			other = frappe.db.get_value("Customer Order Import", import_filters, "name")
			if other and other != self.duplicate_of:
				self.duplicate_of = self.duplicate_of or other
				warnings.append(_("PO {0} is also being imported in {1}.").format(self.customer_po_number, other))
		return warnings

	def summary(self):
		return {
			"items": len(self.items),
			"qty": self.total_qty,
			"styles": len({row.style_code for row in self.items if row.style_code}),
			"materials": len(self.materials),
			"unmapped": len(self.unmapped),
			"warnings": [w for w in (self.warnings or "").split("\n") if w],
		}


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
	for row in frappe.get_all("Customer", filters={"disabled": 0}, fields=["name", "customer_name"]):
		if normalize(row.customer_name) == key or normalize(row.name) == key:
			return row.name
	return None


def master_lookups():
	"""{doctype: {lower-case name: name}} for the masters an order row links to."""
	out = {}
	for doctype in ("Style", "Team", "Color", "Size"):
		out[doctype] = {name.lower(): name for name in frappe.get_all(doctype, pluck="name")}
	return out


@frappe.whitelist()
def run_action(name, action):
	"""Analyze or extract; a large file is read in a background job."""
	if action not in ("analyze", "extract"):
		frappe.throw(_("Unknown action."))
	doc = frappe.get_doc("Customer Order Import", name)
	doc.check_permission("write")
	if not doc.needs_background():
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
