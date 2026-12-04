"""Read a workbook the way Customer Order Import reads it, without Frappe, for the tests."""

import datetime
import io
import json
import os

import openpyxl

from .. import extractor as ex
from ..excel_reader import read_workbook

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")

# Counts the generated suites leave for the test report (run_tests.py).
STATS = {}

# COI_FULL_TESTS=1 runs the extended suites (all seeds); see README.md.
FULL = bool(os.environ.get("COI_FULL_TESTS"))


def fixture(*parts):
	return os.path.join(FIXTURES, *parts)


def read_file(path):
	with open(path, "rb") as f:
		return read_workbook(f.read(), os.path.basename(path))


def read_rebuilt(name):
	"""A rebuilt fixture (fixtures/rebuilt/<name>.json: cells, dates and merged ranges) as read sheets."""
	with open(fixture("rebuilt", name + ".json")) as f:
		data = json.load(f)
	wb = openpyxl.Workbook()
	wb.remove(wb.active)
	for sheet in data["sheets"]:
		ws = wb.create_sheet(sheet["name"])
		for ref, value in sheet["cells"]:
			if isinstance(value, dict) and "date" in value:
				value = datetime.datetime.fromisoformat(value["date"])
			ws[ref] = value
			if isinstance(value, str) and value.startswith("="):
				ws[ref].data_type = "s"  # text in the customer's file (e.g. '====='), not a formula
		for rng in sheet["merged"]:
			ws.merge_cells(rng)
	buf = io.BytesIO()
	wb.save(buf)
	return read_bytes(buf.getvalue(), name + ".xlsx")


def read_bytes(content, name="test.xlsx"):
	return read_workbook(content, name)


def read_sheet(sheet, sizes=None, saved=None, known=None, header=None, read_hidden=False):
	"""One sheet through the same steps as CustomerOrderImport.analyze and extract_rows: tables of the
	sheet, header row, order details (with the whole-sheet scan when fewer than 4 are found), column
	mapping, sheet details and rows. Returns a dict with all of them; with more than one table on the
	sheet, the rows and messages of all tables together and "tables" with each table's result."""
	sizes = sizes if sizes is not None else ex.size_names([])
	tables = ex.split_tables(sheet, sizes, header)
	results = [read_table(t, sizes, saved, known, read_hidden) for t in tables]
	if len(results) == 1:
		return results[0]
	out = dict(results[0])
	for key in ("items", "materials", "unmapped", "warnings", "columns"):
		out[key] = [x for r in results for x in r[key]]
	out["tables"] = results
	return out


def read_table(sheet, sizes, saved, known, read_hidden):
	header = sheet.get("header_row")
	out = {"name": sheet["name"], "header": header, "items": [], "materials": [], "unmapped": [], "warnings": [], "columns": [], "fields": {}}
	if header is None:
		return out
	fields, _used = ex.find_document_fields(sheet, header)
	if len(fields) < 4:
		more, _used = ex.find_document_fields(sheet, len(sheet["rows"]))
		for key, value in more.items():
			fields.setdefault(key, value)
	out["fields"] = {key: value for key, (value, _cell) in fields.items()}
	columns = ex.detect_columns(sheet, header, sizes, saved, known)
	sheet_fields, _sused = ex.find_sheet_fields(sheet, header)
	items, materials, unmapped, warnings = ex.extract_sheet(sheet, header, columns, ex.sheet_defaults(sheet_fields), read_hidden)
	out.update(items=items, materials=materials, unmapped=unmapped, warnings=warnings, columns=columns)
	return out


def total_qty(items):
	return sum(item["qty"] for item in items)


def has_total_warning(warnings):
	return any("do not add up" in w or "file's total" in w for w in warnings)


def xlsx(rows, merge=None, hidden_rows=(), hidden_columns=(), cached=None, dimension=None, auto_filter=None, outline_rows=(), hidden_sheets=None):
	"""Bytes of an .xlsx made for a test. Rows and columns are Excel's (1-based rows, column letters).
	cached: {cell: value} saved as the result of the formula in that cell (openpyxl itself saves none).
	dimension: a <dimension> to write instead of the real one, e.g. 'A1:B3' for a sheet that is larger.
	auto_filter: a filter range; hidden rows inside it are rows a filter hid.
	outline_rows: rows inside a group (outline level 1); hidden too, they are a collapsed group.
	hidden_sheets: {name: rows} of extra sheets hidden in Excel."""
	import re
	import zipfile

	wb = openpyxl.Workbook()
	ws = wb.active
	ws.title = "PO"
	for row in rows:
		ws.append(row)
	for rng in merge or []:
		ws.merge_cells(rng)
	for r in hidden_rows:
		ws.row_dimensions[r].hidden = True
	for r in outline_rows:
		ws.row_dimensions[r].outline_level = 1
	for letter in hidden_columns:
		ws.column_dimensions[letter].hidden = True
	if auto_filter:
		ws.auto_filter.ref = auto_filter
	for name, sheet_rows in (hidden_sheets or {}).items():
		other = wb.create_sheet(name)
		for row in sheet_rows:
			other.append(row)
		other.sheet_state = "hidden"
	buf = io.BytesIO()
	wb.save(buf)
	if not cached and not dimension:
		return buf.getvalue()

	src = zipfile.ZipFile(io.BytesIO(buf.getvalue()))
	out = io.BytesIO()
	with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
		for item in src.infolist():
			data = src.read(item.filename)
			if item.filename == "xl/worksheets/sheet1.xml":
				xml = data.decode()
				for ref, value in (cached or {}).items():
					xml, n = re.subn(rf'(<c r="{ref}"[^>]*>(?:(?!</c>).)*?<f>(?:(?!</c>).)*?</f>)<v\s*/?>(?:</v>)?', rf"\1<v>{value}</v>", xml)
					assert n == 1, f"no formula in {ref}"
				if dimension:
					xml = re.sub(r'<dimension ref="[^"]*"/>', f'<dimension ref="{dimension}"/>', xml)
				data = xml.encode()
			dst.writestr(item, data)
	return out.getvalue()


def read_xlsx(rows, **kwargs):
	"""(the first sheet as read, the result of read_sheet) of an .xlsx made by xlsx()."""
	max_rows = kwargs.pop("max_rows", None)
	read_hidden = kwargs.pop("read_hidden", False)
	sheet = read_workbook(xlsx(rows, **kwargs), "test.xlsx", max_rows=max_rows)[0]
	return sheet, read_sheet(sheet, read_hidden=read_hidden)


def must_fix(warnings):
	return [w for w in warnings if w.startswith(ex.MUST_FIX)]
