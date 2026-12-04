"""Order details written around the table: PO number, customer, order and ship dates.
Ambiguous dates are D12 in test_regressions.py."""

import unittest

from .. import extractor as ex

TABLE = [["Style", "Color", "S", "M", "Total"], ["A1", "Black", 1, 2, 3], ["A1", "Navy", 1, 1, 2]]


def fields(top_rows, table=TABLE):
	rows = top_rows + [[]] + table
	header = len(top_rows) + 1
	sheet = {"name": "PO", "rows": rows, "merged": 0}
	found, _used = ex.find_document_fields(sheet, header)
	if len(found) < 4:
		more, _used = ex.find_document_fields(sheet, len(rows))
		for key, value in more.items():
			found.setdefault(key, value)
	return {key: value for key, (value, _cell) in found.items()}


class TestPONumber(unittest.TestCase):
	def test_value_beside_the_label(self):
		self.assertEqual(fields([["PO#", "AE45323"]])["customer_po_number"], "AE45323")

	def test_value_a_few_cells_to_the_right(self):
		self.assertEqual(fields([["P.O. No:", None, None, "4501-A"]])["customer_po_number"], "4501-A")

	def test_value_under_the_label(self):
		self.assertEqual(fields([["PO Number", "Date"], ["88123", "2026-12-01"]])["customer_po_number"], "88123")

	def test_po_inside_a_sentence(self):
		self.assertEqual(fields([["CM PO# 2139018"]])["customer_po_number"], "2139018")

	def test_address_under_a_title_is_not_a_po(self):
		found = fields([["PURCHASE ORDER"], ["Plot 12, Industrial Area, Sialkot"], ["Order Ref", "ZX-7781"]])
		self.assertEqual(found["customer_po_number"], "ZX-7781")

	def test_a_word_without_a_digit_is_not_a_po(self):
		self.assertNotIn("customer_po_number", fields([["PO#", "PENDING"]]))

	def test_po_checks(self):
		self.assertTrue(ex.is_po_like("AE45323"))
		self.assertTrue(ex.is_po_like("4501-A"))
		self.assertFalse(ex.is_po_like("Plot 12, Industrial Area, Sialkot"))
		self.assertFalse(ex.is_po_like("2026-12-01"))
		self.assertFalse(ex.is_po_like("PENDING"))


class TestCustomer(unittest.TestCase):
	def test_customer_beside_the_label(self):
		self.assertEqual(fields([["Customer", "CASUAL MALE++"]])["customer"], "CASUAL MALE++")

	def test_po_text_is_not_a_customer(self):
		self.assertNotEqual(fields([["Customer", "CM PO# 2139018"]]).get("customer"), "CM PO# 2139018")

	def test_customer_checks(self):
		self.assertTrue(ex.is_name_like("Zeta Retail"))
		self.assertFalse(ex.is_name_like("2026-12-01"))
		self.assertFalse(ex.is_name_like("12345"))


class TestDates(unittest.TestCase):
	def test_order_date(self):
		self.assertEqual(fields([["PO Date", "16.07.2026"]])["order_date"], "16.07.2026")

	def test_label_spelt_wrong(self):
		self.assertEqual(fields([["DELVIERY", "2022-07-30"]])["ship_date"], "2022-07-30")

	def test_word_beside_a_date_label_is_passed_over(self):
		self.assertEqual(fields([["DATE", "SEASON"], ["2022-02-24", "FA22"]])["order_date"], "2022-02-24")

	def test_date_checks(self):
		for text in ("2026-12-01", "16.07.2026", "05/12/2026", "24-Feb-2022", "July 30, 2022"):
			self.assertTrue(ex.is_date_like(text), text)
		for text in ("SEASON", "4501", "FA22"):
			self.assertFalse(ex.is_date_like(text), text)


if __name__ == "__main__":
	unittest.main()
