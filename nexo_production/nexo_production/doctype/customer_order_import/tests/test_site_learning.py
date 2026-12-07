"""Learning Phase 1 on the site's database: learning events with who, when and why, no duplicate for a
retried action, approved mappings only from explicit decisions, one customer's knowledge kept from
another's, general against customer-specific mappings, conflicts, disable and enable, correction with its
history, permissions, locks, the feedback captured from the import's own actions, and the existing import,
matching and Customer Order generation unchanged.

Like test_site_matching, these tests write inside a transaction that is always rolled back:
frappe.db.commit fails the test, and every test ends with frappe.db.rollback(). Nothing is kept. They use
the site's own Customers, Styles, Colors and Sizes and skip when a site has too few.

Skipped without a site. Run with:
    bench --site spry.local execute nexo_production.nexo_production.doctype.customer_order_import.tests.run_tests.run_on_site
"""

import json
import unittest
from unittest import mock

from .test_site import site
from .test_site_matching import SiteCase
from .test_site_validation import second_connection

EVENT = "Customer Order Import Learning Event"
ALIAS = "Customer Order Import Alias"
TEST_USER = "coi-learning-test@example.com"


@unittest.skipUnless(site(), "needs the site: run through bench execute (see run_tests.py)")
class LearningCase(SiteCase):
	def setUp(self):
		super().setUp()
		if not self.frappe.db.exists("DocType", EVENT) or not self.frappe.get_meta(ALIAS).has_field("times_confirmed"):
			self.skipTest("bench migrate has not added the Learning Phase 1 DocType and fields yet")
		from .. import learning

		self.l = learning
		self.addCleanup(self.frappe.set_user, self.frappe.session.user)

	# ------------------------------------------------------------ helpers

	def events(self, **filters):
		return self.frappe.get_all(EVENT, filters=filters, fields=["*"], order_by="creation asc")

	def make_import(self, customer=None, style_text="COI-LEARN-STYLE-X", po="COI-LEARN-PO-1"):
		self.need()
		if not self.colors or not self.sizes:
			self.skipTest("the site needs a Color and a Size")
		doc = self.frappe.get_doc({
			"doctype": "Customer Order Import",
			"import_file": "/private/files/coi-test-not-a-real-file.xlsx",
			"customer": customer or self.customers[0],
			"customer_po_number": po,
			"order_date": "2026-12-01",
			"items": [{"style_code": style_text, "color_text": self.colors[0], "size_text": self.sizes[0], "qty": 5,
				"sheet": "PO", "row_no": 5, "source": "C5"}],
		})
		doc.insert()
		doc.match_records()
		doc.save()
		return doc

	def line(self, doc, doctype="Style"):
		return next(m for m in doc.matches if m.match_for == doctype)

	def sales_user(self):
		"""A user with Sales User only (read and write on imports and aliases, not a manager)."""
		if not self.frappe.db.exists("User", TEST_USER):
			user = self.frappe.get_doc({"doctype": "User", "email": TEST_USER, "first_name": "COI Learning Test",
				"send_welcome_email": 0, "user_type": "System User", "roles": [{"role": "Sales User"}]})
			user.flags.no_welcome_mail = True
			user.insert(ignore_permissions=True)
		return TEST_USER


