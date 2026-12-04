"""Generated purchase orders in many layouts: title and address rows, labels with values beside or
below, PO written inside a cell, many date formats, 12 kinds of size runs, TOTAL/TTL/Pcs columns,
total rows, empty rows, Price/Notes/UPC columns and styles written only on a group's first row."""

import datetime
import unittest

from dateutil import parser

from .generators import order_workbooks
from . import helpers as h

# Extended (COI_FULL_TESTS=1): 25 seeds x 400 = 10,000 files, as in the original suite. Fast: 3 x 200 = 600.
SEEDS, COUNT = (range(1, 26), 400) if h.FULL else (range(1, 4), 200)


def same_date(got, want):
	if got is None:
		return False
	if isinstance(got, (datetime.date, datetime.datetime)):
		return (got.date() if isinstance(got, datetime.datetime) else got) == want
	for dayfirst in (False, True):
		try:
			if parser.parse(str(got), dayfirst=dayfirst).date() == want:
				return True
		except (ValueError, OverflowError):
			pass
	return False


class TestGeneratedFiles(unittest.TestCase):
	def test_layouts(self):
		problems = []
		for seed in SEEDS:
			for index, (content, expect, layout) in enumerate(order_workbooks(seed, COUNT)):
				where = f"seed {seed} file {index} {layout}"
				result = h.read_sheet(h.read_bytes(content)[0])
				if result["header"] != expect["header_row"]:
					problems.append((where, "header", result["header"], expect["header_row"]))
					continue
				fields = result["fields"]
				checks = [
					("qty", h.total_qty(result["items"]), expect["qty"]),
					("styles", len({i["style_code"] for i in result["items"]}), expect["styles"]),
				]
				if "po" in expect:
					checks.append(("po", str(fields.get("customer_po_number")), str(expect["po"])))
				if "cust" in expect:
					checks.append(("customer", fields.get("customer"), expect["cust"]))
				for name, got, want in checks:
					if got != want:
						problems.append((where, name, got, want))
				for key, field in (("date", "order_date"), ("ship", "ship_date")):
					if key in expect and not same_date(fields.get(field), expect[key]):
						problems.append((where, field, fields.get(field), expect[key]))
				if h.has_total_warning(result["warnings"]):
					problems.append((where, "false total warning", result["warnings"][:1], ""))
				if h.must_fix(result["warnings"]):
					# A clean order file must never be stopped (Phase 3 checks: tables, merges, formulas, sizes).
					problems.append((where, "false must fix", h.must_fix(result["warnings"])[:1], ""))
		h.STATS["generated files"] = len(SEEDS) * COUNT
		h.STATS["generated files with problems"] = len({p[0] for p in problems})
		self.assertEqual(problems[:10], [], f"{len(problems)} problems")


if __name__ == "__main__":
	unittest.main()
