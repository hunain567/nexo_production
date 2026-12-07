"""Phase 5: duplicate POs, quantity checks, the file's fingerprint, structured checks and the server-side
Generate gate (D7, D8, D9, D15).

These tests run without a site: frappe.db is a stand-in (controller_harness). What needs a real database
(the row lock, GET_LOCK between two connections, rollback of inserted records) is in test_site_validation.py.
"""

import datetime
import hashlib
import os
import tempfile
import types
import unittest
from unittest import mock

from . import controller_harness as ch  # noqa: I001 (sets up frappe first)
from .. import validation as va
from .test_regressions import HEADER, complete_import, controller_read, h


def full_import(**values):
	"""complete_import (every field and row filled and linked), with any field replaced."""
	imp = complete_import()
	for key, value in values.items():
		imp.set(key, value)
	return imp


def reading_problems(imp):
	"""Critical checks about what was read (the rows of these small files are not linked to records)."""
	return [c.message for c in imp.checks if c.level == "Critical" and c.category == "Reading"]


def order(name, po, status="Draft"):
	return types.SimpleNamespace(name=name, customer_po_number=po, status=status)


def orders_db(orders, customer="CUST-1"):
	"""frappe.get_all that knows some Customer Orders (of one customer) and no other imports."""
	calls = []

	def get_all(doctype, filters=None, *args, **kwargs):
		calls.append((doctype, filters))
		if doctype == "Customer Order" and (filters or {}).get("customer") == customer:
			return [o for o in orders if o.status != "Cancelled"]
		return []

	get_all.calls = calls
	return get_all


def checks_of(imp, **patches):
	with ch.patched(ch.controller, **patches):
		imp.run_checks()
	return list(imp.checks)


def codes(checks, level=None):
	return [c.issue_code for c in checks if level is None or c.level == level]


def generate(imp, run_step=None, **patches):
	run_step = run_step or mock.Mock()
	patches.setdefault("get_doc", lambda *a, **k: imp)
	with ch.patched(ch.generation, **patches), mock.patch.object(ch.generation, "run_step", run_step):
		result = ch.generation.generate(imp.name)
	return result, run_step


# ------------------------------------------------------------------ D7 duplicates


class TestPOKey(unittest.TestCase):
	def test_same_po_written_differently(self):
		for written in ("4501", " 4501 ", "po 4501", "PO#4501", "PO No. 4501", "P.O. 4501", "po-4501", "PO: 4501"):
			self.assertEqual(va.po_key(written), "4501", written)

	def test_different_pos_stay_different(self):
		# A leading zero or a hyphen inside the number may be another order: never treated as the same.
		self.assertNotEqual(va.po_key("4501"), va.po_key("04501"))
		self.assertNotEqual(va.po_key("4501"), va.po_key("45-01"))
		self.assertNotEqual(va.po_key("4501"), va.po_key("4501A"))

	def test_po_that_starts_with_letters(self):
		self.assertEqual(va.po_key("POLO-77"), "LO-77")  # 'PO' is taken as the prefix only before a letter or digit
		self.assertEqual(va.po_key("AE45323"), "AE45323")


