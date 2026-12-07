"""Phase 6: the Order Summary's data (review.py) against the rows it summarises.

Every figure the page shows comes from these functions, so each is checked against a sum worked out
here from the rows themselves. No database: frappe.get_all answers from the fake import's rows.
"""

import datetime
import json
import os
import time
import types
import unittest
from unittest import mock

from . import controller_harness as ch  # noqa: I001 (sets up frappe first)
from .. import review as rv
from .test_regressions import HEADER, controller_read, h

HERE = os.path.dirname(__file__)


class D(dict):
	"""frappe._dict: a dict whose keys are also attributes."""

	__getattr__ = dict.get


def item(idx, style, color, size, qty, linked=True, sheet="PO", row_no=None, original=None, team_text=None, team=None, description=None):
	return {
		"idx": idx, "sheet": sheet, "row_no": row_no or idx + 1, "source": f"C{idx + 1}",
		"original_style_code": original or style, "normalized_style_code": style.lower(), "style_code": style,
		"style": style if linked else None, "product_description": description, "colorway": None,
		"team_text": team_text, "team": team, "color_text": color, "color": color if linked else None,
		"size_text": size, "size": size, "qty": qty,
	}


def make_import(items, matches=(), **values):
	values.setdefault("customer", "CUST-1")
	values.setdefault("customer_po_number", "4501")
	values.setdefault("order_date", datetime.date(2026, 12, 1))
	values.setdefault("status", "Matched")
	imp = ch.FakeImport(items=list(items), matches=list(matches), **values)
	imp.has_permission = lambda *a, **k: True
	return imp


def site(imp, orders=(), sizes=None, may_create=True, exists=None):
	"""Patch frappe for review.py: rows from the import, Customer Orders, Sizes, permissions."""

	def get_all(doctype, filters=None, fields=None, **kwargs):
		if doctype == "Customer Order Import Item":
			return [D({f: r.get(f) for f in rv.ITEM_FIELDS}) for r in imp.items]
		if doctype == "Customer Order":
			return [types.SimpleNamespace(name=n, customer_po_number=p) for n, p in orders if (filters or {}).get("customer") == imp.customer]
		if doctype == "Size":
			return [D(name=n, sort_order=o) for n, o in (sizes or {}).items()]
		return []

	db = ch.make_db(exists=exists or (lambda *a, **k: None), get_value=lambda *a, **k: "Draft")
	stack = ch.patched(rv, get_doc=lambda *a, **k: imp, get_all=get_all, db=db, has_permission=lambda *a, **k: may_create)
	stack.enter_context(mock.patch.object(ch.controller.frappe, "get_all", get_all))
	return stack


def match(kind, text, decision, category, proposed=None, normalized=None, alternatives=None):
	return {"match_for": kind, "text_in_file": text, "decision": decision, "category": category, "proposed": proposed,
		"normalized_text": normalized or text.lower(), "rows": 1, "method": "test", "reason": f"{text}: {category}",
		"alternatives": alternatives, "remember": 0}


ORDER = [
	item(1, "TRK100", "Black", "S", 10, description="Track jacket"),
	item(2, "TRK100", "Black", "M", 20),
	item(3, "TRK100", "Navy", "S", 5),
	item(4, "TRK100", "Navy", "XL", 7),
	item(5, "POLO-77", "White", "L", 12),
	item(6, "POLO-77", "White", "M", 8),
	item(7, "HD9", "Red", "M", 4, linked=False),
]


class TestOverview(unittest.TestCase):
	def overview(self, imp, **kw):
		with site(imp, **kw):
			return rv.get_overview(imp.name)

	def test_figures_are_those_of_the_rows(self):
		o = self.overview(make_import(ORDER))
		m = o["metrics"]
		self.assertEqual((m["styles"], m["colors"], m["sizes"], m["rows"]), (3, 4, 4, 7))
		self.assertEqual(m["qty"], sum(r["qty"] for r in ORDER))
		self.assertEqual((m["matched_rows"], m["unmatched_rows"]), (6, 1))

	def test_check_counts_are_the_checks_of_now(self):
		o = self.overview(make_import(ORDER))
		critical = [c for c in o["checks"] if c["level"] == "Critical"]
		self.assertEqual(o["metrics"]["critical"], len(critical))
		self.assertEqual({c["issue_code"] for c in critical}, {"MATCH_STYLE_MISSING", "MATCH_COLOR_MISSING"})
		# the style of the first row with the problem, for "Open style"
		self.assertEqual({c["style"] for c in critical}, {"HD9"})

	def test_header(self):
		o = self.overview(make_import(ORDER, customer_name="Kappa Sports", ship_date=datetime.date(2027, 1, 15), file_name="PO 4501.xlsx"))
		hd = o["header"]
		self.assertEqual((hd["customer_name"], hd["customer_po_number"], hd["ship_date"], hd["file_name"]), ("Kappa Sports", "4501", datetime.date(2027, 1, 15), "PO 4501.xlsx"))

	def test_saved_checks_that_differ_are_reported(self):
		imp = make_import(ORDER)
		self.assertTrue(self.overview(imp)["checks_saved_differ"])  # never validated
		with site(imp):
			imp.run_checks()
		self.assertFalse(self.overview(imp)["checks_saved_differ"])


