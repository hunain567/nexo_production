"""Phase 4 on the site's database: aliases saved from the user's decisions, their approval fields and
history, one customer's aliases kept from another's, and a Customer Order made from confirmed matches.

These tests write to the database, inside a transaction that is always rolled back: frappe.db.commit is
replaced for the length of each test by a function that fails the test, and every test ends with
frappe.db.rollback(). Nothing they make is kept. They use the site's own Styles, Colors, Sizes and
Customers and skip when a site has none.

Skipped without a site. Run with:
    bench --site spry.local execute nexo_production.nexo_production.doctype.customer_order_import.tests.run_tests.run_on_site
"""

import unittest
from unittest import mock

from .test_site import site


class CommitDuringTest(AssertionError):
	pass


@unittest.skipUnless(site(), "needs the site: run through bench execute (see run_tests.py)")
class SiteCase(unittest.TestCase):
	def setUp(self):
		import frappe

		self.frappe = frappe
		if not frappe.get_meta("Customer Order Import Alias").has_field("status"):
			self.skipTest("bench migrate has not added the Phase 4 fields yet")
		frappe.db.rollback()  # start from a clean transaction

		def no_commit(*args, **kwargs):
			raise CommitDuringTest("a commit was attempted during a test; nothing may be kept")

		patch = mock.patch.object(frappe.db, "commit", no_commit)
		patch.start()
		self.addCleanup(patch.stop)
		self.addCleanup(frappe.db.rollback)
		from .. import customer_order_import as controller

		self.c = controller
		self.customers = frappe.get_all("Customer", pluck="name", limit=2, order_by="creation asc")
		self.styles = frappe.get_all("Style", pluck="name", limit=2, order_by="creation asc")
		self.colors = frappe.get_all("Color", pluck="name", limit=1, order_by="creation asc")
		self.sizes = frappe.get_all("Size", pluck="name", limit=1, order_by="creation asc")

	def need(self, customers=1, styles=1):
		if len(self.customers) < customers or len(self.styles) < styles:
			self.skipTest(f"the site needs {customers} Customers and {styles} Styles for this test")

	def alias(self, name):
		return self.frappe.get_doc("Customer Order Import Alias", name)


class TestAliasesOnSite(SiteCase):
	def test_confirmed_alias_is_approved_with_who_when_and_where(self):
		self.need()
		result, name, _link = self.c.remember_alias("Style", "COI-TEST-STYLE-1", self.styles[0], self.customers[0], "Confirmed in an Import", None)
		self.assertEqual(result, "saved")
		a = self.alias(name)
		self.assertEqual((a.status, a.source, a.customer, a.link_name, a.confirmed_by), ("Approved", "Confirmed in an Import", self.customers[0], self.styles[0], self.frappe.session.user))
		self.assertIsNotNone(a.confirmed_on)
		self.assertEqual(a.normalized_text, "coi test style 1")

	def test_same_link_again_is_not_a_second_alias(self):
		self.need()
		first = self.c.remember_alias("Style", "COI-TEST-STYLE-2", self.styles[0], self.customers[0])
		again = self.c.remember_alias("Style", "coi test style 2", self.styles[0], self.customers[0])
		self.assertEqual((again[0], again[1]), ("exists", first[1]))

	def test_conflicting_alias_is_not_overwritten(self):
		self.need(styles=2)
		first = self.c.remember_alias("Style", "COI-TEST-STYLE-3", self.styles[0], self.customers[0])
		other = self.c.remember_alias("Style", "COI-TEST-STYLE-3", self.styles[1], self.customers[0])
		self.assertEqual(other, ("conflict", first[1], self.styles[0]))
		self.assertEqual(self.alias(first[1]).link_name, self.styles[0])

	def test_second_approved_alias_entered_by_hand_is_refused(self):
		self.need(styles=2)
		self.c.remember_alias("Style", "COI-TEST-STYLE-4", self.styles[0], self.customers[0])
		doc = self.frappe.get_doc({"doctype": "Customer Order Import Alias", "alias_for": "Style", "text_in_file": "COI-TEST-STYLE-4",
			"link_name": self.styles[1], "customer": self.customers[0]})
		with self.assertRaises(self.frappe.ValidationError):
			doc.insert()

	def test_hand_entered_alias_records_who_entered_it(self):
		self.need()
		doc = self.frappe.get_doc({"doctype": "Customer Order Import Alias", "alias_for": "Style", "text_in_file": "COI-TEST-STYLE-5",
			"link_name": self.styles[0], "customer": self.customers[0]}).insert()
		self.assertEqual((doc.status, doc.source, doc.confirmed_by), ("Approved", "Entered by Hand", self.frappe.session.user))

	def test_disabled_alias_is_not_used_and_its_change_is_in_the_history(self):
		self.need()
		_r, name, _l = self.c.remember_alias("Style", "COI-TEST-STYLE-6", self.styles[0], self.customers[0])
		self.assertIn("coi test style 6", self.c.load_aliases(self.customers[0]).get("Style", {}))
		a = self.alias(name)
		a.status = "Disabled"
		a.save()
		self.assertNotIn("coi test style 6", self.c.load_aliases(self.customers[0]).get("Style", {}))
		versions = self.frappe.get_all("Version", filters={"ref_doctype": "Customer Order Import Alias", "docname": name}, pluck="data")
		self.assertTrue(any('"status"' in v and "Disabled" in v for v in versions), "no history of the change")

	def test_one_customers_alias_is_never_loaded_for_another(self):
		self.need(customers=2)
		self.c.remember_alias("Style", "COI-TEST-STYLE-7", self.styles[0], self.customers[0])
		mine, general, _n = self.c.load_alias_sets(self.customers[0])
		theirs, general2, _n2 = self.c.load_alias_sets(self.customers[1])
		self.assertIn("coi test style 7", mine.get("Style", {}))
		self.assertNotIn("coi test style 7", theirs.get("Style", {}))
		self.assertNotIn("coi test style 7", general2.get("Style", {}))


