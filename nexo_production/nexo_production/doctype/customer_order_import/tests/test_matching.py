"""Phase 4: matching Styles, Teams, Colors and Sizes, the Matches review, learning from the user's decisions,
original style codes (D10), speed (D13) and Match Again without reading the file (D16).

The engine (matcher.match_text) is tested on its own; the controller with controller_harness, so nothing
here needs a site. What is written to the database (aliases, their history, Customer Orders) is tested
in test_site_matching.py through bench execute.
"""

import datetime
import time
import types
import unittest
from unittest import mock

from .. import matcher as mt
from ..extractor import normalize
from . import controller_harness as ch

STYLES = ["SUB50284", "SUB50285", "HNFLOX", "NCAAP2193", "ABC-123", "ABC 124", "TRK100"]
COLORS = ["Navy Blue", "Black", "Kelly Green", "Heather Grey"]
SIZES = ["S", "M", "L", "XL", "S/M", "L/XL", "L-XL"]
TEAMS = ["LIONS", "CHIEFS", "49ERS"]


def index(names):
	return mt.NameIndex(names)


# ------------------------------------------------------------------ the engine


class TestCategories(unittest.TestCase):
	def test_exact_style_code(self):
		r = mt.match_text("SUB50284", index(STYLES))
		self.assertEqual((r["proposed"], r["category"], r["method"], r["auto"]), ("SUB50284", mt.EXACT, "Same name", True))

	def test_capital_letters_are_still_exact(self):
		r = mt.match_text("navy blue", index(COLORS))
		self.assertEqual((r["proposed"], r["category"]), ("Navy Blue", mt.EXACT))

	def test_normalized_code_is_high_confidence(self):
		r = mt.match_text("Navy-Blue", index(COLORS))
		self.assertEqual((r["proposed"], r["category"], r["method"], r["auto"]), ("Navy Blue", mt.HIGH, "Same name without signs", True))
		self.assertEqual(r["normalized"], "navy blue")

	def test_same_letters_without_spaces_is_only_medium(self):
		# 'ABC123' may well be ABC-123, but that is not proven: it is shown, not linked.
		r = mt.match_text("ABC123", index(STYLES))
		self.assertEqual((r["proposed"], r["category"], r["auto"]), ("ABC-123", mt.MEDIUM, False))

	def test_similar_but_different_codes_are_never_linked(self):
		r = mt.match_text("SUB50286", index(["SUB50284"]))
		self.assertEqual((r["proposed"], r["category"], r["auto"]), ("SUB50284", mt.LOW, False))
		self.assertIn("likeness", r["reason"])
		self.assertIn("confirm", r["reason"])

	def test_two_similar_codes_are_ambiguous(self):
		r = mt.match_text("SUB50283", index(STYLES))
		self.assertEqual((r["proposed"], r["category"], r["auto"]), (None, mt.AMBIGUOUS, False))
		self.assertEqual({a["name"] for a in r["alternatives"]}, {"SUB50284", "SUB50285"})

	def test_two_records_with_the_same_normalized_name_are_ambiguous(self):
		r = mt.match_text("lxl", index(SIZES))
		self.assertEqual((r["category"], r["proposed"]), (mt.AMBIGUOUS, None))
		self.assertIn("L-XL", r["reason"])

	def test_no_match(self):
		r = mt.match_text("ZZTOP99", index(STYLES))
		self.assertEqual((r["proposed"], r["category"], r["alternatives"]), (None, mt.NO_MATCH, []))
		self.assertIn("No record", r["reason"])

	def test_empty_text(self):
		self.assertEqual(mt.match_text("", index(STYLES))["category"], mt.NO_MATCH)
		self.assertEqual(mt.match_text(None, index(STYLES))["category"], mt.NO_MATCH)

	def test_customer_alias(self):
		r = mt.match_text("NVY", index(COLORS), customer_aliases={"nvy": "Navy Blue"})
		self.assertEqual((r["proposed"], r["category"], r["method"], r["auto"]), ("Navy Blue", mt.HIGH, "Customer alias", True))

	def test_general_alias(self):
		r = mt.match_text("NVY", index(COLORS), general_aliases={"nvy": "Navy Blue"})
		self.assertEqual((r["proposed"], r["method"]), ("Navy Blue", "General alias"))

	def test_customer_alias_wins_over_general_and_the_conflict_is_told(self):
		r = mt.match_text("BLK", index(COLORS), customer_aliases={"blk": "Black"}, general_aliases={"blk": "Navy Blue"})
		self.assertEqual((r["proposed"], r["category"], r["auto"]), ("Black", mt.HIGH, True))
		self.assertIn("other rules point to Navy Blue", r["reason"])

	def test_customer_alias_wins_over_a_record_of_the_same_name(self):
		r = mt.match_text("Black", index(COLORS), customer_aliases={"black": "Navy Blue"})
		self.assertEqual(r["proposed"], "Navy Blue")
		self.assertIn("Black", r["conflicts"][0])

	def test_general_alias_against_a_record_of_the_same_name_needs_the_user(self):
		# The file's text is the name of one record, and a general alias points to another: exact wins,
		# and the other rule is told.
		r = mt.match_text("Black", index(COLORS), general_aliases={"black": "Navy Blue"})
		self.assertEqual((r["proposed"], r["category"]), ("Black", mt.EXACT))
		self.assertIn("Navy Blue", r["reason"])

	def test_two_approved_rules_that_disagree_are_ambiguous(self):
		# A general alias says Kelly Green; the same name without signs is Navy Blue.
		r = mt.match_text("navy-blue", index(COLORS), general_aliases={"navy blue": "Kelly Green"})
		self.assertEqual((r["category"], r["auto"]), (mt.AMBIGUOUS, False))

	def test_alias_to_a_record_that_is_gone_is_ignored(self):
		r = mt.match_text("Kelly", index(COLORS), customer_aliases={"kelly": "Kelly Grn"})
		self.assertFalse(r["auto"])

	def test_customer_style_prefix_and_suffix(self):
		r = mt.match_text("CM-TRK100", index(STYLES), affixes=["CM-"])
		self.assertEqual((r["proposed"], r["category"], r["method"]), ("TRK100", mt.HIGH, "Customer style rule"))
		r = mt.match_text("TRK100-AU", index(STYLES), affixes=["-AU"])
		self.assertEqual(r["proposed"], "TRK100")
		self.assertFalse(mt.match_text("CM-TRK100", index(STYLES))["auto"])  # no rule, no link

	def test_style_of_another_customer_is_not_linked_on_its_own(self):
		r = mt.match_text("TRK100", index(STYLES), owner_of={"TRK100": "KAPPA"}, customer="CASUAL MALE")
		self.assertEqual((r["proposed"], r["category"], r["auto"]), ("TRK100", mt.MEDIUM, False))
		self.assertIn("belongs to customer KAPPA", r["reason"])
		same = mt.match_text("TRK100", index(STYLES), owner_of={"TRK100": "KAPPA"}, customer="KAPPA")
		self.assertTrue(same["auto"])

	def test_results_do_not_change_from_run_to_run(self):
		ix = index(STYLES + [f"ST{i}" for i in range(500)])
		first = [mt.match_text(t, ix) for t in ("SUB50283", "ABC125", "ST12", "ST1X")]
		self.assertEqual(first, [mt.match_text(t, ix) for t in ("SUB50283", "ABC125", "ST12", "ST1X")])

	def test_a_reused_result_is_a_copy(self):
		ix = index(STYLES)
		first = mt.match_text("SUB50283", ix)
		first["alternatives"].clear()
		first["reason"] = "changed"
		again = mt.match_text("SUB50283", ix)
		self.assertEqual(len(again["alternatives"]), 2)
		self.assertNotEqual(again["reason"], "changed")

	def test_aliases_are_never_taken_from_a_reused_result(self):
		ix = index(COLORS)
		self.assertIsNone(mt.match_text("NVY", ix)["proposed"])
		self.assertEqual(mt.match_text("NVY", ix, customer_aliases={"nvy": "Navy Blue"})["proposed"], "Navy Blue")
		self.assertIsNone(mt.match_text("NVY", ix)["proposed"])

	def test_old_match_name_keeps_its_answers(self):
		self.assertEqual(mt.match_name("s m", SIZES), ("S/M", "Exact"))
		self.assertEqual(mt.match_name("NVY", COLORS, {"nvy": "Navy Blue"}), ("Navy Blue", "Alias"))
		self.assertEqual(mt.match_name("SUB50286", STYLES), (None, None))


