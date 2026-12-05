"""Regression tests for the 16 defects of the Phase 1 audit (4 Dec 2026).

Each test states the right result. A defect not fixed yet is marked expectedFailure: the test fails today
for the reason the audit gives (checked by running it without the mark). When a fix makes it pass,
unittest reports an 'unexpected success'; the mark is removed then and the test guards the fix.

An expected failure is NOT working behaviour. run_tests.py counts it apart from the tests that pass.

Fixed in Phase 3 (4 Dec 2026), with the tests of each layout the directive lists: D1, D2, D3, D4 (with the
template's Read Hidden Rows), D5, D6 and D12 (with the template's Date Order).
Fixed in Phase 4: D10, D13 and D16 (more tests in test_matching.py and test_site_matching.py).

Where the fix will add something that does not exist yet (a field, a check), the test names it, so the
test is the specification for that phase:
  D8  an Error check about the quantities, unless accepted_mismatch_reason is filled
  D9  an Error check when the attached file is not the one analyzed
  D15 Customer Order Import Check fields sheet, cell, expected, actual, action, issue_code
"""

import datetime
import hashlib
import json
import os
import tempfile
import time
import types
import unittest
from unittest import mock


from .. import extractor as ex
from ..matcher import match_name
from . import controller_harness as ch
from . import helpers as h

HEADER = ["Style", "Color", "S", "M", "L", "Total"]
DOCTYPE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def workbook(rows, merge=None, hidden_rows=(), hidden_columns=()):
	return h.read_bytes(h.xlsx(rows, merge=merge, hidden_rows=hidden_rows, hidden_columns=hidden_columns))[0]


def read(rows, **kwargs):
	sheet = workbook(rows, **kwargs)
	return sheet, h.read_sheet(sheet)


# ------------------------------------------------------------------ reading the file (D1-D6)


def sizes_of(items, **where):
	"""{size: qty} of the items that match where (e.g. color_text="Black")."""
	out = {}
	for i in items:
		if all(i.get(k) == v for k, v in where.items()):
			out[i["size_text"]] = out.get(i["size_text"], 0) + i["qty"]
	return out


def target_of(columns, letter):
	return next(c["target"] for c in columns if c["column"] == letter)


class TestD1ShippedBlock(unittest.TestCase):
	"""Fixed in Phase 3: a size block that comes back in the same header row is a group of its own; the
	words over or under each group say which is ordered. Only the ordered group is read."""

	ROWS = [
		[None, None, "ORDERED", None, None, "SHIPPED", None, None],
		["Style", "Color", "S", "M", "L", "S", "M", "L"],
		["TRK100", "Black", 10, 20, 30, 10, 20, 0],
		["TRK100", "Navy", 5, 5, 5, 0, 0, 0],
	]

	def test_shipped_qty_is_not_ordered_qty(self):
		_s, r = read(self.ROWS)
		self.assertEqual(h.total_qty(r["items"]), 75)  # 105 before Phase 3

	def test_each_size_read_once(self):
		_s, r = read(self.ROWS)
		black_s = [i["qty"] for i in r["items"] if i["color_text"] == "Black" and i["size_text"] == "S"]
		self.assertEqual(black_s, [10])

	def test_ordered_columns_are_mapped_and_shipped_ignored_with_their_cells(self):
		_s, r = read(self.ROWS)
		self.assertEqual([target_of(r["columns"], x) for x in "CDEFGH"], ["size_qty"] * 3 + ["ignore"] * 3)
		self.assertEqual(sizes_of(r["items"], color_text="Black"), {"S": 10, "M": 20, "L": 30})
		self.assertEqual(sorted(i["source"] for i in r["items"] if i["color_text"] == "Navy"), ["C4", "D4", "E4"])
		self.assertEqual(h.must_fix(r["warnings"]), [])

	def test_label_merged_over_each_block(self):
		rows = [list(x) for x in self.ROWS]
		_s, r = h.read_xlsx(rows, merge=["C1:E1", "F1:H1"])
		self.assertEqual(h.total_qty(r["items"]), 75)

	def test_only_the_shipped_block_is_labelled(self):
		rows = [[None, None, None, None, None, "SHIPPED QTY", None, None]] + [list(x) for x in self.ROWS[1:]]
		_s, r = read(rows)
		self.assertEqual(h.total_qty(r["items"]), 75)

	def test_blocks_apart_with_a_total_column_each(self):
		rows = [
			[None, None, "ORDER QTY", None, None, None, "DELIVERED", None, None, None],
			["Style", "Color", "S", "M", "L", "Total", "S", "M", "L", "Total"],
			["TRK100", "Black", 10, 20, 30, 60, 10, 20, 0, 30],
			["TRK100", "Navy", 5, 5, 5, 15, 0, 0, 0, 0],
		]
		_s, r = read(rows)
		self.assertEqual(h.total_qty(r["items"]), 75)
		self.assertEqual({i["source"][0] for i in r["items"]}, {"C", "D", "E"})

	def test_unlabelled_blocks_are_not_chosen_silently(self):
		rows = [list(x) for x in self.ROWS[1:]]  # no ORDERED / SHIPPED words
		_s, r = read(rows)
		issues = h.must_fix(r["warnings"])
		self.assertEqual(len(issues), 1)
		self.assertIn("S in C, F", issues[0])
		self.assertTrue(all(c["confidence"] == 50 for c in r["columns"] if c["target"] == "size_qty"))

	def test_user_sets_the_other_block_to_ignore(self):
		rows = [list(x) for x in self.ROWS[1:]]
		sheet = workbook(rows)
		columns = ex.detect_columns(sheet, 0, ex.size_names([]))
		for c in columns:
			if c["column"] in "FGH":
				c["target"] = "ignore"
		items, _m, _u, warnings = ex.extract_sheet(sheet, 0, columns)
		self.assertEqual(h.total_qty(items), 75)
		self.assertEqual(h.must_fix(warnings), [])

	def test_template_by_header_does_not_read_the_shipped_copy(self):
		saved = {"headers": {"s": ("size_qty", "S"), "m": ("size_qty", "M"), "l": ("size_qty", "L")}}
		sheet = workbook(self.ROWS)
		r = h.read_sheet(sheet, saved=saved)
		self.assertEqual(h.total_qty(r["items"]), 75)
		self.assertEqual([c["source"] for c in r["columns"] if c["column"] in "FGH"], ["Detected"] * 3)

	def test_kappa_po_qty_and_shipped_under_one_size_still_works(self):
		# The layout that already works (PO Qty | Shipped under each merged size) must keep working.
		r = h.read_sheet(h.read_rebuilt("kappa_AE45323")[0])
		self.assertEqual(h.total_qty(r["items"]), 495)


