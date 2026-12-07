"""Learning Phase 1 without a site: the learning rules (which event may be approved), the event key, the
confidence of an alias, what a template learned in one save, and the learning events each of the import's
own actions leaves (kept on the import and written when it is saved; test_site_learning.py checks them in
the database).
"""

import types
import unittest

from . import controller_harness as ch
from .test_matching import ImportCase, get_all, item

learning = ch.learning


class TestRules(unittest.TestCase):
	def test_only_explicit_decisions_are_approved(self):
		approved = {k for k, v in learning.EVENT_TYPES.items() if v == learning.APPROVED}
		for never in ("Match Rejected", "Left Unmatched", "Suggestions Accepted", "Mapping Conflict", "Mapping Used",
				"Value Corrected", "Date Corrected", "Sheets Chosen", "Mapping Disabled"):
			self.assertNotIn(never, approved)
		for explicit in ("Match Confirmed", "Alternative Chosen", "Linked in Fix Missing", "Item Chosen", "Column Mapping Confirmed",
				"Worksheet Selection Confirmed", "Date Format Confirmed"):
			self.assertIn(explicit, approved)

	def test_event_types_match_the_doctype(self):
		import json
		import os

		path = os.path.join(os.path.dirname(__file__), "..", "..", "customer_order_import_learning_event", "customer_order_import_learning_event.json")
		fields = {f["fieldname"]: f for f in json.load(open(path))["fields"]}
		self.assertEqual(set(fields["event_type"]["options"].split("\n")), set(learning.EVENT_TYPES))
		self.assertEqual(set(filter(None, fields["mapping_type"]["options"].split("\n"))), set(learning.MAPPING_TYPES))
		self.assertEqual(set(fields["decision_source"]["options"].split("\n")), set(learning.SOURCES))
		self.assertEqual(fields["event_key"].get("unique"), 1)

	def test_key_is_what_the_event_is_about_not_who_or_when(self):
		a = learning.make_key("Match Confirmed", "COI-1", "CUST-1", "Style", "tk 1", None, "TRK100")
		self.assertEqual(a, learning.make_key("Match Confirmed", "COI-1", "CUST-1", "Style", "tk 1", None, "TRK100"))
		self.assertNotEqual(a, learning.make_key("Match Confirmed", "COI-1", "CUST-2", "Style", "tk 1", None, "TRK100"))
		self.assertNotEqual(a, learning.make_key("Match Rejected", "COI-1", "CUST-1", "Style", "tk 1", None, "TRK100"))

	def test_confidence_comes_from_recorded_confirmations_only(self):
		c = learning.classify
		self.assertEqual(c("Entered by Hand", 0), learning.HAND)
		self.assertEqual(c("Corrected by Hand", 0), learning.HAND)
		self.assertEqual(c("Confirmed in an Import", 1), learning.ONCE)
		self.assertEqual(c("Confirmed in an Import", 2), learning.SEVERAL)
		self.assertEqual(c("Saved Before Approval Was Recorded", 0), learning.NOT_RECORDED)

	def test_one_lock_per_mapping_whatever_the_writing(self):
		self.assertEqual(learning.lock_name("Style", "CUST-1", "TK-1"), learning.lock_name("Style", "CUST-1", "tk 1"))
		self.assertNotEqual(learning.lock_name("Style", "CUST-1", "TK-1"), learning.lock_name("Style", "CUST-2", "TK-1"))
		self.assertNotEqual(learning.lock_name("Style", None, "TK-1"), learning.lock_name("Color", None, "TK-1"))


def template(name="T-1", customer="CUST-1", columns=(), skip="", date_order=None):
	rows = [types.SimpleNamespace(sheet_name=s, column_letter=l, header=h, target=t, size=z) for s, l, h, t, z in columns]
	values = {"columns": rows, "skip_sheets": skip, "date_order": date_order, "customer": customer}
	return types.SimpleNamespace(name=name, get=lambda key, default=None: values.get(key, default))


class TestTemplateLearning(unittest.TestCase):
	def changes(self, before, after):
		with ch.patched(ch.controller):
			learning.record_template_changes(after, learning.template_snapshot(before), "Template Form")
			return [(e[0], e[2]["text"], e[2]["suggested"], e[2]["chosen"]) for e in ch.RECORDED]

	def test_new_corrected_and_unchanged_columns(self):
		before = template(columns=[(None, None, "Article", "Style", ""), (None, None, "Qty", "Qty", "")])
		after = template(columns=[(None, None, "Article", "Product Description", ""), (None, None, "Qty", "Qty", ""),
			(None, None, "Colour", "Color", "")], skip="Summary", date_order="Day first")
		self.assertEqual(sorted(self.changes(before, after)), sorted([
			("Column Mapping Corrected", "Article", "Style", "Product Description"),
			("Column Mapping Confirmed", "Colour", None, "Color"),
			("Worksheet Selection Confirmed", "Summary", None, "Left out"),
			("Date Format Confirmed", "Day first", None, "Day first"),
		]))

	def test_nothing_changed_is_nothing_recorded(self):
		same = template(columns=[(None, None, "Article", "Style", "")], skip="Summary", date_order="Day first")
		self.assertEqual(self.changes(same, same), [])