class TestReadiness(unittest.TestCase):
	def readiness(self, imp, **kw):
		with site(imp, **kw):
			return rv.get_overview(imp.name)["readiness"]

	def linked(self):
		return [r for r in ORDER if r["style"]]

	def test_ready(self):
		r = self.readiness(make_import(self.linked()))
		self.assertEqual((r["state"], r["can_generate"]), ("Ready for Generation", True))
		self.assertTrue(all(i["ok"] for i in r["items"]))

	def test_critical_blocks(self):
		r = self.readiness(make_import(ORDER))
		self.assertEqual((r["state"], r["can_generate"]), ("Generation Blocked", False))
		self.assertFalse(next(i for i in r["items"] if i["key"] == "mapping")["ok"])

	def test_duplicate_blocks(self):
		r = self.readiness(make_import(self.linked()), orders=[("CO-0001", "PO#4501")])
		self.assertEqual(r["state"], "Generation Blocked")
		dup = next(i for i in r["items"] if i["key"] == "duplicate")
		self.assertFalse(dup["ok"])
		self.assertIn("CO-0001", dup["detail"])

	def test_user_without_permission_cannot_generate(self):
		r = self.readiness(make_import(self.linked()), may_create=False)
		self.assertEqual((r["state"], r["can_generate"]), ("Generation Blocked", False))
		self.assertFalse(next(i for i in r["items"] if i["key"] == "permission")["ok"])

	def test_warnings_ask_for_review_but_allow_generate(self):
		r = self.readiness(make_import(self.linked(), allow_duplicate_po=1), orders=[("CO-0001", "4501")])
		self.assertEqual((r["state"], r["can_generate"], r["warnings"]), ("Review Required", True, 1))

	def test_plan_production_needs_approval(self):
		r = self.readiness(make_import(self.linked(), plan_production=1, status="Validated"))
		self.assertEqual((r["state"], r["can_generate"]), ("Review Required", False))

	def test_already_generated(self):
		r = self.readiness(make_import(self.linked(), customer_order="CO-0009", status="Completed"), exists=lambda *a, **k: True)
		self.assertEqual((r["state"], r["can_generate"], r["customer_order"]), ("Already Generated", False, "CO-0009"))


