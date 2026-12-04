"""Style codes that carry the team or color (NCAAP2193GEO, HNFLOXSST-LI, LI-HNFLOX, HNFLYGCSS-49)."""

import unittest

from .. import extractor as ex
from . import helpers as h
from .generators import style_cases

# Extended (COI_FULL_TESTS=1): seeds 1-20, about 79,000 cases, as in the original suite. Fast: seeds 1-3.
SEEDS = range(1, 21) if h.FULL else range(1, 4)


def rows(codes, teams, field="team_text"):
	return [{"style_code": c, field: t} for c, t in zip(codes, teams)]


class TestStyleCodesByHand(unittest.TestCase):
	"""The codes users tried and the ones found while testing."""

	def check(self, items, want, known=None):
		self.assertEqual(ex.split_style_endings(items, known), want)

	def test_team_at_end_without_separator(self):
		codes = ["NCAAP2193GEO", "NCAAP2193UKY", "NCAAP2193TEX"]
		self.check(rows(codes, ["GEORGIA", "KENTUCKY", "TEXAS"]), {c: "NCAAP2193" for c in codes})

	def test_team_after_dash(self):
		codes = ["HNFLOXSST-LI", "HNFLOXSST-CF", "HNFLOXSST-EA"]
		self.check(rows(codes, ["LIONS", "CHIEFS", "EAGLES (RETRO)"]), {c: "HNFLOXSST" for c in codes})

	def test_team_at_start(self):
		codes = ["LI-HNFLOX", "CF-HNFLOX", "EA-HNFLOX"]
		self.check(rows(codes, ["LIONS", "CHIEFS", "EAGLES"]), {c: "HNFLOX" for c in codes})

	def test_number_team_on_style_in_file(self):
		items = rows(["HNFLYGCSS"] * 3, ["LIONS", "PACKERS", "TEXANS"]) + rows(["HNFLYGCSS-49"], ["49ERS"])
		self.check(items, {"HNFLYGCSS-49": "HNFLYGCSS"})

	def test_whole_team_name_before_style(self):
		self.check(rows(["LIONS JERSEY", "CHIEFS JERSEY"], ["LIONS", "CHIEFS"]), {"LIONS JERSEY": "JERSEY", "CHIEFS JERSEY": "JERSEY"})

	def test_different_styles_stay(self):
		for codes in (["SUB50284", "SUB50285", "SUB50286"], ["TRK-100", "TRK-200", "TRK-300"], ["POLO-LI", "TEE-CF", "HOOD-EA"]):
			self.check(rows(codes, ["LIONS", "CHIEFS", "EAGLES"]), {})

	def test_sizes_are_not_teams(self):
		codes = ["AB12CDS", "AB12CDM", "AB12CDL", "AB12CDXL"]
		self.check(rows(codes, ["COMMANDERS", "CHARGERS", "CARDINALS", "COWBOYS"]), {})

	def test_code_that_is_a_style_in_the_system_is_kept(self):
		known = {"ncaap2193": "NCAAP2193", "ncaap2193geo": "NCAAP2193GEO"}
		items = rows(["NCAAP2193GEO", "NCAAP2193TEX"], ["GEORGIA", "TEXAS"])
		self.check(items, {"NCAAP2193TEX": "NCAAP2193"}, known)


class TestStyleCodesGenerated(unittest.TestCase):
	"""Thousands of generated codes. Two styles must never be joined by mistake. The only misses allowed are
	codes with the team glued to the start and no separator, whose style is not in the system: those can be
	read two ways (ORANCAAP2193: ORA + NCAAP2193 or OR + ANCAAP2193)."""

	def test_generated(self):
		total, wrong_joins, misses = 0, [], []
		for seed in SEEDS:
			for name, items, want, known in style_cases(seed):
				total += 1
				got = ex.split_style_endings(items, known)
				if got == want:
					continue
				if not want or set(got) - set(want):
					wrong_joins.append((seed, name, got, want))
				else:
					misses.append((seed, name, got, want))
		h.STATS["style cases"] = total
		h.STATS["style cases missed (glued at start, ambiguous)"] = len(misses)
		self.assertEqual(wrong_joins, [], "different styles were joined")
		unexplained = [m for m in misses if not ("sep=''" in m[1] and " start " in m[1])]
		self.assertEqual(unexplained, [], "misses other than glued-at-start codes")
		self.assertLess(len(misses) / total, 0.002, f"{len(misses)} of {total} missed")


if __name__ == "__main__":
	unittest.main()