class TestDuplicates(unittest.TestCase):
	def test_existing_order_with_the_same_po_is_critical(self):
		imp = full_import(customer_po_number="4501")
		checks = checks_of(imp, get_all=orders_db([order("CO-0001", "PO# 4501")]))
		dup = [c for c in checks if c.issue_code == "DUP_ORDER_EXISTS"]
		self.assertEqual(len(dup), 1)
		self.assertEqual(dup[0].level, "Critical")
		self.assertEqual(dup[0].blocks_generation, 1)
		self.assertIn("CO-0001", dup[0].message)
		self.assertEqual(imp.existing_customer_order, "CO-0001")

	def test_same_po_for_another_customer_is_not_a_duplicate(self):
		imp = full_import(customer="CUST-2", customer_po_number="4501")
		checks = checks_of(imp, get_all=orders_db([order("CO-0001", "4501")], customer="CUST-1"))
		self.assertNotIn("DUP_ORDER_EXISTS", codes(checks))

	def test_cancelled_order_is_not_a_duplicate(self):
		get_all = orders_db([order("CO-0001", "4501", status="Cancelled")])
		checks = checks_of(complete_import(), get_all=get_all)
		self.assertNotIn("DUP_ORDER_EXISTS", codes(checks))
		# and the query itself leaves cancelled orders out
		self.assertIn(("Customer Order", {"customer": "CUST-1", "status": ("!=", "Cancelled")}), get_all.calls)

	def test_allow_same_po_again_makes_it_a_warning(self):
		imp = full_import(allow_duplicate_po=1)
		checks = checks_of(imp, get_all=orders_db([order("CO-0001", "4501")]))
		self.assertEqual(codes(checks), ["DUP_ORDER_ALLOWED"])
		self.assertEqual(checks[0].level, "Warning")

	def test_another_open_import_of_the_po_is_a_warning(self):
		def get_all(doctype, filters=None, *args, **kwargs):
			if doctype == "Customer Order Import" and "customer" in (filters or {}):
				return [types.SimpleNamespace(name="COI-0002", customer_po_number="PO 4501")]
			return []

		checks = checks_of(complete_import(), get_all=get_all)
		self.assertEqual([(c.issue_code, c.level) for c in checks], [("DUP_IMPORT", "Warning")])

	def test_generate_looks_again_and_makes_nothing(self):
		imp = full_import(status="Matched", existing_customer_order=None)  # nothing found when analyzed
		result, run_step = generate(imp, get_all=orders_db([order("CO-0001", "4501")]))
		run_step.assert_not_called()
		self.assertEqual((result["blocked"], result["code"]), (1, "GEN_CHECKS_FAILED"))
		self.assertTrue(any("CO-0001" in r for r in result["reasons"]))
		self.assertTrue(any(c.startswith("Duplicate found") for c in imp.comments), imp.comments)
		self.assertTrue(any(c.startswith("Generate stopped (GEN_CHECKS_FAILED)") for c in imp.comments), imp.comments)


class TestRepeatedGenerate(unittest.TestCase):
	def test_second_click_finds_the_order_of_the_first(self):
		imp = full_import(status="Matched", customer_order="CO-0001")
		result, run_step = generate(imp, db=ch.make_db(exists=lambda *a, **k: True))
		run_step.assert_not_called()
		self.assertEqual(result["code"], "GEN_ALREADY_MADE")

	def test_import_row_is_locked_before_anything_is_checked(self):
		queries = []

		def sql(query, *args, **kwargs):
			queries.append(query)
			return ch.fake_sql(query)

		imp = full_import(status="Matched")
		reloads = mock.Mock()
		imp.reload = reloads
		generate(imp, db=ch.make_db(sql=sql))
		self.assertIn("for update", queries[0])
		reloads.assert_called_once()  # what another request saved is read after the lock

	def test_lock_held_by_another_request(self):
		def sql(query, *args, **kwargs):
			return [[0]] if "get_lock" in query else ch.fake_sql(query)

		imp = full_import(status="Matched")
		result, run_step = generate(imp, db=ch.make_db(sql=sql))
		run_step.assert_not_called()
		self.assertEqual(result["code"], "GEN_IN_PROGRESS")

	def test_lock_is_released_when_the_transaction_ends(self):
		after_commit, after_rollback, queries = [], [], []

		def sql(query, *args, **kwargs):
			queries.append((query, args))
			return ch.fake_sql(query)

		db = ch.make_db(sql=sql, after_commit=types.SimpleNamespace(add=after_commit.append),
			after_rollback=types.SimpleNamespace(add=after_rollback.append))
		generate(full_import(status="Matched"), db=db)
		self.assertEqual(len(after_commit), 1)
		self.assertEqual(len(after_rollback), 1)
		lock = next(args[0][0] for query, args in queries if "get_lock" in query)
		with ch.patched(ch.generation, db=db):
			after_commit[0]()
		self.assertEqual(queries[-1], ("select release_lock(%s)", ((lock,),)))

	def test_lock_name_is_the_same_for_the_same_po_written_differently(self):
		self.assertEqual(ch.generation.order_lock_name("CUST-1", "PO#4501"), ch.generation.order_lock_name("CUST-1", " 4501"))
		self.assertNotEqual(ch.generation.order_lock_name("CUST-1", "4501"), ch.generation.order_lock_name("CUST-2", "4501"))
		self.assertLessEqual(len(ch.generation.order_lock_name("C" * 140, "4501")), 64)  # MariaDB's limit


