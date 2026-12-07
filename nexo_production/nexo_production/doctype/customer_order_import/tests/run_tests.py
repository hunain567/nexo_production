"""Run the Customer Order Import tests and print one report.

From the app folder (~/frappe-bench/apps/nexo_production), with the bench's Python:

    ../../env/bin/python -m nexo_production.nexo_production.doctype.customer_order_import.tests.run_tests fast
    ../../env/bin/python -m nexo_production.nexo_production.doctype.customer_order_import.tests.run_tests extended
    ../../env/bin/python -m nexo_production.nexo_production.doctype.customer_order_import.tests.run_tests regressions
    ../../env/bin/python -m nexo_production.nexo_production.doctype.customer_order_import.tests.run_tests benchmark

With the site (the same tests with the real Frappe loaded, plus read-only checks of the DocTypes):

    bench --site spry.local execute nexo_production.nexo_production.doctype.customer_order_import.tests.run_tests.run_on_site

fast        every test module; generated suites on 3 seeds (about 12,000 style codes, 600 files)
extended    every test module; generated suites on all seeds (about 79,000 style codes, 10,000 files)
regressions only test_regressions.py (the 16 audit defects)
benchmark   timings and memory of the steps below, on this machine

The exit code is 1 when a test fails, errors, or passes unexpectedly (an expected failure that now passes:
remove its expectedFailure mark).
"""

import os
import sys
import time
import tracemalloc
import unittest

PACKAGE = "nexo_production.nexo_production.doctype.customer_order_import.tests"
MODULES = [
	"test_excel_reader", "test_extractor", "test_matcher", "test_style_detection", "test_quantity_validation",
	"test_document_fields", "test_customer_files", "test_regressions", "test_generated_files", "test_site",
	"test_matching", "test_site_matching", "test_validation", "test_site_validation", "test_review",
	"test_learning", "test_site_learning",
]


class CountingResult(unittest.TextTestResult):
	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		self.passed = []

	def addSuccess(self, test):
		super().addSuccess(test)
		self.passed.append(test)

	def addExpectedFailure(self, test, err):
		# A known defect must fail on its own assertion. Any other exception means the test
		# itself is broken, so it is counted as an error and never hidden as a known defect.
		if issubclass(err[0], AssertionError):
			super().addExpectedFailure(test, err)
		else:
			self.addError(test, err)


def load(group):
	if group == "extended":
		os.environ["COI_FULL_TESTS"] = "1"
	modules = ["test_regressions"] if group == "regressions" else MODULES
	loader = unittest.defaultTestLoader
	return unittest.TestSuite(loader.loadTestsFromName(f"{PACKAGE}.{m}") for m in modules)


def short(test):
	return test.id().replace(PACKAGE + ".", "")


def last_line(trace):
	lines = [line for line in trace.strip().splitlines() if line.strip()]
	return lines[-1][:160] if lines else ""


def report(group, result, seconds):
	from . import helpers

	out = []
	add = out.append
	add("")
	add(f"Customer Order Import tests - {group}")
	add("=" * 60)
	rows = [
		("Total tests", result.testsRun),
		("Passed", len(result.passed)),
		("Failed", len(result.failures)),
		("Errors", len(result.errors)),
		("Expected failures (known defects, not passing)", len(result.expectedFailures)),
		("Unexpected successes", len(result.unexpectedSuccesses)),
		("Skipped", len(result.skipped)),
		("Time", f"{seconds:.1f} s"),
	]
	for label, value in rows:
		add(f"{label:<50} {value}")
	if helpers.STATS:
		add("")
		for key, value in helpers.STATS.items():
			add(f"{key:<50} {value}")
	for title, items in (
		("FAILED", result.failures),
		("ERRORS", result.errors),
		("EXPECTED FAILURES (defects still open)", result.expectedFailures),
	):
		if items:
			add("")
			add(title)
			for test, trace in items:
				add(f"  {short(test)}")
				add(f"      {last_line(trace)}")
	if result.unexpectedSuccesses:
		add("")
		add("UNEXPECTED SUCCESSES (a defect seems fixed: remove its expectedFailure mark)")
		for test in result.unexpectedSuccesses:
			add(f"  {short(test)}")
	if result.skipped:
		add("")
		add("SKIPPED")
		for test, reason in result.skipped:
			add(f"  {short(test)}: {reason}")
	add("")
	return "\n".join(out)