class TestStyles(unittest.TestCase):
	def styles(self, imp, **query):
		with site(imp):
			return rv.get_styles(imp.name, **query)

	def test_one_line_per_style_with_its_totals(self):
		d = self.styles(make_import(ORDER))
		by = {s["style_code"]: s for s in d["rows"]}
		self.assertEqual(set(by), {"TRK100", "POLO-77", "HD9"})
		self.assertEqual((by["TRK100"]["colors"], by["TRK100"]["sizes"], by["TRK100"]["qty"]), (2, 3, 42))
		self.assertEqual(by["TRK100"]["description"], "Track jacket")
		self.assertEqual(sum(s["qty"] for s in d["rows"]), sum(r["qty"] for r in ORDER))

	def test_original_code_is_the_key(self):
		rows = [item(1, "E271", "Black", "S", 3, original="E271-GEO"), item(2, "E271", "Black", "M", 4, original="E271-GEO")]
		d = self.styles(make_import(rows))
		self.assertEqual([s["style_code"] for s in d["rows"]], ["E271-GEO"])

	def test_match_and_validation_status(self):
		matches = [match("Style", "HD9", "Suggested", "Medium", proposed="HD-9")]
		d = self.styles(make_import(ORDER, matches=matches))
		by = {s["style_code"]: s for s in d["rows"]}
		self.assertEqual((by["HD9"]["match_status"], by["HD9"]["validation"]), ("Suggested", "Critical"))
		self.assertEqual((by["TRK100"]["match_status"], by["TRK100"]["validation"]), ("Matched", "OK"))

	def test_ambiguous_and_not_found(self):
		d = self.styles(make_import(ORDER, matches=[match("Style", "HD9", "Not Found", "Ambiguous", alternatives="HD-9, HD-90")]))
		self.assertEqual({s["style_code"]: s["match_status"] for s in d["rows"]}["HD9"], "Ambiguous")
		d = self.styles(make_import(ORDER))
		self.assertEqual({s["style_code"]: s["match_status"] for s in d["rows"]}["HD9"], "Not Found")

	def test_search_filter_sort_and_pages_are_done_on_the_server(self):
		imp = make_import(ORDER)
		self.assertEqual([s["style_code"] for s in self.styles(imp, search="polo")["rows"]], ["POLO-77"])
		self.assertEqual([s["style_code"] for s in self.styles(imp, validation_status="Critical")["rows"]], ["HD9"])
		self.assertEqual([s["style_code"] for s in self.styles(imp, match_status="Not Found")["rows"]], ["HD9"])
		self.assertEqual([s["qty"] for s in self.styles(imp, sort_by="qty", sort_order="desc")["rows"]], [42, 20, 4])
		page = self.styles(imp, start=1, page_length=1)
		self.assertEqual((page["total"], len(page["rows"]), page["rows"][0]["style_code"]), (3, 1, "POLO-77"))  # HD9, POLO-77, TRK100
		self.assertEqual(self.styles(imp, page_length=100000)["page_length"], rv.MAX_PAGE_LENGTH)


class TestStyleDetail(unittest.TestCase):
	def style(self, imp, code, **kw):
		with site(imp, **kw):
			return rv.get_style(imp.name, code)

	def test_size_matrix(self):
		d = self.style(make_import(ORDER), "TRK100")
		self.assertEqual(d["sizes"], ["S", "M", "XL"])  # garment order, not file order
		by = {c["color"]: c for c in d["colors"]}
		self.assertEqual(by["Black"]["sizes"], {"S": 10, "M": 20, "XL": 0})
		self.assertEqual(by["Navy"]["sizes"], {"S": 5, "M": 0, "XL": 7})
		self.assertEqual(d["size_totals"], {"S": 15, "M": 20, "XL": 7})
		self.assertEqual((by["Black"]["qty"], by["Navy"]["qty"], d["qty"]), (30, 12, 42))
		self.assertEqual(sum(d["size_totals"].values()), sum(c["qty"] for c in d["colors"]))

	def test_size_sort_order_of_the_size_record_wins(self):
		d = self.style(make_import(ORDER), "TRK100", sizes={"XL": 1, "S": 2, "M": 3})
		self.assertEqual(d["sizes"], ["XL", "S", "M"])

	def test_codes_matches_checks_and_rows(self):
		matches = [match("Style", "HD9", "Suggested", "Medium", proposed="HD-9"), match("Color", "Red", "Not Found", "No Match", normalized="red")]
		d = self.style(make_import(ORDER, matches=matches), "HD9")
		self.assertEqual((d["original_style_code"], d["normalized_style_code"]), ("HD9", "hd9"))
		self.assertEqual({m["match_for"] for m in d["matches"]}, {"Style", "Color"})
		self.assertEqual({c["issue_code"] for c in d["checks"]}, {"MATCH_STYLE_MISSING", "MATCH_COLOR_MISSING"})
		self.assertEqual(d["colors"][0]["normalized"], "red")
		self.assertEqual(d["colors"][0]["match_status"], "Not Found")
		self.assertEqual(d["rows_total"], 1)

	def test_style_validation_follows_its_rows(self):
		self.assertEqual((self.style(make_import(ORDER), "HD9")["validation"], self.style(make_import(ORDER), "HD9")["linked"]), ("Critical", False))
		self.assertEqual((self.style(make_import(ORDER), "TRK100")["validation"], self.style(make_import(ORDER), "TRK100")["linked"]), ("OK", True))

	def test_every_unlinked_style_is_critical_in_the_list(self):
		rows = ORDER + [item(8, "HD10", "Red", "S", 2, linked=False)]
		with site(make_import(rows)):
			d = rv.get_styles("COI-TEST-0001")
		self.assertEqual({s["style_code"]: s["validation"] for s in d["rows"]}, {"TRK100": "OK", "POLO-77": "OK", "HD9": "Critical", "HD10": "Critical"})

	def test_unknown_style(self):
		with self.assertRaises(ch.Thrown):
			self.style(make_import(ORDER), "NOPE")


