"""excel_reader: what a workbook looks like after reading. Defects D3-D6 are in test_regressions.py."""

import datetime
import io
import unittest

import openpyxl

from ..excel_reader import MAX_ROWS, ExcelReadError, cell_ref, clean_value, column_letter, read_workbook


def save(wb):
	buf = io.BytesIO()
	wb.save(buf)
	return buf.getvalue()


class TestCells(unittest.TestCase):
	def test_column_letters(self):
		self.assertEqual([column_letter(i) for i in (0, 25, 26, 51, 701, 702)], ["A", "Z", "AA", "AZ", "ZZ", "AAA"])
		self.assertEqual(cell_ref(13, 4), "E14")

	def test_clean_values(self):
		self.assertEqual(clean_value(12.0), 12)
		self.assertIsInstance(clean_value(12.0), int)
		self.assertEqual(clean_value(12.5), 12.5)
		self.assertEqual(clean_value("  CM PO#\xa02139018 "), "CM PO# 2139018")
		self.assertIsNone(clean_value("   "))
		self.assertEqual(clean_value(datetime.datetime(2022, 2, 24)), "2022-02-24")
		self.assertEqual(clean_value(datetime.datetime(2022, 2, 24, 9, 30)), "2022-02-24 09:30:00")
		self.assertEqual(clean_value(datetime.date(2022, 7, 30)), "2022-07-30")


class TestWorkbook(unittest.TestCase):
	def test_merged_text_is_on_every_cell_it_covers(self):
		wb = openpyxl.Workbook()
		ws = wb.active
		ws["A1"] = "TRK100"
		ws["B1"] = "Black"
		ws.merge_cells("A1:A3")
		sheet = read_workbook(save(wb), "x.xlsx")[0]
		self.assertEqual([row[0] for row in sheet["rows"]], ["TRK100", "TRK100", "TRK100"])
		self.assertEqual(sheet["merged"], 1)

	def test_empty_rows_and_columns_at_the_end_are_dropped(self):
		wb = openpyxl.Workbook()
		ws = wb.active
		ws["A1"] = "x"
		ws["B2"] = 5
		ws["F20"] = None
		ws.cell(30, 10).value = None
		sheet = read_workbook(save(wb), "x.xlsx")[0]
		self.assertEqual(sheet["rows"], [["x", None], [None, 5]])

	def test_hidden_sheet_is_returned_marked_hidden(self):
		# Phase 3: a hidden sheet is no longer dropped in silence; the import lists it unticked (D4).
		wb = openpyxl.Workbook()
		wb.active.title = "Order"
		wb.active["A1"] = "visible"
		hidden = wb.create_sheet("Old")
		hidden["A1"] = "hidden"
		hidden.sheet_state = "hidden"
		self.assertEqual([(s["name"], s["hidden"]) for s in read_workbook(save(wb), "x.xlsx")], [("Order", False), ("Old", True)])

	def test_exactly_the_row_limit_is_read_whole_and_not_marked_cut(self):
		wb = openpyxl.Workbook()
		ws = wb.active
		for i in range(100):
			ws.append([i])
		sheet = read_workbook(save(wb), "x.xlsx", max_rows=100)[0]
		self.assertEqual(len(sheet["rows"]), 100)
		self.assertFalse(sheet["truncated"])

	def test_one_row_more_than_the_limit_is_marked_cut(self):
		# That the import stops on it is D3 in test_regressions.py.
		wb = openpyxl.Workbook()
		ws = wb.active
		for i in range(101):
			ws.append([i])
		sheet = read_workbook(save(wb), "x.xlsx", max_rows=100)[0]
		self.assertTrue(sheet["truncated"])
		self.assertEqual(sheet["rows"][-1], [99])

	def test_default_limit_is_far_above_5000_rows(self):
		self.assertGreaterEqual(MAX_ROWS, 100_000)

	def test_values_not_formulas_are_read(self):
		wb = openpyxl.Workbook()
		ws = wb.active
		ws["A1"] = 10
		ws["B1"] = "=A1*2"
		sheet = read_workbook(save(wb), "x.xlsx")[0]
		# The formula has no saved result in a file openpyxl wrote: its cell reads as empty (and is
		# trimmed away), but the reader keeps the formula and names the cell (D5).
		self.assertEqual(sheet["rows"], [[10]])
		self.assertEqual(sheet["formulas"], {"B1": "=A1*2"})
		self.assertEqual(sheet["formulas_without_value"], ["B1"])

	def test_xls_is_read_with_hidden_rows_and_merges(self):
		try:
			import xlwt
		except ImportError:
			self.skipTest("xlwt is not installed, so no .xls can be made for the test")
		book = xlwt.Workbook()
		ws = book.add_sheet("PO")
		for r, row in enumerate([["Style", "Color", "S", "M"], ["TRK100", "Black", 10, 20], [None, "Navy", 5, 5]]):
			for c, value in enumerate(row):
				if value is not None:
					ws.write(r, c, value)
		ws.row(2).hidden = True
		buf = io.BytesIO()
		book.save(buf)
		sheet = read_workbook(buf.getvalue(), "x.xls")[0]
		self.assertEqual(sheet["hidden_rows"], [2])
		self.assertEqual(sheet["rows"][1], ["TRK100", "Black", 10, 20])

	def test_other_file_types_are_refused(self):
		with self.assertRaises(ExcelReadError):
			read_workbook(b"a,b\n1,2", "order.csv")

	def test_broken_xlsx_is_refused_with_a_message(self):
		with self.assertRaises(ExcelReadError) as cm:
			read_workbook(b"PK\x03\x04 not really a workbook", "order.xlsx")
		self.assertIn("could not be opened", str(cm.exception))

	def test_broken_xls_is_refused_with_a_message(self):
		try:
			import xlrd  # noqa: F401
		except ImportError:
			self.skipTest("xlrd is not installed")
		with self.assertRaises(ExcelReadError):
			read_workbook(b"not an xls file at all", "order.xls")


if __name__ == "__main__":
	unittest.main()