class TestSpeed(unittest.TestCase):
	def test_many_rows_against_many_records(self):
		names = [f"ST{i:05d}" for i in range(5000)]
		ix = index(names)
		start = time.perf_counter()
		for i in range(3000):
			mt.match_text(f"NEW{i}", ix)
		for i in range(3000):
			mt.match_text(f"ST{i:05d}", ix)
		self.assertLess(time.perf_counter() - start, 5.0)


# ------------------------------------------------------------------ the controller


def item(style_code, color_text="Black", size_text="S", team_text=None, original=None, qty=10, row_no=5):
	return {"style_code": style_code, "original_style_code": original or style_code, "style": None, "color_text": color_text,
		"color": None, "size_text": size_text, "size": None, "team_text": team_text, "team": None, "colorway": None,
		"qty": qty, "sheet": "PO", "row_no": row_no, "source": "C5"}


def records(doctype, *args, **kwargs):
	return {"Style": STYLES, "Color": COLORS, "Size": SIZES, "Team": TEAMS}.get(doctype, [])


def get_all(customer_aliases=(), general_aliases=(), other_customer_aliases=()):
	"""frappe.get_all for the controller: master records, and aliases as the database would give them."""

	def call(doctype, *args, **kwargs):
		if doctype == "Customer Order Import Alias":
			rows = []
			for customer, entries in (("CUST-1", customer_aliases), (None, general_aliases), ("CUST-2", other_customer_aliases)):
				for alias_for, text, link in entries:
					rows.append(types.SimpleNamespace(name=f"AL-{customer}-{normalize(text)}", alias_for=alias_for,
						normalized_text=normalize(text), link_name=link, customer=customer))
			# The query asks for this customer's and general aliases; the controller must not trust it
			# blindly, so another customer's row is given here too.
			return rows
		if kwargs.get("pluck") == "name":
			return records(doctype)
		return []

	return call