# ------------------------------------------------------------------ D8 quantities


class TestQuantities(unittest.TestCase):
	def test_size_quantities_that_do_not_add_up_to_the_total(self):
		imp, errors = controller_read(h.xlsx([HEADER, ["TRK100", "Black", 10, 20, 30, 70]]),
			order_date=datetime.date(2026, 12, 1), customer_po_number="4501")
		qty = [c for c in imp.checks if c.issue_code == "QTY_SIZE_TOTAL_MISMATCH"]
		self.assertEqual(len(qty), 1)
		self.assertEqual((qty[0].level, qty[0].sheet, qty[0].cell, qty[0].expected, qty[0].actual), ("Critical", "PO", "F2", "70", "60"))
		self.assertEqual(qty[0].item_row, 1)  # the Items row read from it, for Go to Row
		self.assertTrue(errors)

	def test_file_total_row_that_does_not_match(self):
		rows = [HEADER, ["TRK100", "Black", 10, 20, 30, 60], ["TRK200", "Navy", 1, 2, 3, 6], ["TOTAL", None, None, None, None, 70]]
		imp, errors = controller_read(h.xlsx(rows), order_date=datetime.date(2026, 12, 1), customer_po_number="4501")
		qty = [c for c in imp.checks if c.issue_code == "QTY_TOTAL_ROW_MISMATCH"]
		self.assertEqual(len(qty), 1, [c.message for c in imp.checks])
		self.assertEqual((qty[0].expected, qty[0].actual), ("70", "66"))
		self.assertEqual(qty[0].level, "Critical")

	def test_quantities_that_add_up(self):
		rows = [HEADER, ["TRK100", "Black", 10, 20, 30, 60], ["TOTAL", None, None, None, None, 60]]
		imp, _errors = controller_read(h.xlsx(rows), order_date=datetime.date(2026, 12, 1), customer_po_number="4501")
		self.assertEqual(reading_problems(imp), [])
		self.assertFalse([c for c in imp.checks if c.issue_code.startswith("QTY_")])

	def test_file_with_no_total_is_noted_and_not_blocking(self):
		header = [h for h in HEADER if h.upper() != "TOTAL"]
		imp, _errors = controller_read(h.xlsx([header, ["TRK100", "Black", 10, 20, 30]]),
			order_date=datetime.date(2026, 12, 1), customer_po_number="4501")
		self.assertEqual(reading_problems(imp), [])
		info = [c for c in imp.checks if c.issue_code == "READ_NO_FILE_TOTAL"]
		self.assertEqual([(c.level, c.blocks_generation) for c in info], [("Info", 0)])

	def test_zero_or_negative_qty(self):
		imp = complete_import()
		imp.items[0].qty = 0
		self.assertIn("ITEMS_QTY_NOT_POSITIVE", codes(checks_of(imp), "Critical"))

	def test_quantity_is_never_corrected(self):
		imp, _errors = controller_read(h.xlsx([HEADER, ["TRK100", "Black", 10, 20, 30, 70]]),
			order_date=datetime.date(2026, 12, 1), customer_po_number="4501")
		self.assertEqual(sorted(r.qty for r in imp.items), [10, 20, 30])  # as written, not stretched to 70