class TestChecksPaged(unittest.TestCase):
	def test_filtered_and_paged_on_the_server(self):
		rows = [item(i, "REP", "Black", "S", 1) for i in range(1, 302)]  # 300 repeats of row 1
		imp = make_import(rows, ship_date=datetime.date(2026, 11, 1))
		with site(imp):
			first = rv.get_checks(imp.name, level="Critical", page_length=100)
			last = rv.get_checks(imp.name, level="Critical", start=300, page_length=100)
			found = rv.get_checks(imp.name, search="ship date")
			overview = rv.get_overview(imp.name)
		self.assertEqual(first["counts"], {"": 301, "Critical": 301, "Warning": 0, "Info": 0})
		self.assertEqual((first["total"], len(first["rows"]), len(last["rows"])), (301, 100, 1))
		self.assertEqual([c["issue_code"] for c in found["rows"]], ["ORDER_SHIP_BEFORE_ORDER"])
		self.assertEqual((len(overview["checks"]), overview["checks_total"], overview["metrics"]["critical"]), (rv.OVERVIEW_CHECKS, 301, 301))
		self.assertEqual(first["rows"][1]["style"], "REP")


class TestFocusRow(unittest.TestCase):
	def test_page_of_the_row_named_by_a_check(self):
		rows = [item(i, "BIG", "Black", "S", 1) for i in range(1, 251)]
		with site(make_import(rows)):
			d = rv.get_style("COI-TEST-0001", "BIG", page_length=100, focus_row=230)
		self.assertEqual((d["start"], d["focus_row"]), (200, 230))
		self.assertIn(230, [r["idx"] for r in d["rows"]])


class TestSetSheets(unittest.TestCase):
	def imp(self, **values):
		imp = make_import(ORDER, sheets=[{"sheet_name": "PO", "include": 1, "header_row": 5}, {"sheet_name": "Notes", "include": 1, "header_row": 0}], **values)
		return imp

	def call(self, imp, included):
		run_action = mock.Mock(return_value={"done": 1, "summary": {}})
		with ch.patched(ch.controller, get_doc=lambda *a, **k: imp), mock.patch.object(ch.controller, "run_action", run_action):
			return ch.controller.set_sheets(imp.name, included), run_action

	def test_sheet_left_out_and_read_again(self):
		imp = self.imp()
		result, run_action = self.call(imp, ["PO"])
		self.assertEqual([(r.sheet_name, r.include) for r in imp.sheets], [("PO", 1), ("Notes", 0)])
		self.assertEqual((result["changed"], imp.saved), (1, 1))
		run_action.assert_called_once_with(imp.name, "extract")  # read again, not analyzed from scratch

	def test_nothing_changed(self):
		imp = self.imp()
		result, run_action = self.call(imp, '["PO", "Notes"]')
		self.assertEqual((result, imp.saved), ({"changed": 0}, 0))
		run_action.assert_not_called()

	def test_refused(self):
		for included, values in ((["Other"], {}), ([], {}), (["PO"], {"status": "Completed"})):
			imp = self.imp(**values)
			with self.assertRaises(ch.Thrown):
				self.call(imp, included)
			self.assertEqual(imp.saved, 0)

	def test_needs_write_permission(self):
		imp = self.imp()
		imp.check_permission = mock.Mock(side_effect=ch.PermissionDenied)
		with self.assertRaises(ch.PermissionDenied):
			self.call(imp, ["PO"])


class TestColors(unittest.TestCase):
	def test_colors_of_the_order(self):
		imp = make_import(ORDER, matches=[match("Color", "Red", "Suggested", "Medium", proposed="Crimson", alternatives="Crimson, Scarlet")])
		with site(imp):
			d = rv.get_colors(imp.name)
		self.assertEqual(d["colors"][0]["color_text"], "Red")  # the open ones first
		self.assertEqual((d["colors"][0]["match_status"], d["colors"][0]["alternatives"]), ("Suggested", "Crimson, Scarlet"))
		by = {c["color_text"]: c for c in d["colors"]}
		self.assertEqual((by["Black"]["qty"], by["Black"]["styles"]), (30, 1))
		self.assertEqual(sum(d["size_totals"].values()), sum(r["qty"] for r in ORDER))
		self.assertEqual(sum(c["qty"] for c in d["colors"]), sum(r["qty"] for r in ORDER))


