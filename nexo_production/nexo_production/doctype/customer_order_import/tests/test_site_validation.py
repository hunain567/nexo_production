"""Phase 5 on the site's database: Generate refuses a PO that already has a Customer Order (written
differently), a second Generate of the same import, and a PO another connection is making right now; the
database lock is released when the transaction ends; the Checks are saved with their structure; an
acceptance of quantity differences is saved with who and when.

Like test_site_matching, these tests write inside a transaction that is always rolled back:
frappe.db.commit fails the test, and every test ends with frappe.db.rollback(). Nothing is kept. The
second connection (to hold a lock like another user would) only takes and frees a named lock.

Skipped without a site. Run with:
    bench --site spry.local execute nexo_production.nexo_production.doctype.customer_order_import.tests.run_tests.run_on_site
"""

import unittest

from .test_site import site
from .test_site_matching import SiteCase


def second_connection(frappe):
	"""Another connection to the site's database, as another user's request would have; None if it
	can't be opened here."""
	try:
		import pymysql

		conf = frappe.conf
		args = {"user": conf.db_user or conf.db_name, "password": conf.db_password, "database": conf.db_name}
		if conf.db_socket:
			args["unix_socket"] = conf.db_socket
		else:
			args.update(host=conf.db_host or "127.0.0.1", port=int(conf.db_port or 3306))
		return pymysql.connect(**args)
	except Exception:
		return None