class TestLearningEvents(LearningCase):
	def test_event_is_written_with_the_servers_user_time_and_status(self):
		self.need()
		name, created = self.l.record("Match Confirmed", "Import Review", mapping_type="Style", customer=self.customers[0],
			text="COI-LEARN-1", suggested=self.styles[0], chosen=self.styles[0], link_doctype="Style", record_name=self.styles[0])
		self.assertTrue(created)
		e = self.frappe.get_doc(EVENT, name)
		self.assertEqual((e.event_type, e.learning_status, e.customer, e.user, e.decision_source),
			("Match Confirmed", "Approved for Learning", self.customers[0], self.frappe.session.user, "Import Review"))
		self.assertEqual((e.text_in_file, e.normalized_text, e.record), ("COI-LEARN-1", "coi learn 1", self.styles[0]))
		self.assertIsNotNone(e.event_time)
		self.assertTrue(e.event_key)

	def test_retried_action_is_one_event(self):
		self.need()
		args = dict(mapping_type="Style", customer=self.customers[0], text="COI-LEARN-2", suggested=None, chosen=self.styles[0])
		first = self.l.record("Alternative Chosen", "Import Review", **args)
		again = self.l.record("Alternative Chosen", "Import Review", **args)
		self.assertEqual((again[0], again[1]), (first[0], False))
		self.assertEqual(len(self.events(normalized_text="coi learn 2")), 1)

	def test_same_action_written_by_two_requests_at_once_is_one_event(self):
		self.need()
		args = dict(mapping_type="Style", customer=self.customers[0], text="COI-LEARN-3", chosen=self.styles[0])
		first, _c = self.l.record("Match Confirmed", "Import Review", **args)
		real_get_value = self.frappe.db.get_value

		def blind(doctype, *a, **k):  # the second request looks before the first one's row is there
			return None if doctype == EVENT else real_get_value(doctype, *a, **k)

		with mock.patch.object(self.frappe.db, "get_value", blind):
			name, created = self.l.record("Match Confirmed", "Import Review", **args)
		self.assertFalse(created)
		self.assertEqual(len(self.events(normalized_text="coi learn 3")), 1)

	def test_status_follows_the_event_type_and_cant_be_chosen(self):
		self.need()
		doc = self.frappe.get_doc({"doctype": EVENT, "event_type": "Match Rejected", "learning_status": "Approved for Learning",
			"event_key": "x" * 40, "decision_source": "Import Review"})
		doc.flags.from_learning_service = True
		with self.assertRaises(self.frappe.ValidationError):
			doc.insert(ignore_permissions=True)

	def test_event_is_never_changed_or_deleted(self):
		self.need()
		name, _c = self.l.record("Match Rejected", "Import Review", mapping_type="Style", customer=self.customers[0], text="COI-LEARN-4")
		e = self.frappe.get_doc(EVENT, name)
		e.note = "changed"
		with self.assertRaises(self.frappe.PermissionError):
			e.save(ignore_permissions=True)
		with self.assertRaises(self.frappe.PermissionError):
			self.frappe.delete_doc(EVENT, name, ignore_permissions=True)

	def test_event_of_an_import_must_name_that_imports_customer(self):
		self.need(customers=2)
		doc = self.make_import()
		with self.assertRaises(self.frappe.ValidationError):
			self.l.record("Match Confirmed", "Import Review", mapping_type="Style", customer=self.customers[1],
				import_name=doc.name, text="COI-LEARN-5")