class TestQuantities(unittest.TestCase):
	def test_totals_from_a_real_file_that_agrees(self):
		rows = [HEADER, ["TRK100", "Black", 10, 20, 30, 60], ["TRK200", "Navy", 1, 2, 3, 6], ["TOTAL", None, None, None, None, 66]]
		imp, _e = controller_read(h.xlsx(rows), order_date=datetime.date(2026, 12, 1), customer_po_number="4501")
		imp.has_permission = lambda *a, **k: True
		with site(imp):
			d = rv.get_quantities(imp.name)
		self.assertEqual((d["total"], d["by_size_total"], d["by_color_total"], d["file_total"]), (66, 66, 66, 66))
		self.assertEqual(d["sheets"][0]["row_totals_stated"], 66)
		self.assertEqual(d["sheets"][0]["rows_with_total"], 2)
		self.assertEqual(d["differences"], [])

	def test_differences_name_their_row_and_style(self):
		rows = [HEADER, ["TRK100", "Black", 10, 20, 30, 60], ["TRK200", "Navy", 1, 2, 3, 9], ["TOTAL", None, None, None, None, 70]]
		imp, _e = controller_read(h.xlsx(rows), order_date=datetime.date(2026, 12, 1), customer_po_number="4501")
		imp.has_permission = lambda *a, **k: True
		with site(imp):
			d = rv.get_quantities(imp.name)
			style = rv.get_style(imp.name, "TRK200")
		row = next(x for x in d["differences"] if x["kind"] == "row")
		self.assertEqual((row["row_no"], row["style_code"], row["color"], row["expected"], row["actual"], row["difference"]), (3, "TRK200", "Navy", 9, 6, -3))
		total = next(x for x in d["differences"] if x["kind"] == "total")
		self.assertEqual((total["row_no"], total["expected"], total["actual"], total["difference"]), (4, 70, 66, -4))
		self.assertEqual(d["file_total"], 70)
		self.assertEqual(style["quantity_differences"], [{"sheet": "PO", "row_no": 3, "expected": 9, "actual": 6, "code": "QTY_SIZE_TOTAL_MISMATCH"}])

	def test_file_with_no_total(self):
		header = [x for x in HEADER if x != "Total"]
		imp, _e = controller_read(h.xlsx([header, ["TRK100", "Black", 10, 20, 30]]), order_date=datetime.date(2026, 12, 1), customer_po_number="4501")
		imp.has_permission = lambda *a, **k: True
		with site(imp):
			d = rv.get_quantities(imp.name)
		self.assertEqual((d["file_total"], d["sheets"][0]["no_total"]), (None, True))

	def test_file_totals_are_not_a_check(self):
		rows = [HEADER, ["TRK100", "Black", 10, 20, 30, 60], ["TOTAL", None, None, None, None, 60]]
		imp, _e = controller_read(h.xlsx(rows), order_date=datetime.date(2026, 12, 1), customer_po_number="4501")
		self.assertNotIn("READ_FILE_TOTALS", [c.issue_code for c in imp.checks])
		self.assertIn("READ_FILE_TOTALS", [i["code"] for i in json.loads(imp.read_issues)])


class TestMatches(unittest.TestCase):
	def test_open_lines_first_and_filters(self):
		matches = [match("Style", "TRK100", "Confirmed", "Exact", proposed="TRK100"), match("Color", "Red", "Not Found", "No Match"),
			match("Size", "XXXXL", "Suggested", "Low", proposed="4XL")]
		imp = make_import(ORDER, matches=matches)
		with site(imp):
			all_lines = rv.get_matches(imp.name)["matches"]
			open_lines = rv.get_matches(imp.name, state="open")["matches"]
			colors = rv.get_matches(imp.name, match_for="Color")["matches"]
		self.assertEqual([m["decision"] for m in all_lines], ["Not Found", "Suggested", "Confirmed"])
		self.assertEqual([m["text_in_file"] for m in open_lines], ["Red", "XXXXL"])
		self.assertEqual([m["text_in_file"] for m in colors], ["Red"])

	def test_reading_needs_permission(self):
		imp = make_import(ORDER)
		imp.check_permission = mock.Mock(side_effect=ch.PermissionDenied)
		with site(imp), self.assertRaises(ch.PermissionDenied):
			rv.get_overview(imp.name)


