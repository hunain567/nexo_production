"""The file's own totals are used to check what was read: row totals, total rows, and what is not a quantity.
That a mismatch stops the order is D8 in test_regressions.py."""

import unittest

from . import helpers as h


def read(rows):
	return h.read_sheet({"name": "PO", "rows": rows, "merged": 0})


HEADER = ["Style", "Color", "S", "M", "L", "Total"]


class TestTotals(unittest.TestCase):
	def test_rows_that_add_up_give_no_warning(self):
		r = read([HEADER, ["A1", "Black", 1, 2, 3, 6], ["A1", "Navy", 4, 5, 6, 15], ["TOTAL", None, 5, 7, 9, 21]])
		self.assertEqual(h.total_qty(r["items"]), 21)
		self.assertEqual(r["warnings"], [])

	def test_row_that_does_not_add_up_is_named(self):
		r = read([HEADER, ["A1", "Black", 1, 2, 3, 6], ["A1", "Navy", 4, 5, 6, 99], ["A1", "Red", 1, 1, 1, 3]])
		self.assertTrue(any("row 3: sizes 15, total 99" in w for w in r["warnings"]), r["warnings"])

	def test_total_row_that_does_not_match_is_named(self):
		r = read([HEADER, ["A1", "Black", 1, 2, 3, 6], ["A1", "Navy", 4, 5, 6, 15], ["TOTAL", None, 5, 7, 9, 30]])
		self.assertTrue(any("the file's total is 30 but 21 was read" in w for w in r["warnings"]), r["warnings"])

	def test_total_row_is_not_an_order_row(self):
		r = read([HEADER, ["A1", "Black", 1, 2, 3, 6], ["Grand Total", None, 1, 2, 3, 6]])
		self.assertEqual(len(r["items"]), 3)
		self.assertNotIn("Grand Total", {i["style_code"] for i in r["items"]})


class TestQuantities(unittest.TestCase):
	def test_empty_and_zero_cells_make_no_row(self):
		r = read([HEADER, ["A1", "Black", 0, None, 3, 3]])
		self.assertEqual([(i["size_text"], i["qty"]) for i in r["items"]], [("L", 3)])

	def test_text_in_a_size_cell_is_listed_not_read(self):
		r = read([HEADER, ["A1", "Black", "TBA", 2, 3, 5], ["A1", "Navy", 1, 1, 1, 3]])
		self.assertEqual(h.total_qty(r["items"]), 8)
		self.assertTrue(any(u["cell_value"] == "TBA" for u in r["unmapped"]))

	def test_decimal_qty_is_kept_for_the_controller_to_report(self):
		r = read([HEADER, ["A1", "Black", 1.5, 2, 3, 6.5], ["A1", "Navy", 1, 1, 1, 3]])
		self.assertIn(1.5, [i["qty"] for i in r["items"]])

	def test_negative_qty_is_kept_so_the_checks_can_stop_it(self):
		# The extractor passes -5 on unchanged; run_checks turns it into an Error (next test).
		r = read([HEADER, ["A1", "Black", -5, 2, 3, 0], ["A1", "Navy", 1, 1, 1, 3]])
		self.assertIn(-5, [i["qty"] for i in r["items"]])


class TestChecks(unittest.TestCase):
	"""The controller's run_checks, without a site (see controller_harness.py)."""

	def checks(self, qty):
		from . import controller_harness as ch

		item = {"idx": 1, "style": "A1", "style_code": "A1", "size": "S", "size_text": "S", "color": "Black",
			"color_text": "Black", "team": None, "team_text": None, "colorway": None, "qty": qty}
		imp = ch.FakeImport(customer="C1", customer_po_number="4501", order_date="2026-12-01", items=[item])
		with ch.patched(ch.controller):
			return [c["message"] for c in imp.run_checks()]

	def test_negative_qty_stops_the_order(self):
		self.assertIn("Row #1: Qty must be more than 0.", self.checks(-5))

	def test_zero_qty_stops_the_order(self):
		self.assertIn("Row #1: Qty must be more than 0.", self.checks(0))

	def test_positive_qty_passes(self):
		self.assertEqual(self.checks(5), [])


if __name__ == "__main__":
	unittest.main()
