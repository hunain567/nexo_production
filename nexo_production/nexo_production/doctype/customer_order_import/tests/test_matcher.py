"""matcher: linking the file's text to Style/Team/Color/Size records, and fabrics or accessories to Items."""

import unittest

from ..matcher import DEFAULT_THRESHOLD, composition, match_material, match_name, number_range, score_item


class TestMatchName(unittest.TestCase):
	NAMES = ["Black", "Navy Blue", "S/M", "L-XL", "SUB50284"]

	def test_exact(self):
		self.assertEqual(match_name("SUB50284", self.NAMES), ("SUB50284", "Exact"))

	def test_case_and_signs_ignored(self):
		self.assertEqual(match_name("navy  blue", self.NAMES), ("Navy Blue", "Exact"))
		self.assertEqual(match_name("s m", self.NAMES), ("S/M", "Exact"))

	def test_alias_wins(self):
		self.assertEqual(match_name("NVY", self.NAMES, {"nvy": "Navy Blue"}), ("Navy Blue", "Alias"))

	def test_alias_to_a_record_that_is_gone_is_ignored(self):
		self.assertEqual(match_name("Kelly", self.NAMES, {"kelly": "Kelly Green"}), (None, None))

	def test_close_is_not_linked(self):
		# Two names that look alike may be different products: never linked by similarity.
		self.assertEqual(match_name("SUB50285", self.NAMES), (None, None))
		self.assertEqual(match_name("Blackk", self.NAMES), (None, None))

	def test_two_records_with_the_same_normalized_name(self):
		self.assertEqual(match_name("lxl", ["L-XL", "L/XL"]), (None, None))

	def test_empty(self):
		self.assertEqual(match_name(None, self.NAMES), (None, None))
		self.assertEqual(match_name("", self.NAMES), (None, None))


ITEMS = [
	{"item_code": "FAB-INT140", "item_name": "Interlock 140 GSM Polyester", "gsm": 140, "composition": "100% Polyester"},
	{"item_code": "FAB-INT180", "item_name": "Interlock 180 GSM Polyester", "gsm": 180, "composition": "100% Polyester"},
	{"item_code": "FAB-JRS160", "item_name": "Jersey 160 GSM Cotton", "gsm": 160, "composition": "100% Cotton"},
]


class TestMatchMaterial(unittest.TestCase):
	def fabric(self, text, **kwargs):
		return dict({"material_type": "Fabric", "excel_description": text}, **kwargs)

	def test_exact_item_name(self):
		result = match_material(self.fabric("Interlock 140 GSM Polyester"), ITEMS)
		self.assertEqual((result["status"], result["item"]), ("Exact", "FAB-INT140"))

	def test_alias(self):
		result = match_material(self.fabric("Int 140"), ITEMS, {"int 140": "FAB-INT140"})
		self.assertEqual((result["status"], result["item"]), ("Alias", "FAB-INT140"))

	def test_suggestion_is_never_chosen(self):
		result = match_material(self.fabric("Interlock polyester 180gsm"), ITEMS)
		self.assertIsNone(result["item"])
		self.assertIn(result["status"], ("Suggested", "Ambiguous"))
		self.assertEqual(result["suggestions"][0]["item_code"], "FAB-INT180")
		self.assertIn("GSM matches", result["suggestions"][0]["reasons"])

	def test_gsm_that_differs_lowers_the_score(self):
		fabric = self.fabric("Interlock Polyester", gsm_range=(180, 180))
		self.assertGreater(score_item(fabric, ITEMS[1])[0], score_item(fabric, ITEMS[0])[0])
		self.assertIn("GSM differs", score_item(fabric, ITEMS[0])[1])

	def test_nothing_close(self):
		result = match_material(self.fabric("Woven twill 300 gsm nylon"), ITEMS, threshold=95)
		self.assertEqual((result["status"], result["item"], result["suggestions"]), ("Missing", None, []))

	def test_default_threshold(self):
		self.assertEqual(DEFAULT_THRESHOLD, 60)


class TestReadingSpecs(unittest.TestCase):
	def test_composition(self):
		self.assertEqual(composition("100% Polyester"), {"polyester": 100})
		self.assertEqual(composition("95/5 Poly Spandex"), {"polyester": 95, "spandex": 5})
		self.assertEqual(composition("95% PES 5% EA"), {"polyester": 95, "spandex": 5})
		self.assertEqual(composition("no fibre here"), {})

	def test_number_range(self):
		self.assertEqual(number_range("130-140g"), (130.0, 140.0))
		self.assertEqual(number_range(180), (180.0, 180.0))
		self.assertIsNone(number_range("n/a"))


if __name__ == "__main__":
	unittest.main()