class TestD2TwoTables(unittest.TestCase):
	"""Fixed in Phase 3: a header row that differs from the one above starts a new table with its own
	columns; the same header again is skipped (a page break), not read as an order row."""

	ROWS = [
		HEADER, ["TRK100", "Black", 10, 20, 30, 60], [], [],
		["Style", "Color", "28", "30", "32", "Total"], ["PNT200", "Navy", 7, 8, 9, 24],
	]

	def test_both_tables_read_with_their_own_sizes(self):
		_s, r = read(self.ROWS)
		self.assertEqual(h.total_qty(r["items"]), 84)  # 174 before Phase 3
		self.assertEqual({i["size_text"] for i in r["items"] if i["style_code"] == "PNT200"}, {"28", "30", "32"})

	def test_second_header_is_not_a_row(self):
		# Before Phase 3 the second header (row 5) was read as an order row with 28, 30 and 32 pieces.
		_s, r = read(self.ROWS)
		self.assertNotIn("Style", {i["style_code"] for i in r["items"]})
		self.assertEqual(sorted({i["row_no"] for i in r["items"]}), [2, 6])

	def test_table_boundaries_and_cells(self):
		_s, r = read(self.ROWS)
		self.assertEqual([(t["name"], t["header"]) for t in r["tables"]], [("PO", 0), ("PO (table 2)", 4)])
		self.assertEqual(sorted(i["source"] for i in r["tables"][1]["items"]), ["C6", "D6", "E6"])
		self.assertEqual({i["sheet"] for i in r["tables"][1]["items"]}, {"PO (table 2)"})

	def test_same_header_again_is_one_table(self):
		rows = [HEADER, ["TRK100", "Black", 10, 20, 30, 60], [], HEADER, ["TRK100", "Navy", 5, 5, 5, 15]]
		_s, r = read(rows)
		self.assertNotIn("tables", r)
		self.assertEqual(h.total_qty(r["items"]), 75)
		self.assertEqual(sorted({i["row_no"] for i in r["items"]}), [2, 5])

	def test_repeated_number_header_is_not_read_as_quantities(self):
		header = ["Style", "Color", 28, 30, 32, "Total"]
		rows = [header, ["PNT200", "Navy", 7, 8, 9, 24], [], [], header, ["PNT200", "Black", 1, 2, 3, 6]]
		_s, r = read(rows)
		self.assertEqual(h.total_qty(r["items"]), 30)

	def test_second_table_after_a_page_break_line(self):
		rows = [HEADER, ["TRK100", "Black", 10, 20, 30, 60], ["Page 1 of 2"], [None, None, None, None, None, None],
			["Style", "Color", "XS", "XL", "Total"], ["TRK300", "Red", 4, 6, 10]]
		_s, r = read(rows)
		self.assertEqual(h.total_qty(r["items"]), 70)
		self.assertEqual(sizes_of(r["items"], style_code="TRK300"), {"XS": 4, "XL": 6})

	def test_different_column_layouts(self):
		rows = [HEADER, ["TRK100", "Black", 10, 20, 30, 60], [],
			["Color", "Description", "Style", "Size", "Qty"], ["White", "Socks", "SK1", "M", 12], ["White", "Socks", "SK1", "L", 8]]
		_s, r = read(rows)
		self.assertEqual(h.total_qty(r["items"]), 80)
		socks = [i for i in r["items"] if i["style_code"] == "SK1"]
		self.assertEqual({(i["size_text"], i["qty"], i["color_text"]) for i in socks}, {("M", 12, "White"), ("L", 8, "White")})

	def test_single_table_is_not_split(self):
		_s, r = read([HEADER, ["TRK100", "Black", 10, 20, 30, 60], ["TRK100", "Navy", 5, 5, 5, 15]])
		self.assertNotIn("tables", r)
		self.assertEqual(h.total_qty(r["items"]), 75)

	def test_same_rows_in_two_tables_are_reported(self):
		rows = [HEADER, ["TRK100", "Black", 10, 20, 30, 60], [], ["Style", "Color", "S", "M", "L"], ["TRK100", "Black", 10, 20, 30]]
		_s, r = read(rows)
		self.assertEqual(len(r["tables"]), 2)
		self.assertTrue(ex.repeated_rows(r["items"]))


def rows_of(n):
	return [HEADER] + [[f"ST{i % 7}", "Black", 1, 1, 1, 3] for i in range(n)]


