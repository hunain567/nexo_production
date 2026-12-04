"""Read-only checks that need the site: the DocTypes the import relies on, as installed.

Skipped without a site. Run with:
    bench --site spry.local execute nexo_production.nexo_production.doctype.customer_order_import.tests.run_tests.run_on_site
Nothing here writes to the database.
"""

import unittest


def site():
	try:
		import frappe

		return getattr(frappe.local, "site", None) and frappe
	except Exception:
		return None


@unittest.skipUnless(site(), "needs the site: run through bench execute (see run_tests.py)")
class TestInstalledDocTypes(unittest.TestCase):
	def setUp(self):
		self.frappe = site()

	def fields(self, doctype):
		return {f.fieldname for f in self.frappe.get_meta(doctype).fields}

	def test_import_fields(self):
		self.assertTrue({"import_file", "file_hash", "customer_po_number", "plan_production", "keep_style_codes",
			"allow_duplicate_po", "create_missing_teams", "items", "checks", "warnings"} <= self.fields("Customer Order Import"))

	def test_item_fields(self):
		self.assertTrue({"style_code", "style", "team_text", "team", "color_text", "color", "size_text", "size", "qty", "sheet", "row_no", "source"}
			<= self.fields("Customer Order Import Item"))

	def test_alias_can_hold_customers(self):
		options = self.frappe.get_meta("Customer Order Import Alias").get_field("alias_for").options.split("\n")
		self.assertTrue({"Item", "Style", "Team", "Color", "Size", "Customer"} <= set(options))

	def test_customer_order_has_the_fields_generation_fills(self):
		self.assertTrue({"customer", "customer_po_number", "order_date", "ship_date", "items"} <= self.fields("Customer Order"))
		self.assertTrue({"style", "colorway", "team", "color", "size", "qty"} <= self.fields("Customer Order Item"))

	@unittest.expectedFailure
	def test_d15_check_rows_are_structured(self):
		self.assertTrue({"sheet", "cell", "expected", "actual", "action", "issue_code"} <= self.fields("Customer Order Import Check"))
