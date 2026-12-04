"""Regression tests for the 16 defects of the Phase 1 audit (4 Dec 2026).

Each test states the right result. A defect not fixed yet is marked expectedFailure: the test fails today
for the reason the audit gives (checked by running it without the mark). When a fix makes it pass,
unittest reports an 'unexpected success'; the mark is removed then and the test guards the fix.

An expected failure is NOT working behaviour. run_tests.py counts it apart from the tests that pass.

Where the fix will add something that does not exist yet (a field, a check), the test names it, so the
test is the specification for that phase:
  D4  sheet["hidden_rows"], sheet["hidden_columns"]      (excel_reader)
  D5  sheet["formulas_without_value"]                    (excel_reader)
  D8  an Error check about the quantities, unless accepted_mismatch_reason is filled
  D9  an Error check when the attached file is not the one analyzed
  D10 item "original_style_code"
  D12 an ambiguous or unreadable date is left empty and named in the warnings
  D15 Customer Order Import Check fields sheet, cell, expected, actual, action, issue_code
"""

import datetime
import hashlib
import io
import json
import os
import tempfile
import time
import types
import unittest
from unittest import mock

import openpyxl

from .. import extractor as ex
from ..matcher import match_name
from . import controller_harness as ch
from . import helpers as h

HEADER = ["Style", "Color", "S", "M", "L", "Total"]
DOCTYPE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def workbook(rows, merge=None, hidden_rows=(), hidden_columns=()):
	wb = openpyxl.Workbook()
	ws = wb.active
	for row in rows:
		ws.append(row)
	for rng in merge or []:
		ws.merge_cells(rng)
	for r in hidden_rows:
		ws.row_dimensions[r].hidden = True
	for letter in hidden_columns:
		ws.column_dimensions[letter].hidden = True
	buf = io.BytesIO()
	wb.save(buf)
	return h.read_bytes(buf.getvalue())[0]


def read(rows, **kwargs):
	sheet = workbook(rows, **kwargs)
	return sheet, h.read_sheet(sheet)


# ------------------------------------------------------------------ reading the file (D1-D6)


class TestD1ShippedBlock(unittest.TestCase):
	ROWS = [
		[None, None, "ORDERED", None, None, "SHIPPED", None, None],
		["Style", "Color", "S", "M", "L", "S", "M", "L"],
		["TRK100", "Black", 10, 20, 30, 10, 20, 0],
		["TRK100", "Navy", 5, 5, 5, 0, 0, 0],
	]

	@unittest.expectedFailure
	def test_shipped_qty_is_not_ordered_qty(self):
		_s, r = read(self.ROWS)
		self.assertEqual(h.total_qty(r["items"]), 75)  # today 105

	@unittest.expectedFailure
	def test_each_size_read_once(self):
		_s, r = read(self.ROWS)
		black_s = [i["qty"] for i in r["items"] if i["color_text"] == "Black" and i["size_text"] == "S"]
		self.assertEqual(black_s, [10])

	def test_kappa_po_qty_and_shipped_under_one_size_still_works(self):
		# The layout that already works (PO Qty | Shipped under each merged size) must keep working.
		r = h.read_sheet(h.read_rebuilt("kappa_AE45323")[0])
		self.assertEqual(h.total_qty(r["items"]), 495)


class TestD2TwoTables(unittest.TestCase):
	ROWS = [
		HEADER, ["TRK100", "Black", 10, 20, 30, 60], [], [],
		["Style", "Color", "28", "30", "32", "Total"], ["PNT200", "Navy", 7, 8, 9, 24],
	]

	@unittest.expectedFailure
	def test_both_tables_read_with_their_own_sizes(self):
		_s, r = read(self.ROWS)
		self.assertEqual(h.total_qty(r["items"]), 84)  # today 174
		self.assertEqual({i["size_text"] for i in r["items"] if i["style_code"] == "PNT200"}, {"28", "30", "32"})

	@unittest.expectedFailure
	def test_second_header_is_not_a_row(self):
		_s, r = read(self.ROWS)
		self.assertNotIn("Style", {i["style_code"] for i in r["items"]})
		self.assertFalse([i for i in r["items"] if i["qty"] in (28, 30, 32)])


class TestD3LongSheet(unittest.TestCase):
	@unittest.expectedFailure
	def test_sheet_longer_than_5000_rows_is_read_whole(self):
		_s, r = read([HEADER] + [[f"ST{i % 7}", "Black", 1, 1, 1, 3] for i in range(6000)])
		self.assertEqual(h.total_qty(r["items"]), 18000)  # today 14997, without a warning

	@unittest.expectedFailure
	def test_a_cut_sheet_is_never_silent(self):
		_s, r = read([HEADER] + [[f"ST{i % 7}", "Black", 1, 1, 1, 3] for i in range(6000)])
		if h.total_qty(r["items"]) != 18000:
			self.assertTrue(any("row" in w.lower() and "5000" in w for w in r["warnings"]))
		else:
			self.assertEqual(h.total_qty(r["items"]), 18000)