class TestApprovedLearning(LearningCase):
	def test_confirmed_choice_makes_an_approved_mapping_with_its_origin(self):
		doc = self.make_import()
		doc.decide_matches([self.line(doc).name], "Confirmed", self.styles[0])
		doc.reload()
		line = self.line(doc)
		alias = self.alias(line.alias)
		self.assertEqual((alias.status, alias.customer, alias.source_import, alias.times_confirmed, alias.confidence),
			("Approved", self.customers[0], doc.name, 1, "Confirmed Once"))
		decisions = self.events(customer_order_import=doc.name, event_type="Alternative Chosen")
		self.assertEqual(len(decisions), 1)
		self.assertEqual((decisions[0].learning_status, decisions[0].chosen, decisions[0].user),
			("Approved for Learning", self.styles[0], self.frappe.session.user))
		learned = self.events(alias=alias.name, event_type="Mapping Learned")
		self.assertEqual([(e.customer_order_import, e.learning_status) for e in learned], [(doc.name, "Approved for Learning")])

	def test_confirming_a_proposed_match_is_recorded(self):
		self.need()
		doc = self.make_import(style_text=self.styles[0].lower())
		line = self.line(doc)
		self.assertEqual(line.decision, "Linked by Rule")
		doc.decide_matches([line.name], "Confirmed")
		events = self.events(customer_order_import=doc.name, event_type="Match Confirmed")
		self.assertEqual([(e.suggested, e.chosen) for e in events], [(self.styles[0], self.styles[0])])

	def test_rejected_suggestion_is_never_learned(self):
		doc = self.make_import()
		before = self.frappe.db.count(ALIAS)
		doc.decide_matches([self.line(doc).name], "Rejected")
		doc.reload()
		doc.save_matches()
		self.assertEqual(self.frappe.db.count(ALIAS), before)
		events = self.events(customer_order_import=doc.name, event_type="Match Rejected")
		self.assertEqual([e.learning_status for e in events], ["Not Approved"])

	def test_left_unmatched_is_never_learned(self):
		doc = self.make_import()
		before = self.frappe.db.count(ALIAS)
		doc.decide_matches([self.line(doc).name], "Left Unmatched")
		self.assertEqual(self.frappe.db.count(ALIAS), before)
		self.assertEqual([e.learning_status for e in self.events(customer_order_import=doc.name, event_type="Left Unmatched")], ["Not Approved"])

	def test_unconfirmed_suggestion_is_never_learned(self):
		doc = self.make_import()
		self.assertIn(self.line(doc).decision, ("Suggested", "Not Found"))
		before = self.frappe.db.count(ALIAS)
		doc.save_matches()  # what making the Customer Order learns
		self.assertEqual(self.frappe.db.count(ALIAS), before)
		self.assertFalse(self.events(customer_order_import=doc.name, learning_status="Approved for Learning"))

	def test_confirmation_in_another_import_counts_without_changing_approval(self):
		self.need()
		first = self.make_import(po="COI-LEARN-PO-A")
		first.decide_matches([self.line(first).name], "Confirmed", self.styles[0])
		alias_name = self.line(self.frappe.get_doc("Customer Order Import", first.name)).alias
		second = self.make_import(po="COI-LEARN-PO-B")
		# The alias now links it on its own; the user confirms it again.
		self.assertEqual(self.line(second).decision, "Linked by Rule")
		second.decide_matches([self.line(second).name], "Confirmed")
		result = self.c.remember_alias("Style", "COI-LEARN-STYLE-X", self.styles[0], self.customers[0], "Confirmed in an Import", second.name)
		self.assertEqual(result[0], "exists")
		again = self.c.remember_alias("Style", "COI-LEARN-STYLE-X", self.styles[0], self.customers[0], "Confirmed in an Import", second.name)
		alias = self.alias(alias_name)
		self.assertEqual((alias.times_confirmed, alias.confidence, alias.status), (2, "Confirmed in Several Imports", "Approved"))
		self.assertEqual(again[0], "exists")
		self.assertEqual(len(self.events(alias=alias_name, event_type="Mapping Confirmed Again")), 1)

	def test_use_counts_once_per_import_and_never_approves(self):
		self.need()
		_r, name, _l = self.c.remember_alias("Style", "COI-LEARN-USED", self.styles[0], self.customers[0], "Confirmed in an Import")
		doc = self.make_import(style_text="COI-LEARN-USED")
		self.assertEqual((self.line(doc).decision, self.line(doc).alias), ("Linked by Rule", name))
		doc.match_records()
		doc.match_records()
		alias = self.alias(name)
		self.assertEqual(alias.usage_count, 1)
		self.assertIsNotNone(alias.last_used_on)
		self.assertEqual((alias.times_confirmed, alias.confidence), (1, "Confirmed Once"))
		used = self.events(alias=name, event_type="Mapping Used")
		self.assertEqual([(e.customer_order_import, e.learning_status) for e in used], [(doc.name, "Recorded Only")])