class TestD3LongSheet(unittest.TestCase):
	"""Fixed in Phase 3: there is no 5,000-row cut. A sheet past the reading limit (200,000 rows, set by
	customer_order_import_max_rows in site config) is marked and stops the import."""

	def test_sheet_longer_than_5000_rows_is_read_whole(self):
		_s, r = read(rows_of(6000))
		self.assertEqual(h.total_qty(r["items"]), 18000)  # 14997 before Phase 3, without a warning

	def test_a_cut_sheet_is_never_silent(self):
		_s, r = read(rows_of(6000))
		self.assertEqual(h.total_qty(r["items"]), 18000)
		self.assertEqual(h.must_fix(r["warnings"]), [])

	def test_5000_6000_and_10000_rows(self):
		for n in (5000, 6000, 10000):
			sheet, r = read(rows_of(n))
			self.assertEqual(len(sheet["rows"]), n + 1)
			self.assertFalse(sheet["truncated"])
			self.assertEqual(h.total_qty(r["items"]), 3 * n)
			self.assertEqual(sizes_of(r["items"]), {"S": n, "M": n, "L": n})
			self.assertEqual(r["items"][-1]["source"], f"E{n + 1}")

	def test_empty_rows_at_the_end_are_dropped(self):
		rows = rows_of(20) + [[None] * 6 for _ in range(3000)] + [[None, None, None, None, None, " "]]
		sheet, r = read(rows)
		self.assertEqual(len(sheet["rows"]), 21)
		self.assertEqual(h.total_qty(r["items"]), 60)

	def test_file_that_says_its_sheet_is_smaller(self):
		# The <dimension> says A1:F3; the sheet has 31 rows. All of them are read.
		sheet, r = h.read_xlsx(rows_of(30), dimension="A1:F3")
		self.assertEqual(len(sheet["rows"]), 31)
		self.assertEqual(h.total_qty(r["items"]), 90)

	def test_sheet_past_the_limit_stops_the_import(self):
		sheet, r = h.read_xlsx(rows_of(150), max_rows=100)
		self.assertTrue(sheet["truncated"])
		self.assertEqual(len(sheet["rows"]), 100)
		issues = h.must_fix(r["warnings"])
		self.assertEqual(len(issues), 1)
		self.assertIn("past row 100", issues[0])


class TestD4Hidden(unittest.TestCase):
	"""Fixed in Phase 3: rows and quantity columns hidden in Excel are not read unless the template has
	Read Hidden Rows ticked; their values are listed as unmapped values and named in a warning."""

	ROWS = [HEADER, ["TRK100", "Black", 10, 10, 10, 30], ["TRK100", "Navy", 50, 50, 50, 150], ["TRK100", "Red", 5, 5, 5, 15]]

	def test_hidden_row_is_not_read_by_default(self):
		_s, r = read(self.ROWS, hidden_rows=[3])
		self.assertEqual(h.total_qty(r["items"]), 45)  # 195 before Phase 3

	def test_hidden_row_is_reported(self):
		sheet, r = read(self.ROWS, hidden_rows=[3])
		self.assertEqual(sheet.get("hidden_rows"), [2])
		self.assertEqual(sheet["row_states"], {2: "hidden"})
		self.assertTrue(any("rows 3, 150 pieces" in w for w in r["warnings"]))
		listed = [u for u in r["unmapped"] if u["reason"].startswith("Row hidden in Excel")]
		self.assertEqual([u["cell"] for u in listed], ["A3", "B3", "C3", "D3", "E3", "F3"])
		self.assertEqual([u["cell_value"] for u in listed][2:5], ["50", "50", "50"])

	def test_hidden_size_column_is_reported(self):
		sheet, _r = read(self.ROWS, hidden_columns=["E"])
		self.assertEqual(sheet.get("hidden_columns"), [4])

	def test_hidden_size_column_is_not_read_and_listed(self):
		_s, r = read(self.ROWS, hidden_columns=["E"])
		self.assertEqual(sizes_of(r["items"]), {"S": 65, "M": 65})
		self.assertEqual([u["cell"] for u in r["unmapped"] if u["reason"].startswith("Column hidden")], ["E2", "E3", "E4"])
		self.assertTrue(any("quantity columns E are hidden" in w for w in r["warnings"]))

	def test_read_hidden_reads_rows_and_columns(self):
		_s, r = h.read_xlsx(self.ROWS, hidden_rows=[3], hidden_columns=["E"], read_hidden=True)
		self.assertEqual(h.total_qty(r["items"]), 195)
		self.assertTrue(any("were read, because the template has Read Hidden Rows ticked" in w for w in r["warnings"]))

	def test_visible_rows_between_hidden_ones(self):
		rows = self.ROWS + [["TRK100", "Green", 1, 1, 1, 3]]
		_s, r = read(rows, hidden_rows=[3, 4])  # Navy and Red
		self.assertEqual({i["color_text"] for i in r["items"]}, {"Black", "Green"})
		self.assertEqual(h.total_qty(r["items"]), 33)

	def test_hidden_header_row_is_still_the_header(self):
		_s, r = read(self.ROWS, hidden_rows=[1])
		self.assertEqual(h.total_qty(r["items"]), 195)
		self.assertTrue(any("header row 1 is hidden" in w for w in r["warnings"]))

	def test_filtered_and_collapsed_rows_are_told_apart(self):
		rows = self.ROWS + [["TRK100", "Green", 1, 1, 1, 3]]
		sheet, r = h.read_xlsx(rows, hidden_rows=[3, 5], outline_rows=[5], auto_filter="A1:F4")
		self.assertEqual(sheet["row_states"], {2: "filtered", 4: "collapsed"})
		self.assertEqual(h.total_qty(r["items"]), 45)
		self.assertTrue(any("(collapsed, filtered)" in w for w in r["warnings"]))

	def test_empty_hidden_row_is_not_reported(self):
		rows = [HEADER, ["TRK100", "Black", 10, 10, 10, 30], [None] * 6, ["TRK100", "Red", 5, 5, 5, 15]]
		_s, r = read(rows, hidden_rows=[3])
		self.assertFalse([w for w in r["warnings"] if "hidden" in w])
		self.assertEqual(h.total_qty(r["items"]), 45)

	def test_hidden_sheet_is_listed_not_read(self):
		sheets = h.read_bytes(h.xlsx(self.ROWS, hidden_sheets={"Old": self.ROWS}))
		self.assertEqual([(s["name"], s["hidden"]) for s in sheets], [("PO", False), ("Old", True)])