class ImportCase(unittest.TestCase):
	def make(self, items, **values):
		imp = ch.FakeImport(customer="CUST-1", customer_po_number="4501", order_date=datetime.date(2026, 12, 1), items=items, **values)
		imp.get_template = lambda: None
		return imp

	def match(self, imp, **aliases):
		with ch.patched(ch.controller, get_all=get_all(**aliases)):
			imp._matching_profile = None
			imp.match_records()
		return {(m.match_for, m.text_in_file): m for m in imp.matches}

	def decide(self, imp, lines, decision, link=None, **aliases):
		saved = []

		def remember(alias_for, text, target, customer=None, source=None, import_name=None, decision_source=None):
			saved.append((alias_for, text, target, customer, source, import_name))
			return "saved", f"AL-{len(saved)}", target

		with ch.patched(ch.controller, get_all=get_all(**aliases), db=ch.make_db(exists=lambda *a, **k: True)), \
			mock.patch.object(ch.controller, "remember_alias", remember):
			imp._matching_profile = None
			imp.decide_matches([m.name for m in lines], decision, link)
		return saved


class TestMatchesTable(ImportCase):
	def test_one_line_per_text_with_the_rows_it_covers(self):
		imp = self.make([item("SUB50284", size_text="S"), item("SUB50284", size_text="M"), item("SUB50284X", size_text="S")])
		m = self.match(imp)
		self.assertEqual(m[("Style", "SUB50284")].rows, 2)
		self.assertEqual(m[("Size", "S")].rows, 2)
		self.assertEqual(len([k for k in m if k[0] == "Style"]), 2)

	def test_exact_and_high_are_linked_others_wait(self):
		imp = self.make([item("SUB50284", color_text="navy-blue"), item("SUB50284X")])
		m = self.match(imp)
		self.assertEqual((m[("Style", "SUB50284")].decision, m[("Style", "SUB50284")].category), ("Linked by Rule", mt.EXACT))
		self.assertEqual(m[("Color", "navy-blue")].category, mt.HIGH)
		self.assertEqual((m[("Style", "SUB50284X")].decision, m[("Style", "SUB50284X")].category), ("Suggested", mt.LOW))
		self.assertEqual([r.style for r in imp.items], ["SUB50284", None])
		self.assertEqual([r.color for r in imp.items], ["Navy Blue", "Black"])

	def test_not_found_and_teams(self):
		imp = self.make([item("ZZTOP99", team_text="EAGLES")])
		m = self.match(imp)
		self.assertEqual(m[("Style", "ZZTOP99")].decision, "Not Found")
		self.assertIn("a new Team is made", m[("Team", "EAGLES")].reason)

	def test_explanation_has_the_original_normalized_and_why(self):
		imp = self.make([item("Navy-Blue")])
		imp.items[0].style_code = "SUB50284"
		imp.items[0].color_text = "Navy-Blue"
		m = self.match(imp)[("Color", "Navy-Blue")]
		self.assertEqual((m.text_in_file, m.normalized_text, m.proposed, m.method), ("Navy-Blue", "navy blue", "Navy Blue", "Same name without signs"))
		self.assertIn("spaces and signs", m.reason)

	def test_customer_alias_and_no_leak_from_another_customer(self):
		imp = self.make([item("TK-1"), item("TK-2", row_no=6)])
		m = self.match(imp, customer_aliases=[("Style", "TK-1", "TRK100")], other_customer_aliases=[("Style", "TK-2", "HNFLOX")])
		self.assertEqual((m[("Style", "TK-1")].proposed, m[("Style", "TK-1")].method), ("TRK100", "Customer alias"))
		self.assertEqual(m[("Style", "TK-1")].alias, "AL-CUST-1-tk 1")
		self.assertIsNone(m[("Style", "TK-2")].proposed)  # CUST-2's alias is never used for CUST-1
		self.assertEqual([r.style for r in imp.items], ["TRK100", None])

	def test_same_text_different_customers(self):
		# The same code is TRK100 for CUST-1 and HNFLOX for CUST-2.
		aliases = dict(customer_aliases=[("Style", "TK-9", "TRK100")], other_customer_aliases=[("Style", "TK-9", "HNFLOX")])
		imp = self.make([item("TK-9")])
		self.assertEqual(self.match(imp, **aliases)[("Style", "TK-9")].proposed, "TRK100")
		with ch.patched(ch.controller, get_all=get_all(**aliases)):
			customer_aliases, general, _names = ch.controller.load_alias_sets("CUST-2")
		self.assertEqual(customer_aliases["Style"]["tk 9"], "HNFLOX")
		self.assertEqual(general, {})

	def test_old_template_without_style_rules_still_matches(self):
		imp = self.make([item("CM-TRK100")], template="Old layout")
		old = types.SimpleNamespace(name="Old layout", get=lambda key, default=None: None)
		imp.get_template = lambda: old
		line = self.match(imp)[("Style", "CM-TRK100")]
		self.assertEqual((line.category, line.decision), (mt.LOW, "Suggested"))  # only like TRK100: not linked
		self.assertIsNone(imp.items[0].style)
		ruled = types.SimpleNamespace(name="Old layout", get=lambda key, default=None: "CM-" if key == "style_code_affixes" else None)
		imp.get_template = lambda: ruled
		self.assertEqual(self.match(imp)[("Style", "CM-TRK100")].method, "Customer style rule")
		self.assertEqual(imp.items[0].style, "TRK100")