class TestCustomerIsolation(LearningCase):
	def test_customer_a_learning_is_not_used_for_customer_b(self):
		self.need(customers=2)
		a = self.make_import(customer=self.customers[0], style_text="COI-LEARN-ISO", po="COI-LEARN-PO-ISO-A")
		a.decide_matches([self.line(a).name], "Confirmed", self.styles[0])
		mine, general, _n = self.l.approved_mappings(self.customers[0])
		theirs, general_b, _n2 = self.l.approved_mappings(self.customers[1])
		self.assertEqual(mine.get("Style", {}).get("coi learn iso"), self.styles[0])
		self.assertNotIn("coi learn iso", theirs.get("Style", {}))
		self.assertNotIn("coi learn iso", general_b.get("Style", {}))
		b = self.make_import(customer=self.customers[1], style_text="COI-LEARN-ISO", po="COI-LEARN-PO-ISO-B")
		self.assertNotEqual(self.line(b).decision, "Linked by Rule")
		self.assertIsNone(b.items[0].style)

	def test_customer_b_learning_is_not_used_for_customer_a(self):
		self.need(customers=2, styles=2)
		b = self.make_import(customer=self.customers[1], style_text="COI-LEARN-ISO-B", po="COI-LEARN-PO-ISO-C")
		b.decide_matches([self.line(b).name], "Confirmed", self.styles[1])
		a = self.make_import(customer=self.customers[0], style_text="COI-LEARN-ISO-B", po="COI-LEARN-PO-ISO-D")
		self.assertNotEqual(self.line(a).decision, "Linked by Rule")
		self.assertNotIn("coi learn iso b", self.l.approved_mappings(self.customers[0])[0].get("Style", {}))

	def test_general_and_customer_mappings_are_kept_apart(self):
		self.need(customers=2, styles=2)
		general = self.frappe.get_doc({"doctype": ALIAS, "alias_for": "Style", "text_in_file": "COI-LEARN-GEN", "link_name": self.styles[0]}).insert()
		self.assertIsNone(general.customer)
		_r, specific, _l = self.c.remember_alias("Style", "COI-LEARN-GEN", self.styles[1], self.customers[0], "Confirmed in an Import")
		a = self.make_import(customer=self.customers[0], style_text="COI-LEARN-GEN", po="COI-LEARN-PO-GEN-A")
		b = self.make_import(customer=self.customers[1], style_text="COI-LEARN-GEN", po="COI-LEARN-PO-GEN-B")
		self.assertEqual((self.line(a).proposed, self.line(a).method), (self.styles[1], "Customer alias"))
		self.assertEqual((self.line(b).proposed, self.line(b).method), (self.styles[0], "General alias"))
		conflicts = self.l.find_conflicts(self.customers[0])
		self.assertTrue(any(c["kind"] == "Overrides General" and c["alias"] == specific and c["other"] == self.styles[0] for c in conflicts))


class TestConflictsAndManagement(LearningCase):
	def test_conflicting_decision_is_kept_apart_and_never_overwrites(self):
		self.need(styles=2)
		_r, name, _l = self.c.remember_alias("Style", "COI-LEARN-CONF", self.styles[0], self.customers[0], "Confirmed in an Import")
		doc = self.make_import(style_text="COI-LEARN-CONF")
		line = self.line(doc)
		doc.decide_matches([line.name], "Confirmed", self.styles[1])
		self.assertEqual(self.alias(name).link_name, self.styles[0])
		conflict = self.events(alias=name, event_type="Mapping Conflict")
		self.assertEqual([(c.suggested, c.chosen, c.learning_status) for c in conflict], [(self.styles[0], self.styles[1], "Not Approved")])
		found = [c for c in self.l.find_conflicts(self.customers[0]) if c["kind"] == "Unresolved" and c["alias"] == name]
		self.assertEqual(len(found), 1)
		self.l.disable_mapping(name, "Wrong style for this customer")
		self.assertFalse([c for c in self.l.find_conflicts(self.customers[0]) if c["kind"] == "Unresolved" and c["alias"] == name])

	def test_disable_and_enable_change_use_and_are_recorded(self):
		self.need()
		_r, name, _l = self.c.remember_alias("Style", "COI-LEARN-DIS", self.styles[0], self.customers[0], "Confirmed in an Import")
		self.l.disable_mapping(name, "Checking this mapping")
		self.assertEqual(self.alias(name).status, "Disabled")
		self.assertNotIn("coi learn dis", self.l.approved_mappings(self.customers[0])[0].get("Style", {}))
		self.l.enable_mapping(name, "Checked, it is right")
		self.assertEqual(self.alias(name).status, "Approved")
		self.assertIn("coi learn dis", self.l.approved_mappings(self.customers[0])[0].get("Style", {}))
		kinds = [e.event_type for e in self.events(alias=name)]
		self.assertEqual(kinds, ["Mapping Learned", "Mapping Disabled", "Mapping Enabled"])
		with self.assertRaises(self.frappe.ValidationError):
			self.l.disable_mapping(name, "no")  # a reason of at least 5 characters

	def test_enable_is_refused_while_another_mapping_is_approved(self):
		self.need(styles=2)
		_r, old, _l = self.c.remember_alias("Style", "COI-LEARN-EN", self.styles[0], self.customers[0], "Confirmed in an Import")
		self.l.disable_mapping(old, "Replacing it by hand")
		self.c.remember_alias("Style", "COI-LEARN-EN", self.styles[1], self.customers[0], "Confirmed in an Import")
		with self.assertRaises(self.frappe.ValidationError):
			self.l.enable_mapping(old, "Want the old one back")
		self.assertEqual(self.alias(old).status, "Disabled")

	def test_correction_keeps_the_old_mapping_and_the_history(self):
		self.need(styles=2)
		_r, old, _l = self.c.remember_alias("Style", "COI-LEARN-COR", self.styles[0], self.customers[0], "Confirmed in an Import")
		new = self.l.correct_mapping(old, self.styles[1], "The customer means the other style")["alias"]
		old_doc, new_doc = self.alias(old), self.alias(new)
		self.assertEqual((old_doc.status, old_doc.replaced_by, old_doc.link_name), ("Disabled", new, self.styles[0]))
		self.assertEqual((new_doc.status, new_doc.replaces, new_doc.link_name, new_doc.source, new_doc.confirmed_by, new_doc.confidence),
			("Approved", old, self.styles[1], "Corrected by Hand", self.frappe.session.user, "Entered by Hand"))
		self.assertEqual(self.l.approved_mappings(self.customers[0])[0]["Style"]["coi learn cor"], self.styles[1])
		detail = self.l.get_mapping(new)
		kinds = [e.event_type for e in detail["events"]]
		self.assertIn("Mapping Corrected", kinds)
		self.assertIn("Mapping Learned", kinds)  # the old alias's history comes with it
		self.assertTrue(any(c["field"] == "status" and c["to"] == "Disabled" for v in detail["versions"] for c in v["changes"]))
		with self.assertRaises(self.frappe.ValidationError):
			self.l.enable_mapping(old, "Bring back the old one")  # replaced: correct the new one instead

	def test_mapping_with_history_is_disabled_not_deleted(self):
		self.need()
		_r, name, _l = self.c.remember_alias("Style", "COI-LEARN-DEL", self.styles[0], self.customers[0], "Confirmed in an Import")
		with self.assertRaises(self.frappe.PermissionError):
			self.frappe.delete_doc(ALIAS, name)


