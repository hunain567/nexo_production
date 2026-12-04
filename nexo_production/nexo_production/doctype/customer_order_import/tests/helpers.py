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
		for rng in sheet["merged"]:
			ws.merge_cells(rng)
	buf = io.BytesIO()
	wb.save(buf)
	return read_bytes(buf.getvalue(), name + ".xlsx")


def read_bytes(content, name="test.xlsx"):
	return read_workbook(content, name)


def read_sheet(sheet, sizes=None, saved=None, known=None, header=None):
	"""One sheet through the same steps as CustomerOrderImport.analyze and extract_rows:
	header row, order details (with the whole-sheet scan when fewer than 4 are found), column mapping,
	sheet details and rows. Returns a dict with all of them."""
	sizes = sizes if sizes is not None else ex.size_names([])
	if header is None:
		header = ex.find_header_row(sheet["rows"], sizes)
	out = {"header": header, "items": [], "materials": [], "unmapped": [], "warnings": [], "columns": [], "fields": {}}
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
	items, materials, unmapped, warnings = ex.extract_sheet(sheet, header, columns, ex.sheet_defaults(sheet_fields))
	out.update(items=items, materials=materials, unmapped=unmapped, warnings=warnings, columns=columns)
	return out


def total_qty(items):
	return sum(item["qty"] for item in items)


def has_total_warning(warnings):
	return any("do not add up" in w or "file's total" in w for w in warnings)