class TestD4Hidden(unittest.TestCase):
	ROWS = [HEADER, ["TRK100", "Black", 10, 10, 10, 30], ["TRK100", "Navy", 50, 50, 50, 150], ["TRK100", "Red", 5, 5, 5, 15]]

	@unittest.expectedFailure
	def test_hidden_row_is_not_read_by_default(self):
		_s, r = read(self.ROWS, hidden_rows=[3])
		self.assertEqual(h.total_qty(r["items"]), 45)  # today 195

	@unittest.expectedFailure
	def test_hidden_row_is_reported(self):
		sheet, _r = read(self.ROWS, hidden_rows=[3])
		self.assertEqual(sheet.get("hidden_rows"), [2])

	@unittest.expectedFailure
	def test_hidden_size_column_is_reported(self):
		sheet, _r = read(self.ROWS, hidden_columns=["E"])
		self.assertEqual(sheet.get("hidden_columns"), [4])


class TestD5Formulas(unittest.TestCase):
	@unittest.expectedFailure
	def test_formula_without_saved_value_is_flagged(self):
		sheet, _r = read([HEADER, ["TRK100", "Black", 10, 20, "=10+20", "=SUM(C2:E2)"], ["TRK100", "Navy", 5, 5, 5, 15]])
		self.assertEqual(sheet.get("formulas_without_value"), ["E2", "F2"])


class TestD6MergedAndTotal(unittest.TestCase):
	@unittest.expectedFailure
	def test_merged_qty_is_counted_once(self):
		_s, r = read([HEADER, ["TRK100", "Black", 10, 20, 30, 60], ["TRK100", "Navy", None, 20, 30, 50]], merge=["C2:C3"])
		self.assertEqual(sum(i["qty"] for i in r["items"] if i["size_text"] == "S"), 10)  # today 20

	@unittest.expectedFailure
	def test_size_equal_to_sum_of_others_is_still_a_size(self):
		# L = S + M on both rows by chance, and the file's own Total column is right.
		_s, r = read([HEADER, ["TRK100", "Black", 10, 20, 30, 60], ["TRK100", "Navy", 5, 5, 10, 20]])
		self.assertIn("L", {i["size_text"] for i in r["items"]})
		self.assertEqual(h.total_qty(r["items"]), 80)  # today 40

	def test_total_named_ttl_is_not_a_size(self):
		# L is not the sum of S and M here, so only the TTL name and its sums can mark the total.
		_s, r = read([["Style", "Color", "S", "M", "L", "TTL"], ["TRK100", "Black", 10, 20, 25, 55], ["TRK100", "Navy", 5, 5, 7, 17]])
		self.assertEqual(h.total_qty(r["items"]), 72)
		self.assertEqual({i["size_text"] for i in r["items"]}, {"S", "M", "L"})


# ------------------------------------------------------------------ order safety (D7-D9)


class TestD7DuplicatePO(unittest.TestCase):
	@unittest.expectedFailure
	def test_generate_checks_for_an_order_made_after_the_analysis(self):
		"""Two imports of PO 4501: the first made Customer Order CO-0001 after the second was analyzed. The
		second import's saved existing_customer_order is empty (stale); generate must look again."""
		imp = ch.FakeImport(customer="CUST-1", customer_po_number="4501", status="Matched")
		imp.run_checks = lambda: []  # every check passed when the file was analyzed
		lookups = []

		def get_value(doctype, filters=None, *args, **kwargs):
			lookups.append((doctype, filters))
			if doctype == "Customer Order" and isinstance(filters, dict) and filters.get("customer_po_number") == "4501":
				return "CO-0001"
			return None

		run_step = mock.Mock()
		with ch.patched(ch.generation, get_doc=lambda *a, **k: imp, db=ch.make_db(get_value=get_value, exists=lambda *a, **k: None)), \
			mock.patch.object(ch.generation, "run_step", run_step):
			with self.assertRaises(ch.Thrown):
				ch.generation.generate(imp.name)
		run_step.assert_not_called()

	def test_generate_refuses_when_the_import_already_made_an_order(self):
		imp = ch.FakeImport(customer="CUST-1", customer_po_number="4501", customer_order="CO-0001")
		run_step = mock.Mock()
		with ch.patched(ch.generation, get_doc=lambda *a, **k: imp, db=ch.make_db(exists=lambda *a, **k: True)), \
			mock.patch.object(ch.generation, "run_step", run_step):
			with self.assertRaises(ch.Thrown):
				ch.generation.generate(imp.name)
		run_step.assert_not_called()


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

	@unittest.expectedFailure
	def test_file_total_mismatch_stops_the_order(self):
		imp = complete_import(warnings="Sheet PO row 20: the file's total is 1373 but 1288 was read. Check the rows above it.")
		self.assertTrue(any("1373" in e for e in errors(imp)))

	@unittest.expectedFailure
	def test_row_total_mismatch_stops_the_order(self):
		imp = complete_import(warnings="Sheet PO: the size quantities do not add up to the TOTAL column (row 11: sizes 97, total 120).")
		self.assertTrue(any("row 11" in e for e in errors(imp)))