class TestDecisions(ImportCase):
	def setUp(self):
		self.imp = self.make([item("SUB50284X"), item("SUB50284X", size_text="M"), item("NVY", size_text="L")])
		self.imp.items[2].style_code = "SUB50284"
		self.imp.items[2].color_text = "NVY"
		self.m = self.match(self.imp)

	def test_confirm_links_the_rows_and_learns_for_this_customer(self):
		line = self.m[("Style", "SUB50284X")]
		saved = self.decide(self.imp, [line], "Confirmed")
		self.assertEqual(saved, [("Style", "SUB50284X", "SUB50284", "CUST-1", "Confirmed in an Import", "COI-TEST-0001")])
		line = {m.text_in_file: m for m in self.imp.matches}["SUB50284X"]
		self.assertEqual((line.decision, line.proposed, line.decided_by, line.alias), ("Confirmed", "SUB50284", "test@example.com", "AL-1"))
		self.assertIsNotNone(line.decided_on)
		self.assertEqual([r.style for r in self.imp.items], ["SUB50284", "SUB50284", "SUB50284"])

	def test_choose_another_record(self):
		line = self.m[("Color", "NVY")]
		saved = self.decide(self.imp, [line], "Confirmed", link="Navy Blue")
		self.assertEqual(saved[0][:3], ("Color", "NVY", "Navy Blue"))
		self.assertEqual(self.imp.items[2].color, "Navy Blue")
		self.assertIn("chosen by test@example.com", {m.text_in_file: m for m in self.imp.matches}["NVY"].reason)

	def test_confirm_without_remember_learns_nothing(self):
		line = self.m[("Style", "SUB50284X")]
		line.remember = 0
		self.assertEqual(self.decide(self.imp, [line], "Confirmed"), [])
		self.assertEqual(self.imp.items[0].style, "SUB50284")

	def test_rejected_is_not_learned_and_unlinks(self):
		self.decide(self.imp, [self.m[("Style", "SUB50284X")]], "Confirmed")
		line = {m.text_in_file: m for m in self.imp.matches}["SUB50284X"]
		saved = self.decide(self.imp, [line], "Rejected")
		self.assertEqual(saved, [])
		self.assertEqual([r.style for r in self.imp.items[:2]], [None, None])
		self.assertEqual({m.text_in_file: m for m in self.imp.matches}["SUB50284X"].decision, "Rejected")

	def test_left_unmatched(self):
		self.decide(self.imp, [self.m[("Style", "SUB50284")]], "Left Unmatched")
		self.assertIsNone(self.imp.items[2].style)

	def test_decisions_survive_matching_again(self):
		self.decide(self.imp, [self.m[("Style", "SUB50284X")]], "Confirmed")
		self.decide(self.imp, [{m.text_in_file: m for m in self.imp.matches}["SUB50284"]], "Rejected")
		m = self.match(self.imp)
		self.assertEqual((m[("Style", "SUB50284X")].decision, m[("Style", "SUB50284")].decision), ("Confirmed", "Rejected"))
		self.assertEqual([r.style for r in self.imp.items], ["SUB50284", "SUB50284", None])

	def test_unconfirmed_suggestions_and_rule_links_are_never_learned(self):
		saved = []
		with mock.patch.object(ch.controller, "remember_alias", lambda *a, **k: saved.append(a) or ("saved", "AL", None)), \
			mock.patch.object(ch.controller, "save_alias", lambda *a, **k: saved.append(a) or 1), ch.patched(ch.controller):
			self.imp.save_matches()
		self.assertEqual(saved, [])  # SUB50284X is only Suggested; NVY Not Found; nothing was confirmed

	def test_a_row_linked_by_hand_keeps_its_link(self):
		self.imp.items[1].style = "HNFLOX"
		self.match(self.imp)
		self.assertEqual([r.style for r in self.imp.items[:2]], [None, "HNFLOX"])

	def test_unknown_decision_and_missing_record_are_refused(self):
		line = self.m[("Style", "SUB50284X")]
		with self.assertRaises(ch.Thrown):
			self.decide(self.imp, [line], "Approved")
		with ch.patched(ch.controller, get_all=get_all(), db=ch.make_db(exists=lambda *a, **k: None)):
			self.imp._matching_profile = None
			with self.assertRaises(ch.Thrown):
				self.imp.decide_matches([line.name], "Confirmed", "NOPE")

	def test_conflicting_alias_is_reported_not_overwritten(self):
		line = self.m[("Style", "SUB50284X")]
		with ch.patched(ch.controller, get_all=get_all(), db=ch.make_db(exists=lambda *a, **k: True)), \
			mock.patch.object(ch.controller, "remember_alias", lambda *a, **k: ("conflict", "AL-OLD", "HNFLOX")):
			self.imp._matching_profile = None
			result = self.imp.decide_matches([line.name], "Confirmed")
		self.assertIn("AL-OLD links it to HNFLOX", result["notes"][0])
		self.assertEqual({m.text_in_file: m for m in self.imp.matches}["SUB50284X"].decision, "Confirmed")

	def test_locked_import_refuses_decisions(self):
		self.imp.status = "Order Created"
		with self.assertRaises(ch.Thrown):
			self.decide(self.imp, [self.m[("Style", "SUB50284X")]], "Confirmed")