class TestAcceptQuantityDifferences(unittest.TestCase):
	MISMATCH = [HEADER, ["TRK100", "Black", 10, 20, 30, 70]]

	def read(self):
		imp, _e = controller_read(h.xlsx(self.MISMATCH), order_date=datetime.date(2026, 12, 1), customer_po_number="4501")
		return imp

	def accept(self, imp, reason, roles=("System Manager",), role_setting=None):
		db = ch.make_db(get_single_value=lambda *a, **k: role_setting)
		with ch.patched(ch.controller, db=db, get_roles=lambda *a, **k: list(roles)):
			return imp.accept_quantity_differences(reason)

	def test_accepted_with_reason_becomes_a_warning_and_is_recorded(self):
		imp = self.read()
		self.accept(imp, "Customer confirmed by email the sizes are right")
		qty = [c for c in imp.checks if c.issue_code == "QTY_SIZE_TOTAL_MISMATCH"]
		self.assertEqual(qty[0].level, "Warning")
		self.assertIn("Accepted by test@example.com", qty[0].message)
		self.assertEqual(imp.mismatch_accepted_by, "test@example.com")
		self.assertTrue(any(c.startswith("Quantity differences accepted") for c in imp.comments))
		self.assertEqual(reading_problems(imp), [])

	def test_short_reason_is_refused(self):
		imp = self.read()
		with self.assertRaises(ch.Thrown):
			self.accept(imp, "ok")
		self.assertIsNone(imp.accepted_mismatch_reason)

	def test_user_without_the_role_is_refused(self):
		imp = self.read()
		with self.assertRaises(ch.PermissionDenied):
			self.accept(imp, "Customer confirmed by email", roles=("Sales User",), role_setting="Order Approver")
		with self.assertRaises(ch.PermissionDenied):
			self.accept(imp, "Customer confirmed by email", roles=("Sales User",))  # no role set: System Managers only
		self.assertIsNone(imp.accepted_mismatch_reason)

	def test_user_with_the_role_set_in_settings(self):
		imp = self.read()
		self.accept(imp, "Customer confirmed by email", roles=("Order Approver",), role_setting="Order Approver")
		self.assertEqual(imp.accepted_mismatch_reason, "Customer confirmed by email")

	def test_nothing_to_accept(self):
		imp = complete_import()
		with self.assertRaises(ch.Thrown):
			self.accept(imp, "Customer confirmed by email")

	def test_acceptance_does_not_hold_for_other_differences(self):
		imp = self.read()
		self.accept(imp, "Customer confirmed by email")
		# The file is changed and read again: the difference is not the one accepted.
		other, _e = controller_read(h.xlsx([HEADER, ["TRK100", "Black", 10, 20, 30, 90]]), order_date=datetime.date(2026, 12, 1), customer_po_number="4501")
		imp.read_issues = other.read_issues
		qty = [c for c in checks_of(imp) if c.issue_code == "QTY_SIZE_TOTAL_MISMATCH"]
		self.assertEqual(qty[0].level, "Critical")

	def test_client_cannot_send_the_acceptance_with_generate(self):
		"""Generate takes only the import's name: the acceptance must be on the saved import."""
		import inspect

		self.assertEqual(list(inspect.signature(ch.generation.generate).parameters), ["name"])


# ------------------------------------------------------------------ D9 fingerprint


class TestFingerprint(unittest.TestCase):
	def file(self, content):
		with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as f:
			f.write(content)
		self.addCleanup(os.unlink, f.name)
		return f.name

	def imp(self, content=b"the analyzed file", **values):
		path = self.file(content)
		imp = full_import(file_hash=hashlib.sha256(b"the analyzed file").hexdigest(), **values)
		imp.file_path = lambda: path
		return imp

	def test_same_file(self):
		imp = self.imp()
		with ch.patched(ch.controller):
			imp.extraction_key = imp.extraction_inputs_key(imp.file_hash)
		self.assertEqual(codes(checks_of(imp)), [])

	def test_file_changed(self):
		checks = checks_of(self.imp(b"another file"))
		self.assertEqual(codes(checks, "Critical"), ["FILE_CHANGED"])
		self.assertEqual(checks[0].expected, hashlib.sha256(b"the analyzed file").hexdigest()[:12])

	def test_file_gone(self):
		imp = self.imp()
		imp.file_path = lambda: "/nonexistent/file.xlsx"
		self.assertEqual(codes(checks_of(imp), "Critical"), ["FILE_MISSING"])

	def test_template_changed_after_reading(self):
		modified = {"value": "2026-12-01 10:00:00"}
		db = ch.make_db(get_value=lambda doctype, *a, **k: modified["value"] if doctype == "Customer Order Import Template" else None)
		imp = self.imp(template="Kappa layout", keep_style_codes=1)
		with ch.patched(ch.controller, db=db):
			imp.extraction_key = imp.extraction_inputs_key(imp.file_hash)
		modified["value"] = "2026-12-04 09:00:00"
		self.assertEqual(codes(checks_of(imp, db=db), "Critical"), ["READ_STALE"])

	def test_mapping_changed_after_reading(self):
		imp = self.imp(keep_style_codes=1, mappings=[{"sheet_name": "PO", "column_letter": "C", "target": "Size", "size": "S"}])
		with ch.patched(ch.controller):
			imp.extraction_key = imp.extraction_inputs_key(imp.file_hash)
		imp.mappings[0].size = "M"
		self.assertEqual(codes(checks_of(imp), "Critical"), ["READ_STALE"])

	def test_generate_stops_on_a_changed_file(self):
		imp = self.imp(b"another file", status="Matched")
		result, run_step = generate(imp)
		run_step.assert_not_called()
		self.assertTrue(any("not the one that was read" in r for r in result["reasons"]))