class TestD9FileChanged(unittest.TestCase):
	@unittest.expectedFailure
	def test_order_is_stopped_when_the_attached_file_is_not_the_one_analyzed(self):
		with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as f:
			f.write(b"the new file")
		self.addCleanup(os.unlink, f.name)
		imp = complete_import(file_hash=hashlib.sha256(b"the analyzed file").hexdigest())
		imp.file_path = lambda: f.name
		self.assertTrue(errors(imp), "no error although the file changed after Analyze")


# ------------------------------------------------------------------ interpretation (D10-D12)


def casual_male_import():
	"""The Casual Male rebuilt file through the controller's extract_rows, with nothing in the system."""
	sheets = h.read_rebuilt("casual_male_E27126-A")
	sheet = sheets[0]
	header = ex.find_header_row(sheet["rows"], ex.size_names([]))
	mappings = [
		{"sheet_name": sheet["name"], "column_letter": c["column"], "header": c["header"],
		 "target": ch.controller.LABEL_BY_TARGET.get(c["target"], ""), "size": c["size"]}
		for c in ex.detect_columns(sheet, header, ex.size_names([]))
	]
	imp = ch.FakeImport(sheets=[{"sheet_name": sheet["name"], "include": 1, "header_row": header + 1}], mappings=mappings)
	with ch.patched(ch.controller):
		imp.extract_rows(sheets)
	return imp


class TestD10OriginalStyle(unittest.TestCase):
	def test_style_is_read_without_the_team(self):
		self.assertEqual({row.style_code for row in casual_male_import().items}, {"NCAAP2193"})

	@unittest.expectedFailure
	def test_original_code_is_kept_on_every_row(self):
		imp = casual_male_import()
		originals = {row.get("original_style_code") for row in imp.items}
		self.assertIn("NCAAP2193GEO", originals)
		self.assertNotIn(None, originals)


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
	def run_fields(self, label, value):
		sheet = {"name": "PO", "rows": [["PO#", "AE45323"], [label, value], [], ["Style", "Color", "S", "M", "Total"], ["A1", "Black", 1, 2, 3]], "merged": 0}
		imp = ch.FakeImport()
		with ch.patched(ch.controller):
			imp.set_document_fields([sheet], {"PO": 3})
		return imp

	def test_clear_date_is_read(self):
		self.assertEqual(self.run_fields("PO Date", "16.07.2026").order_date, datetime.date(2026, 7, 16))

	@unittest.expectedFailure
	def test_ambiguous_date_is_not_chosen_silently(self):
		imp = self.run_fields("PO Date", "05/12/2026")  # 5 Dec or May 12
		self.assertIsNone(imp.order_date)
		self.assertIn("05/12/2026", imp.warnings or "")

	@unittest.expectedFailure
	def test_unreadable_date_is_reported(self):
		imp = self.run_fields("Ship Date", "31/31/2026")
		self.assertIn("31/31/2026", imp.warnings or "")


# ------------------------------------------------------------------ speed, tests, issues, matching (D13-D16)


class TestD13MatchingSpeed(unittest.TestCase):
	@unittest.expectedFailure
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
	@unittest.expectedFailure
	def test_check_rows_carry_sheet_cell_expected_actual_action(self):
		path = os.path.join(DOCTYPE_DIR, "customer_order_import_check", "customer_order_import_check.json")
		with open(path) as f:
			fields = {field["fieldname"] for field in json.load(f)["fields"]}
		self.assertTrue({"sheet", "cell", "expected", "actual", "action", "issue_code"} <= fields)


class TestD16MatchAgain(unittest.TestCase):
	@unittest.expectedFailure
	def test_match_again_does_not_read_the_file(self):
		imp = complete_import()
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