def template(**values):
	values.setdefault("date_order", None)
	values.setdefault("read_hidden_rows", 0)
	values.setdefault("header_row", 0)
	values.setdefault("columns", [])
	values.setdefault("skip_sheets", "")
	t = types.SimpleNamespace(name="Test layout", customer="CUST-1", **values)
	t.get = lambda key, default=None: getattr(t, key, default)
	return t


def controller_read(content, template_doc=None, **values):
	"""A file through the controller's analyze steps (tables, header rows, mapping, extract_rows)."""
	sheets = h.read_bytes(content)
	imp = ch.FakeImport(customer="CUST-1", template="Test layout" if template_doc else None, **values)
	imp.get_template = lambda: template_doc
	sizes = ex.size_names([])
	with ch.patched(ch.controller):
		tables = [t for s in sheets for t in ex.split_tables(s, sizes)]
		dates = imp.set_document_fields(tables, {t["name"]: t["header_row"] for t in tables})
		imp.set_dates(dates, template_doc)
		for t in tables:
			imp.append("sheets", {"sheet_name": t["name"], "header_row": t["header_row"] + 1 if t["header_row"] is not None else 0, "include": 0 if t.get("hidden") else 1})
			for col in ex.detect_columns(t, t["header_row"], sizes) if t["header_row"] is not None else []:
				imp.append("mappings", {"sheet_name": t["name"], "column_letter": col["column"], "header": col["header"],
					"target": ch.controller.LABEL_BY_TARGET.get(col["target"], ""), "size": col["size"]})
		imp.extract_rows(sheets)
		errors = [c["message"] for c in imp.run_checks()]  # run_checks returns the checks that stop the order
	return imp, errors


class TestD4HiddenSetting(unittest.TestCase):
	"""The template's Read Hidden Rows, through the controller."""

	ROWS = TestD4Hidden.ROWS

	def qty(self, template_doc):
		imp, _e = controller_read(h.xlsx(self.ROWS, hidden_rows=[3]), template_doc)
		return sum(row.qty for row in imp.items), imp

	def test_no_template(self):
		self.assertEqual(self.qty(None)[0], 45)

	def test_template_setting_off(self):
		self.assertEqual(self.qty(template(read_hidden_rows=0))[0], 45)

	def test_template_setting_on(self):
		self.assertEqual(self.qty(template(read_hidden_rows=1))[0], 195)

	def test_template_saved_before_the_setting_existed(self):
		old = template()
		del old.read_hidden_rows
		qty, imp = self.qty(old)
		self.assertEqual(qty, 45)
		self.assertEqual([u.cell for u in imp.unmapped if u.reason.startswith("Row hidden")][:1], ["A3"])

	def test_hidden_sheet_is_not_read_and_named(self):
		imp, _e = controller_read(h.xlsx(self.ROWS, hidden_sheets={"Old": self.ROWS}))
		self.assertEqual(sum(row.qty for row in imp.items), 195)
		self.assertIn("Sheet Old is hidden in Excel and is not read", imp.warnings)


class TestD5Formulas(unittest.TestCase):
	"""Fixed in Phase 3: the reader keeps every formula and the cells whose result is not saved; such a
	cell in the order table stops the import with the cell named."""

	def test_formula_without_saved_value_is_flagged(self):
		sheet, _r = read([HEADER, ["TRK100", "Black", 10, 20, "=10+20", "=SUM(C2:E2)"], ["TRK100", "Navy", 5, 5, 5, 15]])
		self.assertEqual(sheet.get("formulas_without_value"), ["E2", "F2"])

	def test_formula_with_saved_value_is_read(self):
		sheet, r = h.read_xlsx([HEADER, ["TRK100", "Black", 10, 20, "=10+20", "=SUM(C2:E2)"]], cached={"E2": 30, "F2": 60})
		self.assertEqual(sheet["rows"][1], ["TRK100", "Black", 10, 20, 30, 60])
		self.assertEqual(sheet["formulas"], {"E2": "=10+20", "F2": "=SUM(C2:E2)"})
		self.assertEqual(sheet["formulas_without_value"], [])
		self.assertEqual(h.total_qty(r["items"]), 60)
		self.assertEqual(r["warnings"], [])

	def test_quantity_formula_without_value_stops_the_import(self):
		_s, r = h.read_xlsx([HEADER, ["TRK100", "Black", 10, 20, "=10+20", 60]])
		issues = h.must_fix(r["warnings"])
		self.assertEqual(len(issues), 1)
		self.assertIn("cells E2: Formula result is not saved in this workbook", issues[0])

	def test_total_formula_without_value_stops_the_import(self):
		_s, r = h.read_xlsx([HEADER, ["TRK100", "Black", 10, 20, 30, "=SUM(C2:E2)"]])
		self.assertIn("cells F2:", h.must_fix(r["warnings"])[0])

	def test_formula_in_a_text_cell_outside_the_table_is_a_warning(self):
		_s, r = h.read_xlsx([["Note", '=CONCAT("A","B")'], HEADER, ["TRK100", "Black", 10, 20, 30, 60]])
		self.assertEqual(h.must_fix(r["warnings"]), [])
		self.assertTrue(any("cells B1 have formulas with no saved result" in w for w in r["warnings"]))

	def test_blank_cell_is_not_a_formula_problem(self):
		sheet, r = h.read_xlsx([HEADER, ["TRK100", "Black", 10, None, 30, 40]])
		self.assertEqual(sheet["formulas_without_value"], [])
		self.assertEqual(h.must_fix(r["warnings"]), [])
		self.assertEqual(h.total_qty(r["items"]), 40)

	def test_controller_turns_it_into_an_error(self):
		imp, errors = controller_read(h.xlsx([HEADER, ["TRK100", "Black", 10, 20, "=10+20", 60]]), order_date=datetime.date(2026, 12, 1), customer_po_number="4501")
		self.assertTrue(any("E2: Formula result is not saved" in e for e in errors))