class TestNothingIsWritten(unittest.TestCase):
	def test_review_saves_nothing(self):
		imp = make_import(ORDER)
		with site(imp):
			for fn in (rv.get_overview, rv.get_styles, rv.get_colors, rv.get_quantities, rv.get_matches):
				fn(imp.name)
			rv.get_style(imp.name, "TRK100")
		self.assertEqual(imp.saved, 0)
		self.assertFalse(getattr(imp, "comments", []))


class TestLargeOrder(unittest.TestCase):
	"""20,000 rows: 500 styles x 4 colors x 10 sizes."""

	def test_large_order_is_summarised_quickly_and_completely(self):
		sizes = ["XS", "S", "M", "L", "XL", "2XL", "3XL", "4XL", "5XL", "6XL"]
		rows, idx = [], 0
		for s in range(500):
			for c in ("Black", "Navy", "White", "Red"):
				for z in sizes:
					idx += 1
					rows.append(item(idx, f"ST{s:04d}", c, z, (idx % 7) + 1))
		imp = make_import(rows)
		with site(imp):
			t = time.perf_counter()
			o = rv.get_overview(imp.name)
			t_overview = time.perf_counter() - t
			t = time.perf_counter()
			page = rv.get_styles(imp.name, start=450, page_length=50)
			t_styles = time.perf_counter() - t
			t = time.perf_counter()
			one = rv.get_style(imp.name, "ST0250")
			t_style = time.perf_counter() - t
			last = rv.get_style(imp.name, "ST0250", start=30, page_length=25)
		self.assertEqual(o["metrics"]["rows"], 20000)
		self.assertEqual(o["metrics"]["qty"], sum(r["qty"] for r in rows))
		self.assertEqual((page["total"], len(page["rows"]), page["rows"][-1]["style_code"]), (500, 50, "ST0499"))
		self.assertEqual(one["qty"], sum(r["qty"] for r in rows if r["style_code"] == "ST0250"))
		self.assertEqual((len(one["rows"]), one["rows_total"]), (40, 40))
		self.assertEqual([r["idx"] for r in last["rows"]], [r["idx"] for r in rows if r["style_code"] == "ST0250"][30:])  # paged, not dropped
		print(f"\n  20,000 rows: overview {t_overview * 1000:.0f} ms, styles page {t_styles * 1000:.0f} ms, one style {t_style * 1000:.0f} ms")
		self.assertLess(max(t_overview, t_styles, t_style), 3.0)


class TestPage(unittest.TestCase):
	PAGE = os.path.join(HERE, "..", "..", "..", "page", "order_summary")

	def test_page_roles_are_the_roles_of_the_import(self):
		with open(os.path.join(self.PAGE, "order_summary.json")) as f:
			page = {r["role"] for r in json.load(f)["roles"]}
		with open(os.path.join(HERE, "..", "customer_order_import.json")) as f:
			doctype = {p["role"] for p in json.load(f)["permissions"] if p.get("read")}
		self.assertEqual(page, doctype)

	def test_page_calls_only_existing_server_methods(self):
		with open(os.path.join(self.PAGE, "order_summary.js")) as f:
			js = f.read()
		import re

		called = set(re.findall(r'(?:call\(|OS_API \+ )"((?:review|generation|customer_order_import)\.[a-z_.]+)"', js))
		called |= {f"review.{m}" for m in re.findall(r'this\.call\("review\.([a-z_]+)"', js)}
		methods = set(re.findall(r'method: "([a-z_]+)"', js)) - {"run_doc_method"}
		for path in called:
			module, fn = path.rsplit(".", 1)
			mod = {"review": rv, "generation": ch.generation, "customer_order_import": ch.controller}[module.split(".")[0]]
			self.assertTrue(callable(getattr(mod, fn, None)), path)
		for m in methods:
			self.assertTrue(callable(getattr(ch.controller.CustomerOrderImport, m, None)), m)
		self.assertIn("generation.generate", js)
		self.assertNotRegex(js, r"\b(4501|demo|sample data|lorem)\b")


if __name__ == "__main__":
	unittest.main()