class TestOrderGeneration(ImportCase):
	def test_order_rows_come_from_the_confirmed_matches(self):
		imp = self.make([item("SUB50284X"), item("SUB50284", color_text="navy blue", size_text="M", row_no=6)])
		m = self.match(imp)
		self.decide(imp, [m[("Style", "SUB50284X")]], "Confirmed")
		orders = []

		class Order(types.SimpleNamespace):
			def append(self, table, row):
				self.rows.append(row)

			def insert(self):
				self.name = "CO-TEST"
				orders.append(self)

		with ch.patched(ch.generation, new_doc=lambda doctype: Order(rows=[]), get_all=get_all()):
			ch.generation.make_order(imp)
		self.assertEqual([(r["style"], r["color"], r["size"], r["qty"]) for r in orders[0].rows],
			[("SUB50284", "Black", "S", 10), ("SUB50284", "Navy Blue", "M", 10)])
		self.assertEqual(imp.customer_order, "CO-TEST")


class TestMatchAgain(ImportCase):
	def imp_with_key(self):
		imp = self.make([item("SUB50284")], file_hash="abc")
		with ch.patched(ch.controller):
			imp.extraction_key = imp.extraction_inputs_key("abc")
		imp.current_file_hash = lambda: "abc"
		imp.read_sheets = mock.Mock(return_value=[])
		imp.extract_rows = mock.Mock()
		return imp

	def test_match_again_does_not_read_the_file(self):
		imp = self.imp_with_key()
		with ch.patched(ch.controller, get_all=get_all()):
			imp.match()
		imp.read_sheets.assert_not_called()
		imp.extract_rows.assert_not_called()
		self.assertEqual(imp.items[0].style, "SUB50284")
		self.assertIsNotNone(imp.matched_on)

	def test_changed_file_is_read_again_and_the_user_is_told_why(self):
		imp = self.imp_with_key()
		imp.current_file_hash = lambda: "def"
		told = []
		with ch.patched(ch.controller, get_all=get_all(), msgprint=lambda msg, **k: told.append(msg)):
			imp.match()
		imp.extract_rows.assert_called_once()
		self.assertIn("the attached file is not the one that was read", told[0])

	def test_changed_mapping_is_read_again(self):
		imp = self.imp_with_key()
		imp.append("mappings", {"sheet_name": "PO", "column_letter": "C", "target": "Size Qty", "size": "S"})
		told = []
		with ch.patched(ch.controller, get_all=get_all(), msgprint=lambda msg, **k: told.append(msg)):
			imp.match()
		imp.extract_rows.assert_called_once()
		self.assertIn("column mapping", told[0])

	def test_import_read_before_phase_4_is_read_again_once(self):
		imp = self.imp_with_key()
		imp.extraction_key = None
		with ch.patched(ch.controller, get_all=get_all(), msgprint=lambda *a, **k: None):
			imp.match()
		imp.extract_rows.assert_called_once()

	def test_warnings_from_reading_are_kept_when_only_matching(self):
		imp = self.imp_with_key()
		imp.extraction_warnings = "Must fix: Sheet PO cells E2: Formula result is not saved in this workbook."
		with ch.patched(ch.controller, get_all=get_all()):
			imp.match()
		self.assertIn("Must fix: Sheet PO cells E2", imp.warnings)


if __name__ == "__main__":
	unittest.main()