class TestD6MergedAndTotal(unittest.TestCase):
	"""Fixed in Phase 3: a number in a merged range is on its first cell only, and such a quantity stops
	the import with the range named; a size header is never taken for an inner total, and no inner total
	is looked for when the header row has its own TOTAL column."""

	def test_merged_qty_is_counted_once(self):
		_s, r = read([HEADER, ["TRK100", "Black", 10, 20, 30, 60], ["TRK100", "Navy", None, 20, 30, 50]], merge=["C2:C3"])
		self.assertEqual(sum(i["qty"] for i in r["items"] if i["size_text"] == "S"), 10)  # 20 before Phase 3

	def test_merged_qty_needs_review(self):
		sheet, r = read([HEADER, ["TRK100", "Black", 10, 20, 30, 60], ["TRK100", "Navy", None, 20, 30, 50]], merge=["C2:C3"])
		self.assertEqual(sheet["merges"], [(1, 2, 2, 2)])
		self.assertEqual([row[2] for row in sheet["rows"][1:]], [10, None])
		issues = h.must_fix(r["warnings"])
		self.assertEqual(len(issues), 1)
		self.assertIn("10 in C2 is one merged cell over C2:C3", issues[0])

	def test_merged_style_is_read_on_every_row(self):
		sheet, r = read([HEADER, ["TRK100", "Black", 10, 20, 30, 60], [None, "Navy", 5, 5, 5, 15]], merge=["A2:A3"])
		self.assertEqual({i["style_code"] for i in r["items"]}, {"TRK100"})
		self.assertEqual([row[0] for row in sheet["rows"]], ["Style", "TRK100", "TRK100"])
		self.assertEqual(h.must_fix(r["warnings"]), [])

	def test_merged_size_labels_in_the_header(self):
		rows = [["Style", "Color", "SIZES", None, None, "Total"], [None, None, "S", "M", "L", None],
			["TRK100", "Black", 10, 20, 30, 60], ["TRK100", "Navy", 5, 5, 5, 15]]
		_s, r = read(rows, merge=["C1:E1", "A1:A2", "B1:B2", "F1:F2"])
		self.assertEqual(h.total_qty(r["items"]), 75)
		self.assertEqual(sizes_of(r["items"]), {"S": 15, "M": 25, "L": 35})

	def test_size_equal_to_sum_of_others_is_still_a_size(self):
		# L = S + M on both rows by chance, and the file's own Total column is right.
		_s, r = read([HEADER, ["TRK100", "Black", 10, 20, 30, 60], ["TRK100", "Navy", 5, 5, 10, 20]])
		self.assertIn("L", {i["size_text"] for i in r["items"]})
		self.assertEqual(h.total_qty(r["items"]), 80)  # 40 before Phase 3
		self.assertEqual(target_of(r["columns"], "F"), "ignore")

	def test_l_is_a_size_even_without_a_total_column(self):
		_s, r = read([HEADER[:5], ["TRK100", "Black", 10, 20, 30], ["TRK100", "Navy", 5, 5, 10], ["TRK100", "Red", 1, 2, 3]])
		self.assertEqual(sizes_of(r["items"]), {"S": 16, "M": 27, "L": 43})

	def test_grand_total_column(self):
		rows = [["Style", "Color", "S", "M", "L", "Grand Total"], ["TRK100", "Black", 10, 20, 30, 60], ["TRK100", "Navy", 5, 5, 10, 20]]
		_s, r = read(rows)
		self.assertEqual(h.total_qty(r["items"]), 80)
		self.assertEqual(target_of(r["columns"], "F"), "ignore")

	def test_total_qty_column_next_to_sizes_is_not_the_quantity(self):
		rows = [["Style", "Color", "S", "M", "L", "Total Qty"], ["TRK100", "Black", 10, 20, 30, 60], ["TRK100", "Navy", 5, 5, 5, 15]]
		_s, r = read(rows)
		self.assertEqual(h.total_qty(r["items"]), 75)
		self.assertEqual(target_of(r["columns"], "F"), "ignore")

	def test_inner_total_with_a_header_that_is_not_a_size(self):
		rows = [["Style", "Color", "S", "M", "L", "TT"], ["TRK100", "Black", 10, 20, 25, 55], ["TRK100", "Navy", 5, 5, 7, 17]]
		_s, r = read(rows)
		self.assertEqual(sizes_of(r["items"]), {"S": 15, "M": 25, "L": 32})
		self.assertEqual(target_of(r["columns"], "F"), "ignore")

	def test_no_inner_total_when_the_file_has_a_total_column(self):
		info = ex.size_block_info([["Style", "S", "M", "L", "Total"], ["A", 1, 2, 3, 6], ["B", 2, 2, 4, 8]], 0, ex.size_names([]))
		self.assertEqual(info["block"], [1, 2, 3])
		self.assertEqual(info["total"], 4)

	def test_total_named_ttl_is_not_a_size(self):
		# L is not the sum of S and M here, so only the TTL name and its sums can mark the total.
		_s, r = read([["Style", "Color", "S", "M", "L", "TTL"], ["TRK100", "Black", 10, 20, 25, 55], ["TRK100", "Navy", 5, 5, 7, 17]])
		self.assertEqual(h.total_qty(r["items"]), 72)
		self.assertEqual({i["size_text"] for i in r["items"]}, {"S", "M", "L"})