def run(group="fast", stream=None):
	stream = stream or sys.stdout
	suite = load(group)
	start = time.perf_counter()
	runner = unittest.TextTestRunner(stream=stream, verbosity=1, resultclass=CountingResult)
	result = runner.run(suite)
	text = report(group, result, time.perf_counter() - start)
	stream.write(text)
	stream.flush()
	ok = not (result.failures or result.errors or result.unexpectedSuccesses)
	return ok, {
		"total": result.testsRun, "passed": len(result.passed), "failed": len(result.failures),
		"errors": len(result.errors), "expected_failures": len(result.expectedFailures),
		"unexpected_successes": len(result.unexpectedSuccesses), "skipped": len(result.skipped),
	}


def benchmark(stream=None):
	"""Timings and memory on this machine. Nothing is written anywhere."""
	import io
	import random

	import openpyxl

	from .. import extractor as ex
	from ..excel_reader import read_workbook
	from ..matcher import match_material, match_name
	from .generators import order_workbooks, style_cases

	stream = stream or sys.stdout
	lines = ["", "Benchmark (this machine)", "=" * 60]
	add = lines.append
	rng = random.Random(1)
	sizes = ["XS", "S", "M", "L", "XL", "2XL", "3XL", "4XL"]

	def bench_file(n_rows, tables=1):
		"""An order file of n_rows order rows (in `tables` tables one under the other)."""
		wb = openpyxl.Workbook()
		ws = wb.active
		ws.append(["PO#", "BENCH-1"])
		ws.append([])
		per = n_rows // tables
		expected = 0
		for t in range(tables):
			# Each table its own sizes, so each is a table of its own.
			table_sizes = sizes if t % 2 == 0 else ["28", "30", "32", "34", "36", "38", "40", "42"]
			ws.append(["Style", "Team", "Color"] + table_sizes + ["Total", "Price"])
			for i in range(per):
				q = [rng.randint(0, 40) for _ in sizes]
				expected += sum(q)
				ws.append([f"ST{i % 400:04d}", f"TEAM{i % 150}", rng.choice(["Black", "Navy", "Red"])] + q + [sum(q), 9.5])
			ws.append([])
		buf = io.BytesIO()
		wb.save(buf)
		return buf.getvalue(), expected

	def run_file(content):
		t0 = time.perf_counter()
		sheets = read_workbook(content, "bench.xlsx")
		t1 = time.perf_counter()
		items = []
		names = ex.size_names([])
		for sheet in sheets:
			for table in ex.split_tables(sheet, names):
				cols = ex.detect_columns(table, table["header_row"], names)
				items += ex.extract_sheet(table, table["header_row"], cols, {})[0]
		t2 = time.perf_counter()
		ex.split_style_endings(items)
		t3 = time.perf_counter()
		return t1 - t0, t2 - t1, t3 - t2, items

	add("Order files (read = reading the workbook; extract = tables, header, columns and rows; style = style codes)")
	first_items = None
	for label, n_rows, tables in (
		("5,000 rows", 4997, 1), ("6,000 rows", 6000, 1), ("10,000 rows", 10000, 1),
		("10,000 rows in 4 tables", 10000, 4), ("50,000 rows", 50000, 1),
	):
		content, expected = bench_file(n_rows, tables)
		t_read, t_extract, t_style, items = run_file(content)
		first_items = first_items if first_items is not None else items
		read_qty = sum(i["qty"] for i in items)
		tracemalloc.start()
		run_file(content)
		_cur, peak = tracemalloc.get_traced_memory()
		tracemalloc.stop()
		add(
			f"  {label:<24} {len(content) // 1024:>5} KB  read {t_read:5.2f} s | extract {t_extract:5.2f} s | "
			f"style {t_style:5.2f} s | {len(items)} order rows | pieces {read_qty} of {expected} "
			f"{'ok' if read_qty == expected else 'MISMATCH'} | peak memory {peak / 1e6:.0f} MB"
		)

	styles = [f"ST{i:04d}" for i in range(3000)]
	t = time.perf_counter()
	for i in range(2000):
		match_name(f"ST{i % 3000:04d}", styles)
	t_known = (time.perf_counter() - t) / 2000
	t = time.perf_counter()
	for i in range(500):
		match_name(f"NEW{i}", styles)
	t_new = (time.perf_counter() - t) / 500
	add("match_name (the old function, now on the index) for Style/Team/Color/Size names (3,000 records)")
	add(f"  name in the system {t_known * 1000:.3f} ms each | name not in the system {t_new * 1000:.2f} ms each")
	add(f"  5,000-row file, all 4 fields, every name new: about {t_new * len(first_items) * 4:.0f} s")
	items_list = [{"item_code": f"FAB{i}", "item_name": f"Interlock {120 + i % 80} GSM Polyester {i}", "gsm": 120 + i % 80} for i in range(1000)]
	t = time.perf_counter()
	for i in range(20):
		match_material({"material_type": "Fabric", "excel_description": f"Interlock {140 + i} gsm poly"}, items_list)
	add(f"Matching a fabric against 1,000 Items: {(time.perf_counter() - t) / 20 * 1000:.0f} ms each")

	# Phase 4 engine: one index per DocType, then a lookup per distinct text.
	from ..matcher import NameIndex, match_text

	import importlib.util

	fuzzy = "rapidfuzz" if importlib.util.find_spec("rapidfuzz") else "difflib (rapidfuzz is not installed)"
	add(f"Matching engine (likeness by {fuzzy})")
	for n_names in (3000, 10000):
		names_list = [f"ST{i:05d}" for i in range(n_names)]
		t = time.perf_counter()
		ix = NameIndex(names_list)
		t_index = time.perf_counter() - t
		texts = [f"ST{i:05d}" for i in range(0, 5000, 2)] + [f"NEW{i}" for i in range(2500)]
		tracemalloc.start()
		t = time.perf_counter()
		results = [match_text(x, ix) for x in texts]
		t_match = time.perf_counter() - t
		_cur, peak = tracemalloc.get_traced_memory()
		tracemalloc.stop()
		linked = sum(1 for r in results if r["auto"])
		add(f"  5,000 texts (2,500 in the system, 2,500 not) against {n_names:,} records: index {t_index:.2f} s, "
			f"matching {t_match:.2f} s ({t_match / len(texts) * 1000:.2f} ms each), {linked} linked, peak memory {peak / 1e6:.0f} MB")

	from . import controller_harness as ch

	calls = []
	names_by_type = {"Style": [f"ST{i:04d}" for i in range(3000)], "Team": [f"TEAM{i}" for i in range(300)],
		"Color": ["Black", "Navy", "Red"], "Size": sizes}

	def counted_get_all(doctype, *a, **k):
		calls.append(doctype)
		return names_by_type.get(doctype, []) if k.get("pluck") == "name" else []

	rows = []
	for i in range(5000):
		rows.append({"style_code": f"ST{i % 400:04d}" if i % 10 else f"NEWSTYLE{i % 50}", "style": None, "team_text": f"TEAM{i % 150}",
			"team": None, "color_text": rng.choice(["Black", "Navy", "Red"]), "color": None, "size_text": rng.choice(sizes),
			"size": None, "colorway": None, "qty": 5, "sheet": "PO", "row_no": i + 3, "source": "C3"})
	imp = ch.FakeImport(customer="CUST-1", items=rows)
	imp.get_template = lambda: None
	with ch.patched(ch.controller, get_all=counted_get_all, db=ch.make_db(get_value=lambda *a, **k: (calls.append("get_value"), None)[1],
		get_single_value=lambda *a, **k: (calls.append("get_single_value"), None)[1])):
		t = time.perf_counter()
		imp.match_records()
		t_records = time.perf_counter() - t
	add(f"  Match Again on a 5,000-row import (3,000 Styles): {t_records:.2f} s, {len(imp.matches)} lines in Matches, "
		f"{len(calls)} database reads (each list is read once, not once per row)")
	add("")

	t = time.perf_counter()
	total = sum(len(style_cases(seed)) for seed in range(1, 4))
	t_gen = time.perf_counter() - t
	t = time.perf_counter()
	for seed in range(1, 4):
		for _name, case_items, _want, known in style_cases(seed):
			ex.split_style_endings(case_items, known)
	add(f"Style detection: {total} cases in {time.perf_counter() - t - t_gen:.1f} s (3 seeds; making the cases {t_gen:.1f} s)")

	t = time.perf_counter()
	count = 0
	names = ex.size_names([])
	for wb_bytes, _expect, _layout in order_workbooks(1, 100):
		s = read_workbook(wb_bytes, "g.xlsx")[0]
		hrow = ex.find_header_row(s["rows"], names)
		ex.extract_sheet(s, hrow, ex.detect_columns(s, hrow, names), {})
		count += 1
	per = (time.perf_counter() - t) / count
	add(f"Generated files: {per * 1000:.0f} ms each (100 files, making and reading); 10,000 files about {per * 10000 / 60:.0f} min")
	add("")
	stream.write("\n".join(lines) + "\n")
	stream.flush()


def run_on_site():
	"""For bench execute: the fast group with the real Frappe loaded. test_site_matching writes inside a
	transaction that is always rolled back (and fails on any commit), so nothing is kept."""
	ok, summary = run("fast")
	summary["ok"] = ok
	return summary


def main(argv):
	group = argv[1] if len(argv) > 1 else "fast"
	if group == "benchmark":
		benchmark()
		return 0
	if group not in ("fast", "extended", "regressions"):
		print(__doc__)
		return 2
	ok, _summary = run(group)
	return 0 if ok else 1


if __name__ == "__main__":
	sys.exit(main(sys.argv))