# ------------------------------------------------------------------ D15 structured checks


class TestStructuredChecks(unittest.TestCase):
	def test_every_check_has_a_code_level_and_category(self):
		imp = full_import(customer=None, customer_po_number=None, order_date=None)
		imp.items[0].style = None
		for c in checks_of(imp):
			self.assertTrue(c.issue_code and c.level in ("Critical", "Warning", "Info") and c.category, vars(c))
			self.assertEqual(c.blocks_generation, 1 if c.level == "Critical" else 0)

	def test_critical_first_and_the_same_every_time(self):
		imp = full_import(allow_duplicate_po=1, order_date=None)  # a Warning (the PO is allowed again) and a Critical
		get_all = orders_db([order("CO-0001", "4501")])
		first = [(c.level, c.issue_code, c.message) for c in checks_of(imp, get_all=get_all)]
		second = [(c.level, c.issue_code, c.message) for c in checks_of(imp, get_all=get_all)]
		self.assertEqual(first, second)
		self.assertEqual([lvl for lvl, *_ in first], ["Critical", "Warning"])

	def test_resolution_is_kept_whole(self):
		imp = full_import(warnings="Sheet PO: the size quantities do not add up to the TOTAL column (row 11: sizes 97, total 120).")
		imp.read_issues = None
		action = [c.action for c in checks_of(imp) if c.issue_code == "QTY_SIZE_TOTAL_MISMATCH"]
		long = full_import(read_issues='[{"message": "m", "code": "QTY_SIZE_TOTAL_MISMATCH", "level": "Critical", "action": "' + "word " * 60 + 'end."}]')
		self.assertTrue([c.action for c in checks_of(long)][0].endswith("end. Or, if the order is right as read, accept the difference with a reason."), action)

	def test_the_same_issue_is_listed_once(self):
		imp = full_import(warnings="Sheet PO row 20: the file's total is 1373 but 1288 was read. Check the rows above it.\n"
			"Sheet PO row 20: the file's total is 1373 but 1288 was read. Check the rows above it.")
		self.assertEqual(codes(checks_of(imp)), ["QTY_TOTAL_ROW_MISMATCH"])

	def test_categories(self):
		imp = full_import(customer_po_number=None)
		imp.items[0].size = None
		by_code = {c.issue_code: c.category for c in checks_of(imp)}
		self.assertEqual(by_code["ORDER_NO_PO"], "Checking the Order")
		self.assertEqual(by_code["MATCH_SIZE_MISSING"], "Matching")

	def test_warning_does_not_stop_generate(self):
		imp = full_import(status="Matched", allow_duplicate_po=1)
		result, run_step = generate(imp, get_all=orders_db([order("CO-0001", "4501")]))
		run_step.assert_called_once()
		self.assertNotIsInstance(result, dict)

	def test_ship_date_before_order_date_stops_generate(self):
		"""The Customer Order refuses it; found when a Generate failed in the Phase 6 browser test."""
		imp = full_import(status="Matched", ship_date=datetime.date(2026, 11, 1))
		self.assertIn("ORDER_SHIP_BEFORE_ORDER", codes(checks_of(imp), "Critical"))
		result, run_step = generate(imp)
		run_step.assert_not_called()
		self.assertEqual(result["code"], "GEN_CHECKS_FAILED")

	def test_unclear_date_entered_by_the_user_is_solved(self):
		imp = full_import(read_issues='[{"message": "Must fix (Order Date): Order Date in B2: 03/04/2026 can be read two ways", '
			'"code": "DATE_NOT_CLEAR", "level": "Critical", "field": "Order Date"}]')
		self.assertEqual(codes(checks_of(imp)), [])  # order_date is filled
		imp.order_date = None
		self.assertIn("DATE_NOT_CLEAR", codes(checks_of(imp), "Critical"))


