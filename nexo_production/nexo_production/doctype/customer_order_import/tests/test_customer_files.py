"""Customer files listed in fixtures/registry.json must keep giving the figures checked by hand.

A real file (fixtures/real) is skipped, not failed, until it is added on the machine running the tests;
see fixtures/README.md. Rebuilt copies (fixtures/rebuilt) are always present."""

import json
import os
import unittest
from collections import Counter

from .. import extractor as ex
from . import helpers as h

with open(h.fixture("registry.json")) as f:
	REGISTRY = {entry["id"]: entry for entry in json.load(f)["fixtures"]}


def qty_by_size(items):
	totals = Counter()
	for item in items:
		totals[item["size_text"]] += item["qty"]
	return dict(totals)


def sizes_in_order(items):
	out = []
	for item in items:
		if item["size_text"] not in out:
			out.append(item["size_text"])
	return out


def template_mapping(letters):
	"""{"A": "colorway", "E": "size_qty:S/M", "other": "ignore"} -> the extractor's saved mapping."""
	out = {letter: ("ignore", "") for letter in "ABCDEFGHIJKLMNOPQRSTUVWX"} if letters.get("other") == "ignore" else {}
	for letter, value in letters.items():
		if letter != "other":
			target, _sep, size = value.partition(":")
			out[letter] = (target, size)
	return {"letters": out, "headers": {}}


POWERTEK = REGISTRY["powertek_40309"]
POWERTEK_FILE = h.fixture(POWERTEK["file"])


@unittest.skipUnless(os.path.exists(POWERTEK_FILE), "add fixtures/real/powertek_PO_40309.xlsx (see fixtures/README.md)")
class TestPowertek(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.sheets = h.read_file(POWERTEK_FILE)
		sizes = ex.size_names(["XS", "S", "M", "L", "XL", "2XL"])
		saved = template_mapping(POWERTEK["template_letters"])
		header = POWERTEK["header_row"] - 1
		cls.results = {s["name"]: h.read_sheet(s, sizes, saved, header=header) for s in cls.sheets}
		cls.items = [i for name, r in cls.results.items() if not ex.is_summary_sheet(name) for i in r["items"]]
		cls.expected = POWERTEK["expected"]

	def test_sheets(self):
		self.assertEqual(len(self.sheets), self.expected["sheets"])
		self.assertEqual([s["name"] for s in self.sheets if ex.is_summary_sheet(s["name"])], POWERTEK["summary_sheets"])

	def test_rows_and_total(self):
		self.assertEqual(len(self.items), self.expected["order_rows"])
		self.assertEqual(h.total_qty(self.items), self.expected["total_qty"])

	def test_sizes(self):
		self.assertEqual(sizes_in_order(self.items), self.expected["size_columns"])
		self.assertEqual(qty_by_size(self.items), self.expected["qty_by_size"])

	def test_no_row_read_twice(self):
		self.assertEqual(len(ex.repeated_rows(self.items)), self.expected["repeated_rows"])

	def test_po_of_first_sheet(self):
		self.assertEqual(self.results[self.sheets[0]["name"]]["fields"].get("customer_po_number"), self.expected["customer_po_number_first_sheet"])

	def test_summary_sheet_repeats_the_order(self):
		# The 'Total team' sheet holds the same quantities again: reading it would double the order.
		summary = [i for name, r in self.results.items() if ex.is_summary_sheet(name) for i in r["items"]]
		self.assertGreater(h.total_qty(summary), 0)


class TestKappa(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.entry = REGISTRY["kappa_AE45323"]
		cls.result = h.read_sheet(h.read_rebuilt("kappa_AE45323")[0])
		cls.expected = cls.entry["expected"]

	def test_header_row(self):
		self.assertEqual(self.result["header"] + 1, self.entry["header_row"])

	def test_order_details(self):
		fields = self.result["fields"]
		self.assertEqual(fields["customer_po_number"], self.expected["customer_po_number"])
		self.assertEqual(fields["order_date"], self.expected["order_date"])
		self.assertEqual(fields["customer"], self.expected["customer_text"])

	def test_rows_sizes_and_total(self):
		items = self.result["items"]
		self.assertEqual(len(items), self.expected["order_rows"])
		self.assertEqual(h.total_qty(items), self.expected["total_qty"])
		self.assertEqual(sizes_in_order(items), self.expected["size_columns"])
		self.assertEqual(qty_by_size(items), self.expected["qty_by_size"])

	def test_shipped_columns_are_not_read(self):
		# Shipped sits beside PO Qty under every size; reading it would change every per-size total.
		self.assertEqual(qty_by_size(self.result["items"]), self.expected["qty_by_size"])
		self.assertEqual(self.result["warnings"], self.expected["warnings"])

	def test_style(self):
		self.assertEqual(sorted({i["style_code"] for i in self.result["items"]}), self.expected["styles"])


class TestCasualMale(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.entry = REGISTRY["casual_male_E27126A"]
		cls.result = h.read_sheet(h.read_rebuilt("casual_male_E27126-A")[0])
		cls.expected = cls.entry["expected"]

	def test_header_row(self):
		self.assertEqual(self.result["header"] + 1, self.entry["header_row"])

	def test_order_details(self):
		fields = self.result["fields"]
		self.assertEqual(fields["customer_po_number"], self.expected["customer_po_number"])
		self.assertEqual(fields["order_date"], self.expected["order_date"])
		self.assertEqual(fields["ship_date"], self.expected["ship_date"])
		self.assertEqual(fields["customer"], self.expected["customer_text"])

	def test_big_and_tall_sizes(self):
		self.assertEqual(sizes_in_order(self.result["items"]), self.expected["size_columns"])

	def test_missing_cells_are_reported_not_hidden(self):
		self.assertEqual(h.total_qty(self.result["items"]), self.expected["total_qty_of_this_copy"])
		self.assertTrue(any(self.expected["warning_contains"] in w for w in self.result["warnings"]))

	def test_styles_and_teams(self):
		items = self.result["items"]
		self.assertEqual(sorted({i["style_code"] for i in items}), self.expected["styles_in_file"])
		self.assertEqual(len({i["team_text"] for i in items}), self.expected["teams"])
		self.assertEqual(set(ex.split_style_endings(items).values()), {self.expected["style_after_team_split"]})


if __name__ == "__main__":
	unittest.main()