class TestImportOnSite(SiteCase):
	def make_import(self):
		self.need()
		if not self.colors or not self.sizes:
			self.skipTest("the site needs a Color and a Size")
		doc = self.frappe.get_doc({
			"doctype": "Customer Order Import",
			"import_file": "/private/files/coi-test-not-a-real-file.xlsx",
			"customer": self.customers[0],
			"customer_po_number": "COI-TEST-PO-1",
			"order_date": "2026-12-01",
			"items": [
				{"style_code": "COI-TEST-STYLE-X", "original_style_code": "COI-TEST-STYLE-X-GEO", "color_text": self.colors[0],
					"size_text": self.sizes[0], "qty": 5, "sheet": "PO", "row_no": 5, "source": "C5"},
			],
		})
		doc.insert()
		doc.match_records()
		doc.save()
		return doc

	def line(self, doc, doctype):
		return next(m for m in doc.matches if m.match_for == doctype)

	def test_confirm_saves_the_decision_and_the_alias(self):
		doc = self.make_import()
		style = self.line(doc, "Style")
		self.assertIn(style.decision, ("Suggested", "Not Found"))
		doc.decide_matches([style.name], "Confirmed", self.styles[0])
		doc.reload()
		style = self.line(doc, "Style")
		self.assertEqual((style.decision, style.proposed, style.decided_by), ("Confirmed", self.styles[0], self.frappe.session.user))
		self.assertEqual(doc.items[0].style, self.styles[0])
		self.assertEqual(doc.items[0].original_style_code, "COI-TEST-STYLE-X-GEO")
		alias = self.alias(style.alias)
		self.assertEqual((alias.status, alias.source, alias.source_import, alias.customer), ("Approved", "Confirmed in an Import", doc.name, self.customers[0]))

	def test_reject_saves_nothing(self):
		doc = self.make_import()
		before = self.frappe.db.count("Customer Order Import Alias")
		doc.decide_matches([self.line(doc, "Style").name], "Rejected")
		self.assertEqual(self.frappe.db.count("Customer Order Import Alias"), before)
		doc.reload()
		self.assertEqual(self.line(doc, "Style").decision, "Rejected")
		self.assertIsNone(doc.items[0].style)

	def test_customer_order_is_made_from_the_confirmed_matches(self):
		doc = self.make_import()
		doc.decide_matches([self.line(doc, "Style").name], "Confirmed", self.styles[0])
		doc.reload()
		from .. import generation

		generation.make_order(doc)
		order = self.frappe.get_doc("Customer Order", doc.customer_order)
		self.assertEqual(order.docstatus, 0)  # Draft, as always
		self.assertEqual([(r.style, r.color, r.size, r.qty) for r in order.items], [(self.styles[0], self.colors[0], self.sizes[0], 5)])


if __name__ == "__main__":
	unittest.main()