class TestAnalyzeWholeFile(unittest.TestCase):
	"""Analyze File and Read Again through the controller, with D1, D2, D4 and D12 in one file."""

	ROWS = [
		["PO#", "4501"], ["PO Date", "05/12/2026"], [],
		[None, None, "ORDERED", None, None, "SHIPPED", None, None],
		["Style", "Color", "S", "M", "L", "S", "M", "L"],
		["TRK100", "Black", 10, 20, 30, 10, 20, 0],
		["TRK100", "Navy", 50, 50, 50, 0, 0, 0],
		["TRK100", "Red", 5, 5, 5, 0, 0, 0],
		[], [],
		["Style", "Color", "28", "30", "32", "Total"],
		["PNT200", "Navy", 7, 8, 9, 24],
	]

	def analyze(self, template_doc=None):
		content = h.xlsx(self.ROWS, hidden_rows=[7])  # Navy hidden
		imp = ch.FakeImport(customer="CUST-1", template="Test layout" if template_doc else None, customer_po_number=None, order_date=None)
		imp.get_template = lambda: template_doc
		imp.read_sheets = lambda: h.read_bytes(content)
		with ch.patched(ch.controller):
			imp.analyze()
		return imp

	def test_analyze(self):
		imp = self.analyze()
		self.assertEqual([(r.sheet_name, r.header_row, r.include) for r in imp.sheets], [("PO", 5, 1), ("PO (table 2)", 11, 1)])
		self.assertEqual(imp.customer_po_number, "4501")
		self.assertIsNone(imp.order_date)
		self.assertEqual(sum(r.qty for r in imp.items), 60 + 15 + 24)
		self.assertEqual({(r.sheet, r.row_no) for r in imp.items}, {("PO", 6), ("PO", 8), ("PO (table 2)", 12)})
		self.assertIn("Must fix (Order Date): Order Date in PO!B2: '05/12/2026' can be", imp.warnings)
		self.assertTrue(any(u.reason.startswith("Row hidden in Excel") and u.cell == "C7" for u in imp.unmapped))

	def test_read_again_keeps_the_date_problem_until_the_date_is_entered(self):
		imp = self.analyze()
		with ch.patched(ch.controller):
			imp.extract()
		self.assertIn("Must fix (Order Date)", imp.warnings)
		imp.order_date = datetime.date(2026, 12, 5)
		with ch.patched(ch.controller):
			imp.extract()
		self.assertNotIn("Must fix", imp.warnings)

	def test_template_settings(self):
		imp = self.analyze(template(date_order="Day first", read_hidden_rows=1))
		self.assertEqual(imp.order_date, datetime.date(2026, 12, 5))
		self.assertEqual(sum(r.qty for r in imp.items), 60 + 150 + 15 + 24)


# ------------------------------------------------------------------ order safety (D7-D9)


class TestD7DuplicatePO(unittest.TestCase):
	"""Fixed in Phase 5: Generate looks for the customer's Customer Orders again, on the server, and makes
	nothing when one has the same PO. A stopped Generate returns the reasons ({"blocked": 1, ...}) and keeps
	them in the timeline instead of throwing, so the record of the attempt is not rolled back."""

	def test_generate_checks_for_an_order_made_after_the_analysis(self):
		"""Two imports of PO 4501: the first made Customer Order CO-0001 after the second was analyzed. The
		second import's saved existing_customer_order is empty (stale); generate must look again."""
		imp = complete_import(status="Matched", existing_customer_order=None)

		def get_all(doctype, *args, **kwargs):
			if doctype == "Customer Order":
				return [types.SimpleNamespace(name="CO-0001", customer_po_number="PO# 4501")]
			return []

		run_step = mock.Mock()
		with ch.patched(ch.generation, get_doc=lambda *a, **k: imp, get_all=get_all), \
			mock.patch.object(ch.generation, "run_step", run_step):
			result = ch.generation.generate(imp.name)
		run_step.assert_not_called()
		self.assertEqual(result["blocked"], 1)
		self.assertTrue(any("CO-0001" in r for r in result["reasons"]), result)
		self.assertTrue(any("Generate stopped" in c for c in imp.comments))

	def test_generate_refuses_when_the_import_already_made_an_order(self):
		imp = ch.FakeImport(customer="CUST-1", customer_po_number="4501", customer_order="CO-0001")
		run_step = mock.Mock()
		with ch.patched(ch.generation, get_doc=lambda *a, **k: imp, db=ch.make_db(exists=lambda *a, **k: True)), \
			mock.patch.object(ch.generation, "run_step", run_step):
			result = ch.generation.generate(imp.name)
		run_step.assert_not_called()
		self.assertEqual(result["code"], "GEN_ALREADY_MADE")


def complete_import(**values):
	"""An import whose order details and rows are all filled and linked: run_checks finds nothing else."""
	values.setdefault("items", [{"idx": 1, "style": "ST1", "style_code": "ST1", "size": "S", "size_text": "S", "color": "Black",
		"color_text": "Black", "team": None, "team_text": None, "colorway": None, "qty": 10, "sheet": "PO", "row_no": 5}])
	return ch.FakeImport(customer="CUST-1", customer_po_number="4501", order_date=datetime.date(2026, 12, 1), **values)


def errors(imp):
	with ch.patched(ch.controller):
		return [c["message"] for c in imp.run_checks()]


class TestD8QuantityMismatch(unittest.TestCase):
	def test_complete_import_has_no_errors(self):
		self.assertEqual(errors(complete_import()), [])

	def test_file_total_mismatch_stops_the_order(self):
		imp = complete_import(warnings="Sheet PO row 20: the file's total is 1373 but 1288 was read. Check the rows above it.")
		self.assertTrue(any("1373" in e for e in errors(imp)))

	def test_row_total_mismatch_stops_the_order(self):
		imp = complete_import(warnings="Sheet PO: the size quantities do not add up to the TOTAL column (row 11: sizes 97, total 120).")
		self.assertTrue(any("row 11" in e for e in errors(imp)))