class TestPermissionsAndAttribution(LearningCase):
	def test_sales_user_cant_change_a_learned_mapping(self):
		self.need(styles=2)
		_r, name, _l = self.c.remember_alias("Style", "COI-LEARN-PERM", self.styles[0], self.customers[0], "Confirmed in an Import")
		self.frappe.set_user(self.sales_user())
		for call in (lambda: self.l.disable_mapping(name, "Not my call"), lambda: self.l.correct_mapping(name, self.styles[1], "Not my call")):
			with self.assertRaises(self.frappe.PermissionError):
				call()
		alias = self.frappe.get_doc(ALIAS, name)
		alias.link_name = self.styles[1]
		with self.assertRaises(self.frappe.PermissionError):
			alias.save()
		self.frappe.set_user("Administrator")
		self.assertEqual((self.alias(name).status, self.alias(name).link_name), ("Approved", self.styles[0]))

	def test_sales_user_can_disable_on_the_form_but_not_enable_again(self):
		self.need()
		_r, name, _l = self.c.remember_alias("Style", "COI-LEARN-PERM2", self.styles[0], self.customers[0], "Confirmed in an Import")
		self.frappe.set_user(self.sales_user())
		alias = self.frappe.get_doc(ALIAS, name)
		alias.status = "Disabled"
		alias.save()
		self.assertEqual([e.user for e in self.events(alias=name, event_type="Mapping Disabled")], [TEST_USER])
		alias = self.frappe.get_doc(ALIAS, name)
		alias.status = "Approved"
		with self.assertRaises(self.frappe.PermissionError):
			alias.save()

	def test_client_cant_write_an_event_or_claim_an_approval(self):
		self.need()
		self.frappe.set_user(self.sales_user())
		with self.assertRaises(self.frappe.PermissionError):
			self.frappe.get_doc({"doctype": EVENT, "event_type": "Mapping Learned", "learning_status": "Approved for Learning",
				"event_key": "y" * 40}).insert()
		# A hand-entered alias is approved by the user who enters it, whatever the form sends.
		doc = self.frappe.get_doc({"doctype": ALIAS, "alias_for": "Style", "text_in_file": "COI-LEARN-HAND", "link_name": self.styles[0],
			"customer": self.customers[0], "confirmed_by": "Administrator", "source": "Confirmed in an Import", "times_confirmed": 9,
			"usage_count": 50}).insert()
		self.assertEqual((doc.confirmed_by, doc.source, doc.times_confirmed, doc.usage_count, doc.confidence),
			(TEST_USER, "Entered by Hand", 0, 0, "Entered by Hand"))
		self.assertEqual([(e.event_type, e.user) for e in self.events(alias=doc.name)], [("Mapping Entered by Hand", TEST_USER)])

	def test_system_fields_sent_by_the_form_are_ignored(self):
		self.need()
		_r, name, _l = self.c.remember_alias("Style", "COI-LEARN-SYS", self.styles[0], self.customers[0], "Confirmed in an Import")
		alias = self.frappe.get_doc(ALIAS, name)
		alias.times_confirmed = 99
		alias.confirmed_by = "Guest"
		alias.save()
		alias = self.alias(name)
		self.assertEqual((alias.times_confirmed, alias.confirmed_by), (1, self.frappe.session.user))

	def test_sales_user_can_read_the_overview_but_not_manage(self):
		self.need()
		self.frappe.set_user(self.sales_user())
		data = self.l.get_overview()
		self.assertFalse(data["can_manage"])
		self.assertIn("approved", data["metrics"])