@unittest.skipUnless(site(), "needs the site: run through bench execute (see run_tests.py)")
class GenerateOnSite(SiteCase):
	def setUp(self):
		super().setUp()
		if not self.frappe.get_meta("Customer Order Import Check").has_field("issue_code"):
			self.skipTest("bench migrate has not added the Phase 5 fields yet")
		from .. import generation

		self.g = generation
		self.need()
		if not self.colors or not self.sizes:
			self.skipTest("the site needs a Color and a Size")

	def make_import(self, po="COI-TEST-PO-5", qty=5):
		doc = self.frappe.get_doc({
			"doctype": "Customer Order Import",
			"import_file": "/private/files/coi-test-not-a-real-file.xlsx",
			"customer": self.customers[0],
			"customer_po_number": po,
			"order_date": "2026-12-01",
			"items": [
				{"style_code": "COI-TEST-STYLE", "style": self.styles[0], "color_text": self.colors[0], "color": self.colors[0],
					"size_text": self.sizes[0], "size": self.sizes[0], "qty": qty, "sheet": "PO", "row_no": 5, "source": "C5"},
			],
		})
		doc.insert()
		doc.learn = lambda: None  # learning from matches is tested in test_site_matching
		return doc

	def generate(self, doc):
		get_doc = self.frappe.get_doc

		def same_object(*args, **kwargs):
			# the test's own import object (with learn turned off); anything else, e.g. a Comment, as usual
			if args[:2] == ("Customer Order Import", doc.name):
				return doc
			return get_doc(*args, **kwargs)

		from unittest import mock

		with mock.patch.object(self.g.frappe, "get_doc", same_object), mock.patch.object(self.g.frappe, "msgprint", lambda *a, **k: None):
			return self.g.generate(doc.name)

	def orders(self):
		return self.frappe.db.count("Customer Order")

	def comments(self, doc):
		return self.frappe.get_all("Comment", filters={"reference_doctype": "Customer Order Import", "reference_name": doc.name,
			"comment_type": "Info"}, pluck="content")

	def test_po_with_an_order_already_is_refused_and_recorded(self):
		first = self.make_import("COI-TEST-PO-5")
		made = self.generate(first)
		order = self.frappe.get_doc("Customer Order", made)
		self.assertEqual((order.docstatus, order.status), (0, "Draft"))

		second = self.make_import(" po# COI-TEST-PO-5 ")
		before = self.orders()
		result = self.generate(second)
		self.assertEqual((result["blocked"], result["code"]), (1, "GEN_CHECKS_FAILED"))
		self.assertTrue(any(made in r for r in result["reasons"]), result)
		self.assertEqual(self.orders(), before)
		self.assertTrue(any(c.startswith("Generate stopped") for c in self.comments(second)))

	def test_second_generate_of_the_same_import(self):
		doc = self.make_import("COI-TEST-PO-6")
		made = self.generate(doc)
		before = self.orders()
		result = self.generate(doc)
		self.assertEqual(result["code"], "GEN_ALREADY_MADE")
		self.assertEqual(self.orders(), before)
		self.assertEqual(self.frappe.db.get_value("Customer Order Import", doc.name, "customer_order"), made)

	def test_po_locked_by_another_connection(self):
		other = second_connection(self.frappe)
		if not other:
			self.skipTest("a second database connection can't be opened from here")
		self.addCleanup(other.close)
		doc = self.make_import("COI-TEST-PO-7")
		lock = self.g.order_lock_name(doc.customer, doc.customer_po_number)
		with other.cursor() as cur:
			cur.execute("select get_lock(%s, 0)", (lock,))
			self.assertEqual(cur.fetchone()[0], 1)
		before = self.orders()
		from unittest import mock

		with mock.patch.object(self.g, "LOCK_WAIT", 1):  # Generate waits this long for the other request
			result = self.generate(doc)
		self.assertEqual(result["code"], "GEN_IN_PROGRESS")
		self.assertEqual(self.orders(), before)
		with other.cursor() as cur:
			cur.execute("select release_lock(%s)", (lock,))

	def test_lock_is_freed_when_the_transaction_ends(self):
		other = second_connection(self.frappe)
		if not other:
			self.skipTest("a second database connection can't be opened from here")
		self.addCleanup(other.close)
		doc = self.make_import("COI-TEST-PO-8")
		lock = self.g.order_lock_name(doc.customer, doc.customer_po_number)
		self.generate(doc)
		with other.cursor() as cur:
			cur.execute("select is_free_lock(%s)", (lock,))
			self.assertEqual(cur.fetchone()[0], 0)  # held by this transaction
		self.frappe.db.rollback()
		with other.cursor() as cur:
			cur.execute("select is_free_lock(%s)", (lock,))
			self.assertEqual(cur.fetchone()[0], 1)

	def test_checks_are_saved_with_their_structure(self):
		doc = self.make_import("COI-TEST-PO-9", qty=0)
		doc.validate_import()
		rows = self.frappe.get_all("Customer Order Import Check", filters={"parent": doc.name},
			fields=["level", "issue_code", "blocks_generation", "category", "item_row", "actual"])
		qty = [r for r in rows if r.issue_code == "ITEMS_QTY_NOT_POSITIVE"]
		self.assertEqual(len(qty), 1, rows)
		self.assertEqual((qty[0].level, qty[0].blocks_generation, qty[0].item_row, qty[0].actual), ("Critical", 1, 1, "0"))
		self.assertTrue(any(c.startswith("Validated:") for c in self.comments(doc)))

	def test_acceptance_is_saved_with_who_and_when(self):
		doc = self.make_import("COI-TEST-PO-10")
		doc.read_issues = '[{"message": "Sheet PO: the size quantities do not add up to the TOTAL column (row 5: sizes 5, total 6).", ' \
			'"code": "QTY_SIZE_TOTAL_MISMATCH", "level": "Critical", "sheet": "PO", "row_no": 5}]'
		doc.save()
		doc.accept_quantity_differences("Customer confirmed the total is wrong")
		saved = self.frappe.db.get_value("Customer Order Import", doc.name,
			["accepted_mismatch_reason", "mismatch_accepted_by", "mismatch_accepted_on"], as_dict=True)
		self.assertEqual(saved.accepted_mismatch_reason, "Customer confirmed the total is wrong")
		self.assertEqual(saved.mismatch_accepted_by, self.frappe.session.user)
		self.assertIsNotNone(saved.mismatch_accepted_on)
		self.assertTrue(any(c.startswith("Quantity differences accepted") for c in self.comments(doc)))


if __name__ == "__main__":
	unittest.main()