# ------------------------------------------------------------------ the gate and the transaction


class TestGenerateGate(unittest.TestCase):
	def test_user_who_may_not_make_customer_orders(self):
		imp = full_import(status="Matched")
		run_step = mock.Mock()
		with self.assertRaises(ch.PermissionDenied) as raised:
			generate(imp, run_step=run_step, has_permission=lambda *a, **k: False)
		self.assertIn("not allowed to make Customer Orders", str(raised.exception))
		run_step.assert_not_called()

	def test_import_permission_is_checked(self):
		imp = full_import(status="Matched")
		imp.check_permission = mock.Mock(side_effect=PermissionError)
		with self.assertRaises(PermissionError):
			generate(imp)

	def test_plan_production_needs_approval(self):
		imp = full_import(status="Validated", plan_production=1)
		with self.assertRaises(ch.Thrown):
			generate(imp)

	def test_failure_rolls_back_to_the_savepoint_and_can_be_tried_again(self):
		calls = []
		db = ch.make_db(
			savepoint=lambda name: calls.append(("savepoint", name)),
			rollback=lambda save_point=None: calls.append(("rollback", save_point)),
			set_value=lambda doctype, name, values: calls.append(("set_value", values["status"])),
			commit=lambda: calls.append(("commit",)),
		)
		imp = full_import(status="Matched")
		with ch.patched(ch.generation, get_doc=lambda *a, **k: imp, db=db, get_traceback=lambda: "trace"), \
			mock.patch.object(ch.generation, "make_order", side_effect=ValueError("Team list is locked")):
			with self.assertRaises(ch.Thrown):
				ch.generation.generate(imp.name)
		self.assertEqual(calls, [("savepoint", "customer_order_import"), ("rollback", "customer_order_import"),
			("set_value", "Failed"), ("commit",)])
		self.assertTrue(any("failed and nothing was kept: Team list is locked" in c for c in imp.comments))

		# Try Again: the import is Failed, nothing was made, the next Generate runs the step.
		imp.status = "Failed"
		result, run_step = generate(imp)
		run_step.assert_called_once()

	def test_success_is_recorded(self):
		imp = full_import(status="Matched")

		def step(imp, label, method):
			imp.customer_order = "CO-0009"

		imp.learn = lambda: None  # learning is tested in test_matching
		result, _run = generate(imp, run_step=step)
		self.assertEqual(result, "CO-0009")
		self.assertIn("Customer Order CO-0009 made as Draft.", imp.comments)
		self.assertIn("Generate clicked.", imp.comments)

	def test_customer_order_is_made_as_draft_and_not_submitted(self):
		made = []

		class Order(types.SimpleNamespace):
			def append(self, table, row):
				self.__dict__.setdefault(table, []).append(row)

			def insert(self):
				self.name = "CO-0010"
				made.append(self)

			def submit(self):
				raise AssertionError("an imported Customer Order is never submitted")

		imp = full_import(status="Matched")
		with ch.patched(ch.generation, new_doc=lambda doctype: Order(status="Draft")):
			ch.generation.make_order(imp)
		self.assertEqual(made[0].status, "Draft")
		self.assertEqual(imp.customer_order, "CO-0010")


if __name__ == "__main__":
	unittest.main()