class FeedbackCase(ImportCase):
	def match(self, imp, **aliases):
		with ch.patched(ch.controller, get_all=get_all(**aliases)):
			imp._matching_profile = None
			imp.match_records()
		return {(m.match_for, m.text_in_file): m for m in imp.matches}

	def pending(self, imp):
		return [(t, s, v.get("text"), v.get("suggested"), v.get("chosen")) for t, s, v in imp._learning_events or []]

	def decide(self, imp, lines, decision, link=None):
		def remember(alias_for, text, target, customer=None, source=None, import_name=None, decision_source=None):
			return "saved", "AL-1", target

		from unittest import mock

		with ch.patched(ch.controller, get_all=get_all(), db=ch.make_db(exists=lambda *a, **k: True)), \
			mock.patch.object(ch.controller, "remember_alias", remember):
			imp._matching_profile = None
			imp._learning_events = []
			imp.decide_matches([m.name for m in lines], decision, link)


class TestDecisionFeedback(FeedbackCase):
	def setUp(self):
		self.imp = self.make([item("SUB50284X"), item("SUB50284", color_text="NVY", row_no=6)])
		self.m = self.match(self.imp)

	def test_confirm_of_the_suggestion(self):
		line = self.m[("Style", "SUB50284X")]
		self.decide(self.imp, [line], "Confirmed")
		self.assertEqual(self.pending(self.imp), [("Match Confirmed", "Import Review", "SUB50284X", "SUB50284", "SUB50284")])

	def test_another_record_chosen(self):
		line = self.m[("Color", "NVY")]
		proposed = line.proposed  # the system's suggestion (None when it had none)
		self.decide(self.imp, [line], "Confirmed", "Black")
		self.assertEqual(self.pending(self.imp), [("Alternative Chosen", "Import Review", "NVY", proposed, "Black")])

	def test_reject_and_leave_unmatched(self):
		self.decide(self.imp, [self.m[("Style", "SUB50284X")]], "Rejected")
		self.assertEqual(self.pending(self.imp), [("Match Rejected", "Import Review", "SUB50284X", "SUB50284", None)])
		lines = {(m.match_for, m.text_in_file): m for m in self.imp.matches}  # matched again after a decision
		self.decide(self.imp, [lines[("Color", "NVY")]], "Left Unmatched")
		self.assertEqual([p[0] for p in self.pending(self.imp)], ["Left Unmatched"])


class TestMaterialFeedback(FeedbackCase):
	def material(self, **values):
		row = {"material_type": "Fabric", "excel_description": "Interlock 180", "style_code": "S1", "item": None,
			"match_status": "Suggested", "confidence": 70, "suggestions": '[{"item_code": "FAB-1", "score": 70}]'}
		row.update(values)
		return row

	def test_accepted_in_bulk_is_used_but_not_learned(self):
		imp = self.make([], materials=[self.material()])
		saved = []

		def save_alias(*args, **kwargs):
			saved.append(args)
			return 1

		from unittest import mock

		with ch.patched(ch.controller), mock.patch.object(ch.controller, "save_alias", save_alias):
			self.assertEqual(imp.accept_suggestions(), 1)
			self.assertEqual(imp.materials[0].item, "FAB-1")
			self.assertEqual(self.pending(imp)[0][0], "Suggestions Accepted")
			imp.save_matches()
		self.assertEqual(saved, [])

	def test_item_chosen_by_hand_is_learned(self):
		imp = self.make([], materials=[self.material()])
		before = ch.FakeImport(materials=[dict(self.material(), name=imp.materials[0].name)])
		before.materials[0].name = imp.materials[0].name
		imp.get_doc_before_save = lambda: before
		imp.materials[0].item = "FAB-2"
		saved = []
		from unittest import mock

		with ch.patched(ch.controller), mock.patch.object(ch.controller, "save_alias", lambda *a, **k: saved.append(a) or 1):
			imp.set_material_status()
			self.assertEqual(self.pending(imp), [("Item Chosen", "Item Choice", "Interlock 180", None, "FAB-2")])
			imp.save_matches()
		self.assertEqual([a[:3] for a in saved], [("Item", "Interlock 180", "FAB-2")])


class TestCorrections(FeedbackCase):
	def test_values_changed_by_hand_are_recorded_only(self):
		imp = self.make([item("SUB50284")])
		self.match(imp)
		before = ch.FakeImport(customer="CUST-1", customer_po_number="4501", order_date="2026-12-01", items=[])
		before.items = [ch.Row(**dict(r.__dict__)) for r in imp.items]
		imp.get_doc_before_save = lambda: before
		imp.order_date = "2026-12-03"
		imp.items[0].color_text = "Navy"
		imp.items[0].style = "SUB50284X"  # linked by hand: Matches says SUB50284
		imp._learning_events = []
		with ch.patched(ch.controller):
			imp.collect_corrections()
		got = sorted((t, v.get("mapping_type"), v.get("suggested"), v.get("chosen")) for t, s, v in imp._learning_events)
		self.assertEqual(got, sorted([
			("Date Corrected", "Date Format", "2026-12-01", "2026-12-03"),
			("Value Corrected", "Color", "Black", "Navy"),
			("Value Corrected", "Style", "SUB50284", "SUB50284X"),
		]))
		self.assertTrue(all(learning.EVENT_TYPES[t] == learning.RECORDED for t, _s, _v in imp._learning_events))

	def test_rows_linked_as_matches_say_are_not_corrections(self):
		imp = self.make([item("SUB50284")])
		self.match(imp)
		before = ch.FakeImport(customer="CUST-1", customer_po_number="4501", order_date=imp.order_date, items=[])
		before.items = [ch.Row(**dict(imp.items[0].__dict__, style=None))]  # Matching linked it since
		before.items[0].name = imp.items[0].name
		imp.get_doc_before_save = lambda: before
		imp._learning_events = []
		with ch.patched(ch.controller):
			imp.collect_corrections()
		self.assertEqual(imp._learning_events, [])


if __name__ == "__main__":
	unittest.main()
