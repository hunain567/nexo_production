"""extractor: finding the table, its size columns and the meaning of each column."""

import unittest

from .. import extractor as ex
from . import helpers as h

SIZES = ex.size_names([])


def sheet(rows, name="PO"):
	return {"name": name, "rows": rows, "merged": 0}


def targets(rows, known=None):
	header = ex.find_header_row(rows, SIZES)
	return header, {c["header"]: (c["target"], c["size"]) for c in ex.detect_columns(sheet(rows), header, SIZES, None, known)}


class TestHeaderRow(unittest.TestCase):
	def test_header_below_title_and_order_details(self):
		rows = [["PURCHASE ORDER"], ["PO#", "4501"], [], ["Style", "Color", "S", "M", "L"], ["A1", "Black", 1, 2, 3]]
		self.assertEqual(ex.find_header_row(rows, SIZES), 3)

	def test_no_table(self):
		self.assertIsNone(ex.find_header_row([["Dear supplier,"], ["please find the order attached"]], SIZES))

	def test_row_of_numbers_is_not_a_header(self):
		rows = [["Style", "Color", "28", "30", "32"], ["A1", "Black", 6, 8, 10], ["A2", "Navy", 7, 9, 11]]
		self.assertEqual(ex.find_header_row(rows, SIZES), 0)


class TestSizeColumns(unittest.TestCase):
	def test_letter_sizes(self):
		_h, t = targets([["Style", "Color", "S", "M", "L"], ["A1", "Black", 1, 2, 3]])
		self.assertEqual([t[s] for s in ("S", "M", "L")], [("size_qty", "S"), ("size_qty", "M"), ("size_qty", "L")])

	def test_number_sizes(self):
		_h, t = targets([["Style", "Color", 28, 30, 32], ["A1", "Black", 1, 2, 3], ["A2", "Navy", 4, 5, 6]])
		self.assertEqual([t[s] for s in ("28", "30", "32")], [("size_qty", "28"), ("size_qty", "30"), ("size_qty", "32")])

	def test_unknown_short_sizes_found_from_the_numbers(self):
		_h, t = targets([["Style", "Color", "2XT", "3XT", "4XT", "Total"], ["A1", "Black", 1, 2, 3, 6], ["A2", "Navy", 4, 5, 6, 15]])
		self.assertEqual({t[s][0] for s in ("2XT", "3XT", "4XT")}, {"size_qty"})
		self.assertEqual(t["Total"][0], "ignore")

	def test_empty_size_column_stays_in_the_run(self):
		_h, t = targets([["Style", "Color", 28, 30, 32, 34], ["A1", "Black", 5, None, None, 7], ["A2", "Navy", 4, None, None, 6]])
		self.assertEqual(t["30"][0], "size_qty")
		self.assertEqual(t["32"][0], "size_qty")

	def test_price_beside_sizes_is_never_qty(self):
		_h, t = targets([["Style", "Color", "S", "M", "Unit Price"], ["A1", "Black", 1, 2, 9.5], ["A2", "Navy", 3, 4, 9.5]])
		self.assertEqual(t["Unit Price"][0], "ignore")

	def test_text_column_of_codes_is_not_a_size(self):
		_h, t = targets([["Style", "Color", "S", "M", "ST#"], ["A1", "Black", 1, 2, "PL2596"], ["A2", "Navy", 3, 4, "PL2597"]])
		self.assertNotEqual(t["ST#"][0], "size_qty")


class TestColumnMeaning(unittest.TestCase):
	def test_header_words(self):
		_h, t = targets([["Style #", "Colour", "Team Name", "S", "M"], ["A1", "Black", "LIONS", 1, 2]])
		self.assertEqual((t["Style #"][0], t["Colour"][0], t["Team Name"][0]), ("style_code", "color", "team"))

	def test_unclear_header_named_from_values_in_the_system(self):
		known = {"style_code": {"trk 100", "trk 200"}, "color": {"black", "navy"}, "team": set()}
		_h, t = targets([["Article", "Shade", "S", "M"], ["TRK-100", "Black", 1, 2], ["TRK-200", "Navy", 3, 4]], known)
		self.assertEqual((t["Article"][0], t["Shade"][0]), ("style_code", "color"))

	def test_saved_letter_mapping_wins(self):
		rows = [["Style", "Color", "S", "M"], ["A1", "Black", 1, 2]]
		saved = {"letters": {"B": ("colorway", "")}, "headers": {}}
		cols = {c["column"]: c["target"] for c in ex.detect_columns(sheet(rows), 0, SIZES, saved)}
		self.assertEqual(cols["B"], "colorway")


class TestRows(unittest.TestCase):
	def test_style_written_on_the_first_row_of_a_group_carries_down(self):
		rows = [["Style", "Color", "S", "M"], ["A1", "Black", 1, 2], [None, "Navy", 3, 4]]
		items = h.read_sheet(sheet(rows))["items"]
		self.assertEqual({(i["style_code"], i["color_text"]) for i in items}, {("A1", "Black"), ("A1", "Navy")})

	def test_summary_sheet_names(self):
		self.assertTrue(ex.is_summary_sheet("Total team"))
		self.assertTrue(ex.is_summary_sheet("Summary"))
		self.assertFalse(ex.is_summary_sheet("P TEK"))

	def test_same_row_in_two_sheets_is_reported(self):
		item = {"style_code": "A1", "colorway": None, "team_text": "LIONS", "color_text": "Black", "size_text": "S", "sheet": "x", "source": "C5", "qty": 1}
		repeats = ex.repeated_rows([dict(item, sheet="P1"), dict(item, sheet="P2")])
		self.assertEqual(len(repeats), 1)


if __name__ == "__main__":
	unittest.main()