class TestLocks(LearningCase):
	def test_mapping_locked_by_another_request_is_not_saved_twice(self):
		self.need()
		other = second_connection(self.frappe)
		if not other:
			self.skipTest("a second database connection can't be opened from here")
		self.addCleanup(other.close)
		lock = self.l.lock_name("Style", self.customers[0], "COI-LEARN-LOCK")
		self.assertEqual(lock, self.l.lock_name("Style", self.customers[0], "coi learn lock"))  # one mapping, however written
		with other.cursor() as cur:
			cur.execute("select get_lock(%s, 0)", (lock,))
			self.assertEqual(cur.fetchone()[0], 1)
		before = self.frappe.db.count(ALIAS)
		with mock.patch.object(self.l, "LOCK_WAIT", 1):
			with self.assertRaises(self.frappe.ValidationError):
				self.c.remember_alias("Style", "COI-LEARN-LOCK", self.styles[0], self.customers[0], "Confirmed in an Import")
		self.assertEqual(self.frappe.db.count(ALIAS), before)
		with other.cursor() as cur:
			cur.execute("select release_lock(%s)", (lock,))
		self.assertEqual(self.c.remember_alias("Style", "COI-LEARN-LOCK", self.styles[0], self.customers[0], "Confirmed in an Import")[0], "saved")

	def test_a_correction_waits_for_the_lock_too(self):
		self.need(styles=2)
		other = second_connection(self.frappe)
		if not other:
			self.skipTest("a second database connection can't be opened from here")
		self.addCleanup(other.close)
		_r, name, _l = self.c.remember_alias("Style", "COI-LEARN-LOCK2", self.styles[0], self.customers[0], "Confirmed in an Import")
		lock = self.l.lock_name("Style", self.customers[0], "COI-LEARN-LOCK2")
		# Saving the alias took the lock in this connection; a real request frees it when it commits.
		self.frappe.db.sql("select release_lock(%s)", (lock,))
		with other.cursor() as cur:
			cur.execute("select get_lock(%s, 0)", (lock,))
			self.assertEqual(cur.fetchone()[0], 1)
		with mock.patch.object(self.l, "LOCK_WAIT", 1):
			with self.assertRaises(self.frappe.ValidationError):
				self.l.correct_mapping(name, self.styles[1], "Two managers at once")
		with other.cursor() as cur:
			cur.execute("select release_lock(%s)", (lock,))
		self.assertEqual(self.alias(name).status, "Approved")