class TestD9FileChanged(unittest.TestCase):
	def test_order_is_stopped_when_the_attached_file_is_not_the_one_analyzed(self):
		with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as f:
			f.write(b"the new file")
		self.addCleanup(os.unlink, f.name)
		imp = complete_import(file_hash=hashlib.sha256(b"the analyzed file").hexdigest())
		imp.file_path = lambda: f.name
		self.assertTrue(errors(imp), "no error although the file changed after Analyze")


# ------------------------------------------------------------------ interpretation (D10-D12)


def casual_male_import(**values):
	"""The Casual Male rebuilt file through the controller's extract_rows, with nothing in the system."""
	sheets = h.read_rebuilt("casual_male_E27126-A")
	sheet = sheets[0]
	header = ex.find_header_row(sheet["rows"], ex.size_names([]))
	mappings = [
		{"sheet_name": sheet["name"], "column_letter": c["column"], "header": c["header"],
		 "target": ch.controller.LABEL_BY_TARGET.get(c["target"], ""), "size": c["size"]}
		for c in ex.detect_columns(sheet, header, ex.size_names([]))
	]
	imp = ch.FakeImport(sheets=[{"sheet_name": sheet["name"], "include": 1, "header_row": header + 1}], mappings=mappings, **values)
	with ch.patched(ch.controller):
		imp.extract_rows(sheets)
	return imp


class TestD10OriginalStyle(unittest.TestCase):
	"""Fixed in Phase 4: every row keeps the code exactly as the file has it, and its normalized form."""

	def test_style_is_read_without_the_team(self):
		self.assertEqual({row.style_code for row in casual_male_import().items}, {"NCAAP2193"})

	def test_original_code_is_kept_on_every_row(self):
		imp = casual_male_import()
		originals = {row.get("original_style_code") for row in imp.items}
		self.assertIn("NCAAP2193GEO", originals)
		self.assertNotIn(None, originals)

	def test_each_row_keeps_its_own_code_and_team(self):
		imp = casual_male_import()
		for row in imp.items:
			self.assertTrue(row.original_style_code.startswith("NCAAP2193"))
			self.assertEqual(row.normalized_style_code, row.original_style_code.lower())
		self.assertEqual(len({row.original_style_code for row in imp.items}), len({row.team_text for row in imp.items}))

	def test_matches_line_names_the_codes_it_was_read_from(self):
		imp = casual_male_import()
		line = next(m for m in imp.matches if m.match_for == "Style")
		self.assertEqual(line.text_in_file, "NCAAP2193")
		self.assertIn("Read from NCAAP2193", line.reason)
		self.assertIn("NCAAP2193GEO", line.reason)

	def test_kept_codes_are_their_own_original(self):
		imp = casual_male_import(keep_style_codes=1)
		self.assertTrue(all(row.style_code == row.original_style_code for row in imp.items))


class TestD11CustomerFromLayout(unittest.TestCase):
	def run_template_by_headers(self):
		template = types.SimpleNamespace(
			name="Kappa layout", customer="KAPPA-AU",
			columns=[types.SimpleNamespace(header=x, column_letter=None) for x in ("Style", "Color", "S", "M")],
		)
		sheet = {"name": "PO", "rows": [["Style", "Color", "S", "M", "Total"], ["A1", "Black", 1, 2, 3]]}
		imp = ch.FakeImport(customer=None)
		with ch.patched(ch.controller, get_all=lambda *a, **k: ["Kappa layout"], get_doc=lambda *a, **k: template):
			found = imp.template_by_headers([sheet], {"PO": 0})
		return imp, found

	def test_layout_finds_the_template(self):
		_imp, found = self.run_template_by_headers()
		self.assertEqual(found.name, "Kappa layout")

	@unittest.expectedFailure
	def test_customer_is_only_suggested_not_set(self):
		imp, _found = self.run_template_by_headers()
		self.assertIsNone(imp.customer)