class TestFeedbackFromTheImport(LearningCase):
	def test_date_and_details_corrected_by_hand_are_recorded_only(self):
		doc = self.make_import()
		doc.order_date = "2026-12-03"
		doc.customer_po_number = "COI-LEARN-PO-1A"
		doc.save()
		dates = self.events(customer_order_import=doc.name, event_type="Date Corrected")
		self.assertEqual([(e.suggested, e.chosen, e.learning_status) for e in dates], [("2026-12-01", "2026-12-03", "Recorded Only")])
		self.assertEqual(len(self.events(customer_order_import=doc.name, event_type="Value Corrected", mapping_type="Order Details")), 1)
		doc.save()  # saved again: no second event
		self.assertEqual(len(self.events(customer_order_import=doc.name, event_type="Date Corrected")), 1)

	def test_row_linked_by_hand_is_recorded_not_learned(self):
		self.need(styles=2)
		doc = self.make_import()
		before = self.frappe.db.count(ALIAS)
		doc.items[0].style = self.styles[1]
		doc.save()
		events = self.events(customer_order_import=doc.name, event_type="Value Corrected", mapping_type="Style")
		self.assertEqual([(e.text_in_file, e.chosen, e.learning_status) for e in events], [("COI-LEARN-STYLE-X", self.styles[1], "Recorded Only")])
		self.assertEqual(self.frappe.db.count(ALIAS), before)

	def test_reading_the_file_is_not_a_correction(self):
		doc = self.make_import()
		doc.flags.from_reading = True
		doc.order_date = "2026-12-05"
		doc.save()
		self.assertFalse(self.events(customer_order_import=doc.name, event_type="Date Corrected"))

	def test_template_records_column_sheet_and_date_learning(self):
		self.need()
		t = self.frappe.get_doc({"doctype": "Customer Order Import Template", "template_name": "COI-LEARN-TEMPLATE", "customer": self.customers[0],
			"date_order": "Day first", "skip_sheets": "Summary", "columns": [{"header": "Article", "target": "Style"}]}).insert()
		t.columns[0].target = "Product Description"
		t.append("columns", {"header": "Colour", "target": "Color"})
		t.date_order = "Month first"
		t.save()
		kinds = sorted((e.event_type, e.text_in_file, e.suggested or "", e.chosen or "") for e in self.events(template=t.name))
		self.assertEqual(kinds, sorted([
			("Column Mapping Confirmed", "Article", "", "Style"),
			("Worksheet Selection Confirmed", "Summary", "", "Left out"),
			("Date Format Confirmed", "Day first", "", "Day first"),
			("Column Mapping Corrected", "Article", "Style", "Product Description"),
			("Column Mapping Confirmed", "Colour", "", "Color"),
			("Date Format Confirmed", "Month first", "Day first", "Month first"),
		]))
		self.assertTrue(all(e.customer == self.customers[0] and e.learning_status == "Approved for Learning" for e in self.events(template=t.name)))


class TestCompatibility(LearningCase):
	def test_matching_uses_exactly_the_approved_mappings(self):
		self.need()
		_r, name, _l = self.c.remember_alias("Style", "COI-LEARN-COMPAT", self.styles[0], self.customers[0], "Confirmed in an Import")
		self.assertEqual(self.c.load_alias_sets(self.customers[0]), self.l.approved_mappings(self.customers[0]))
		self.assertEqual(self.c.load_aliases(self.customers[0])["Style"]["coi learn compat"], self.styles[0])
		self.l.disable_mapping(name, "Compatibility check")
		self.assertNotIn("coi learn compat", self.c.load_aliases(self.customers[0]).get("Style", {}))

	def test_customer_order_is_made_and_learning_never_touches_it(self):
		doc = self.make_import(po="COI-LEARN-PO-GEN")
		doc.decide_matches([self.line(doc).name], "Confirmed", self.styles[0])
		doc.reload()
		from .. import generation

		generation.make_order(doc)
		order = self.frappe.get_doc("Customer Order", doc.customer_order)
		self.assertEqual(order.docstatus, 0)  # Draft, as always
		modified = order.modified
		doc.reload()
		doc.learn()
		self.assertEqual(self.frappe.db.get_value("Customer Order", order.name, "modified"), modified)
		self.assertEqual([(r.style, r.qty) for r in order.items], [(self.styles[0], 5)])

	def test_overview_counts_are_the_stored_records(self):
		self.need()
		self.c.remember_alias("Style", "COI-LEARN-COUNT", self.styles[0], self.customers[0], "Confirmed in an Import")
		data = self.l.get_overview(customer=self.customers[0])
		approved = self.frappe.db.count(ALIAS, {"customer": self.customers[0], "status": "Approved"})
		events = self.frappe.db.count(EVENT, {"customer": self.customers[0], "event_type": ["!=", "Mapping Used"]})
		self.assertEqual((data["metrics"]["approved"], data["metrics"]["events"]), (approved, events))
		self.assertTrue(data["can_manage"])  # Administrator
		json.dumps(data, default=str)  # the page gets it as JSON


if __name__ == "__main__":
	unittest.main()