class TestD12Dates(unittest.TestCase):
	"""Fixed in Phase 3: a date that can be read two ways is read only as the customer's template says
	(Date Order); otherwise, and when it is not a date, the field is left empty and a Must fix message
	names the cell and what was written."""

	def run_fields(self, label, value, template_doc=None, **values):
		sheet = {"name": "PO", "rows": [["PO#", "AE45323"], [label, value], [], ["Style", "Color", "S", "M", "Total"], ["A1", "Black", 1, 2, 3]], "merged": 0}
		imp = ch.FakeImport(template="Test layout" if template_doc else None, **values)
		imp.get_template = lambda: template_doc
		with ch.patched(ch.controller):
			imp.set_document_fields([sheet], {"PO": 3})
		return imp

	def test_clear_date_is_read(self):
		self.assertEqual(self.run_fields("PO Date", "16.07.2026").order_date, datetime.date(2026, 7, 16))

	def test_ambiguous_date_is_not_chosen_silently(self):
		imp = self.run_fields("PO Date", "05/12/2026")  # 5 Dec or May 12
		self.assertIsNone(imp.order_date)
		self.assertIn("05/12/2026", imp.warnings or "")
		self.assertIn("Must fix (Order Date): Order Date in PO!B2: '05/12/2026' can be 5 December 2026 (day first) or 12 May 2026 (month first)", imp.warnings)

	def test_unreadable_date_is_reported(self):
		imp = self.run_fields("Ship Date", "31/31/2026")
		self.assertIn("31/31/2026", imp.warnings or "")
		self.assertIsNone(imp.ship_date)

	def test_template_day_first(self):
		self.assertEqual(self.run_fields("PO Date", "05/12/2026", template(date_order="Day first")).order_date, datetime.date(2026, 12, 5))

	def test_template_month_first(self):
		self.assertEqual(self.run_fields("PO Date", "05/12/2026", template(date_order="Month first")).order_date, datetime.date(2026, 5, 12))

	def test_template_with_empty_date_order(self):
		imp = self.run_fields("PO Date", "05/12/2026", template(date_order=""))
		self.assertIsNone(imp.order_date)

	def test_template_order_does_not_force_an_impossible_date(self):
		imp = self.run_fields("PO Date", "13/05/2026", template(date_order="Month first"))
		self.assertIsNone(imp.order_date)
		self.assertIn("'13/05/2026' is not a date as month first", imp.warnings)

	def test_day_first_and_month_first_dates_that_are_clear(self):
		self.assertEqual(self.run_fields("PO Date", "13/05/2026").order_date, datetime.date(2026, 5, 13))
		self.assertEqual(self.run_fields("PO Date", "05/13/2026").order_date, datetime.date(2026, 5, 13))

	def test_iso_and_named_month(self):
		self.assertEqual(self.run_fields("PO Date", "2026-05-13").order_date, datetime.date(2026, 5, 13))
		self.assertEqual(self.run_fields("PO Date", "13-May-2026").order_date, datetime.date(2026, 5, 13))

	def test_native_excel_date(self):
		content = h.xlsx([["PO#", "AE45323"], ["PO Date", datetime.datetime(2026, 5, 13)], [], ["Style", "Color", "S", "M", "Total"], ["A1", "Black", 1, 2, 3]])
		sheet = h.read_bytes(content)[0]
		self.assertEqual(sheet["rows"][1][1], "2026-05-13")
		imp = ch.FakeImport()
		with ch.patched(ch.controller):
			imp.set_document_fields([sheet], {"PO": 3})
		self.assertEqual(imp.order_date, datetime.date(2026, 5, 13))

	def test_tba_is_not_a_date_and_says_so(self):
		imp = self.run_fields("Ship Date", "TBA")
		self.assertIsNone(imp.ship_date)
		self.assertIn("'TBA' is not a date yet", imp.warnings)

	def test_date_entered_by_the_user_clears_the_error(self):
		imp = complete_import(warnings="Must fix (Ship Date): Ship Date in PO!B2: '31/31/2026' is not a date.")
		self.assertTrue(any("31/31/2026" in e for e in errors(imp)))
		imp.ship_date = datetime.date(2026, 12, 20)
		self.assertEqual(errors(imp), [])

	def test_must_fix_line_is_an_error(self):
		imp = complete_import(warnings="Sheet PO: a note\nMust fix: Sheet PO cells E2: Formula result is not saved in this workbook.")
		self.assertEqual(errors(imp), ["Sheet PO cells E2: Formula result is not saved in this workbook."])


# ------------------------------------------------------------------ speed, tests, issues, matching (D13-D16)


class TestD13MatchingSpeed(unittest.TestCase):
	"""Fixed in Phase 4: the names are indexed once; a text not in the system is looked up, not compared
	with every name in Python."""

	def test_unknown_texts_are_matched_quickly(self):
		names = [f"ST{i:04d}" for i in range(3000)]
		start = time.perf_counter()
		for i in range(2000):
			match_name(f"NEW{i % 400}", names)
		self.assertLess(time.perf_counter() - start, 0.5)  # today about 6-7 s


class TestD14TestsInRepository(unittest.TestCase):
	def test_test_modules_are_in_the_app(self):
		here = os.path.dirname(__file__)
		for name in ("test_excel_reader.py", "test_extractor.py", "test_matcher.py", "test_style_detection.py",
			"test_quantity_validation.py", "test_document_fields.py", "test_regressions.py", "test_generated_files.py",
			"test_customer_files.py", "run_tests.py"):
			self.assertTrue(os.path.exists(os.path.join(here, name)), name)


class TestD15StructuredIssues(unittest.TestCase):
	def test_check_rows_carry_sheet_cell_expected_actual_action(self):
		path = os.path.join(DOCTYPE_DIR, "customer_order_import_check", "customer_order_import_check.json")
		with open(path) as f:
			fields = {field["fieldname"] for field in json.load(f)["fields"]}
		self.assertTrue({"sheet", "cell", "expected", "actual", "action", "issue_code"} <= fields)


class TestD16MatchAgain(unittest.TestCase):
	"""Fixed in Phase 4: Match Again reads the file again only when the file, the sheets, the mapping, the
	template or the Styles changed (more cases in test_matching.TestMatchAgain)."""

	def test_match_again_does_not_read_the_file(self):
		imp = complete_import(file_hash="abc")
		with ch.patched(ch.controller):
			imp.extraction_key = imp.extraction_inputs_key("abc")  # what Analyze File keeps
		imp.current_file_hash = lambda: "abc"
		imp.read_sheets = mock.Mock(return_value=[])
		imp.extract_rows = mock.Mock()
		imp.match_records = mock.Mock(return_value=[])
		with ch.patched(ch.controller):
			imp.match()
		imp.read_sheets.assert_not_called()


if __name__ == "__main__":
	unittest.main()


class TestRunnerRules(unittest.TestCase):
	"""The report must never count a broken test as a known defect."""

	def test_expected_failure_with_a_wrong_exception_is_an_error(self):
		from .run_tests import CountingResult

		class Sample(unittest.TestCase):
			@unittest.expectedFailure
			def test_assertion(self):
				self.assertEqual(1, 2)

			@unittest.expectedFailure
			def test_broken(self):
				raise AttributeError("flags")

		import io

		result = CountingResult(io.StringIO(), True, 0)
		unittest.defaultTestLoader.loadTestsFromTestCase(Sample).run(result)
		self.assertEqual([t._testMethodName for t, _ in result.expectedFailures], ["test_assertion"])
		self.assertEqual([t._testMethodName for t, _ in result.errors], ["test_broken"])
