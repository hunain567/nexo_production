"""Generated test cases for the Customer Order Import tests.

style_cases(seed): style codes with the team or color written into them in every way seen or imagined
(start or end, with or without a separator, 2-4 letters, initials, consonants, whole names, numbers),
and codes that look alike but are different styles (sizes, sleeves, versions, number series). Each case
is (name, items, expected {code: style}, styles already in the system).

order_workbook(seed, index): a purchase-order workbook in a random layout, with the answer it must give.
"""

import datetime
import io
import itertools
import random

import openpyxl

from .. import extractor as ex



def style_cases(seed=7):
	R = random.Random(seed)
	cases = []
	KNOWN = {}

	def check(name, items, want):
		cases.append((name, items, want, dict(KNOWN)))

	NFL = ["LIONS", "PACKERS", "TEXANS", "CHIEFS", "RAIDERS", "VIKINGS", "EAGLES", "STEELERS", "49ERS", "SEAHAWKS",
		   "BUCCANEERS", "COMMANDERS", "COWBOYS", "BEARS", "BILLS", "BROWNS", "COLTS", "DOLPHINS", "FALCONS", "GIANTS",
		   "JAGUARS", "JETS", "PATRIOTS", "RAMS", "RAVENS", "SAINTS", "TITANS", "BRONCOS", "CHARGERS", "BENGALS", "CARDINALS", "PANTHERS"]
	NCAA = ["GEORGIA", "KENTUCKY", "NOTRE DAME", "OHIO ST", "OKLAHOMA", "TENNESSEE", "TEXAS", "UNC", "WISCONSIN",
			"ALABAMA", "AUBURN", "CLEMSON", "FLORIDA ST", "LSU", "MICHIGAN", "PENN ST", "USC", "OREGON", "IOWA", "PURDUE"]
	COLORS = ["Black", "Navy", "Royal Blue", "Kelly Green", "Athletic Red", "Maroon", "White", "Heather Grey", "Orange",
			  "Purple", "Gold", "Charcoal", "Forest Green", "Sky Blue", "Cardinal Red"]
	BASES = ["HNFLYGCSS", "NCAAP2193", "DCYGCSS", "POLO", "TEE100", "HN 100", "JRSY-24", "SUB50284", "341863W", "PL2596", "KX9", "AB12CD"]
	SEPS = ["", "-", "_", " ", "/", "."]

	def abbr(name, kind):
		letters = [c for c in name.upper() if c.isalnum()]
		words = [w for w in name.upper().replace("(", " ").split() if w]
		if kind == "full": return name.upper().replace(" ", "")
		if kind == "first2": return "".join(letters[:2])
		if kind == "first3": return "".join(letters[:3])
		if kind == "first4": return "".join(letters[:4])
		if kind == "initials": return "".join(w[0] for w in words) if len(words) > 1 else "".join(letters[:2])
		if kind == "consonants":
			cons = [letters[0]] + [c for c in letters[1:] if c not in "AEIOU"]
			return "".join(cons[:3])
		if kind == "digits": return "".join(c for c in letters if c.isdigit()) or "".join(letters[:2])

	def rows(codes, values, field="team_text"):
		return [{"style_code": c, field: v} for c, v in zip(codes, values)]

	results = {"pass": 0, "fail": 0}
	fails = []

	# ---- A. one style, team or color written into every code
	for base, sep, kind, side, pool, field in itertools.product(
			BASES, SEPS, ["full", "first2", "first3", "first4", "initials", "consonants"], ["end", "start"],
			["nfl", "ncaa", "color"], ["team_text", "color_text"]):
		if (pool == "color") != (field == "color_text"):
			continue
		names = R.sample({"nfl": NFL, "ncaa": NCAA, "color": COLORS}[pool], R.choice([2, 3, 5, 9]))
		parts = [abbr(n, kind) for n in names]
		if len(set(parts)) < len(parts):
			continue  # two teams with the same short form: no file would do that
		codes = [(base + sep + p) if side == "end" else (p + sep + base) for p in parts]
		if len(set(codes)) < len(codes):
			continue
		if sep == "" and any((side == "end" and base[-1].isdigit() and p[0].isdigit()) or (side == "start" and p[-1].isdigit() and base[0].isdigit()) for p in parts):
			continue  # digits glued to digits cannot be told apart by anyone
		check(f"A one-style {base!r} sep={sep!r} {kind} {side} {pool}", rows(codes, names, field), {c: base for c in codes})

	# ---- B. a style already in the file + one or two odd rows carrying the team
	for base, sep, kind in itertools.product(BASES, ["", "-", " ", "_"], ["full", "first2", "first3", "digits"]):
		plain_teams = R.sample(NFL, 6)
		odd = R.sample([t for t in NFL if t not in plain_teams], 2)
		items = [{"style_code": base, "team_text": t} for t in plain_teams]
		want = {}
		for t in odd:
			p = abbr(t, kind)
			if sep == "" and base[-1].isdigit() and p[0].isdigit():
				continue
			code = base + sep + p
			items.append({"style_code": code, "team_text": t}); want[code] = base
		check(f"B on-existing {base!r} sep={sep!r} {kind}", items, want)

	# ---- C. different styles that must stay apart
	NEG = []
	for base in BASES:
		for sep in ["-", "", " "]:
			# size, sleeve, gender, version or numeric endings, with teams unrelated
			for ends in (["S", "M", "L", "XL"], ["XL", "2XL", "3XL"], ["SS", "LS"], ["M", "W", "Y"], ["V1", "V2", "V3"],
						 ["01", "02", "03"], ["A", "B", "C"], ["HOME", "AWAY"], ["YTH", "ADT"], ["2", "3", "4"]):
				teams = R.sample(NFL, len(ends))
				codes = [base + sep + e for e in ends]
				# every code is ordered by many teams: a variant, not the team
				items = []
				for c in codes:
					for t in R.sample(NFL, 3):
						items.append({"style_code": c, "team_text": t})
				NEG.append((f"C many-teams {base!r}{sep!r}{ends}", items))
				# each code one team, but the ending is not that team's short form
				ok_teams = [t for t in NFL if not any(ex.is_abbreviation(e, t) for e in ends)]
				if len(ok_teams) >= len(ends):
					NEG.append((f"C unrelated {base!r}{sep!r}{ends}", rows(codes, R.sample(ok_teams, len(ends)))))
	# numeric style series and unrelated codes
	NEG.append(("C numeric series", rows(["SUB50284", "SUB50285", "SUB50286", "SUB50287"], NFL[:4])))
	NEG.append(("C dash numbers", rows(["TRK-100", "TRK-200", "TRK-300"], NFL[:3])))
	NEG.append(("C different bases", rows(["POLO-LI", "TEE-CF", "HOOD-EA"], ["LIONS", "CHIEFS", "EAGLES"])))
	NEG.append(("C unrelated words", rows(["HOODIE", "JACKET", "SHORTS"], ["HAWKS", "JETS", "SAINTS"])))
	NEG.append(("C one code only", rows(["POLO-LI"], ["LIONS"])))
	NEG.append(("C styles share prefix only", rows(["NCAAP2193", "NCAAP2194", "NCAAP2195"], ["GEORGIA", "TEXAS", "IOWA"])))
	NEG.append(("C letter-suffix real styles", rows(["341863W", "341863B", "341863N"], ["WOLVES", "BEARS", "NETS"])))
	for name, items in NEG:
		check(name, items, {})

	# ---- D. two base styles in one file, same teams on both
	for b1, b2 in [("POLO", "TEE"), ("HNFLYGCSS", "DCYGCSS"), ("NCAAP2193", "NCAAP2194"), ("JRSY-24", "SHRT-24")]:
		teams = R.sample(NFL, 4)
		codes1 = [f"{b1}-{abbr(t, 'first3')}" for t in teams]
		codes2 = [f"{b2}-{abbr(t, 'first3')}" for t in teams]
		want = {**{c: b1 for c in codes1}, **{c: b2 for c in codes2}}
		check(f"D two styles {b1}/{b2}", rows(codes1, teams) + rows(codes2, teams), want)

	# ---- E. mixed: most codes abbreviated, one not a short form (UKY for KENTUCKY)
	check("E odd one out", rows(["NCAAP2193GEO", "NCAAP2193UKY", "NCAAP2193TEX", "NCAAP2193OHI"], ["GEORGIA", "KENTUCKY", "TEXAS", "OHIO ST"]),
		  {c: "NCAAP2193" for c in ["NCAAP2193GEO", "NCAAP2193UKY", "NCAAP2193TEX", "NCAAP2193OHI"]})

	# ---- F. lower / mixed case
	check("F lower case", rows(["polo-li", "polo-cf"], ["Lions", "Chiefs"]), {"polo-li": "polo", "polo-cf": "polo"})
	check("F mixed case", rows(["Polo-Lio", "Polo-Chi"], ["LIONS", "CHIEFS"]), {"Polo-Lio": "Polo", "Polo-Chi": "Polo"})

	# ---- G. with the style already in the system: the glued cases have one answer
	for base, kind, pool in itertools.product(BASES, ["first2", "first3", "first4", "consonants", "full"], ["nfl", "ncaa", "color"]):
		names = R.sample({"nfl": NFL, "ncaa": NCAA, "color": COLORS}[pool], 3)
		parts = [abbr(n, kind) for n in names]
		if len(set(parts)) < 3 or any(p[-1].isdigit() and base[0].isdigit() for p in parts):
			continue
		codes = [p + base for p in parts]
		field = "color_text" if pool == "color" else "team_text"
		KNOWN = {ex.normalize(base): base}
		check(f"G in-system glued-start {base!r} {kind} {pool}", rows(codes, names, field), {c: base for c in codes})
		# a single code is enough when its style is in the system
		check(f"G in-system single {base!r} {kind} {pool}", rows([base + "-" + parts[0]], names[:1], field), {base + "-" + parts[0]: base})
		# a code that is itself a style in the system is kept
		KNOWN = {ex.normalize(base): base, ex.normalize(codes[0]): codes[0]}
		want = {c: base for c in codes[1:]}
		check(f"G code itself in system {base!r} {kind} {pool}", rows(codes, names, field), want)
	KNOWN = {}

	return cases


def order_workbooks(seed=1, count=100):
	"""Yields (xlsx bytes, expected answer, layout notes) for count random purchase-order layouts."""
	R = random.Random(seed)

	SIZE_SETS = [
		["S", "M", "L", "XL", "2XL"], ["XS", "S", "M", "L", "XL", "XXL", "3XL"], ["YS", "YM", "YL", "YXL"],
		["2X", "3X", "4X", "5X", "2XT", "3XT", "4XT"], ["28", "30", "32", "34", "36", "38"], ["S/M", "L/XL", "2XL/3XL"],
		["SMALL", "MEDIUM", "LARGE", "X LARGE"], ["6", "8", "10", "12", "14"], ["AS", "AM", "AL", "AXL"], ["1X", "2X", "3X", "4X"],
		["XS", "S", "M", "L"], ["LT", "XLT", "2XLT", "3XLT"],
	]
	STYLE_HEAD = ["Style", "Style #", "Style No.", "STYLE NO", "Article", "Model", "Item Code", "Style Code", "Design No"]
	COLOR_HEAD = ["Color", "Colour", "Shade", "Body Color", "COLOR NAME", "Garment Colour"]
	TEAM_HEAD = ["Team", "Club", "Team Name", "TEAM", "School"]
	DESC_HEAD = ["Description", "Product", "Item Description", "Style Description"]
	TOTAL_HEAD = ["Total", "TOTAL", "Total Qty", "TTL", "Qty", "Total Pcs", "Pcs"]
	PO_LABEL = ["PO#", "P.O. No:", "PO Number", "Purchase Order", "PO NO.", "Order Ref", "Customer PO", "P.O #", "Order No"]
	DATE_LABEL = ["Date", "Order Date", "PO Date", "Dated", "DATE:"]
	SHIP_LABEL = ["Ship Date", "Delivery", "Delivery Date", "Ex-Factory", "ETD", "In DC", "X-Fty"]
	CUST_LABEL = ["Customer", "Buyer", "Client", "Sold To", "Customer Name", "Account"]
	EXTRA_HEAD = [("Price", "num"), ("Unit Price", "num"), ("Amount", "num"), ("Notes", "text"), ("Label", "text"), ("UPC", "code"), ("ST#", "code"), ("Remarks", "text")]
	TEAMS = ["LIONS", "BEARS", "EAGLES", "HAWKS", "TIGERS", "WOLVES", "SHARKS", "PANTHERS", "FALCONS", "RAMS"]
	COLORS = ["Black", "Navy", "Royal", "Red", "White", "Grey Heather", "Kelly Green", "Maroon"]
	CUSTOMERS = ["ACME SPORTS LLC", "Casual Male++", "KAPPA AUSTRALIA", "Zeta Retail", "Falcon FC"]

	def fmt_date(d):
		return R.choice([d, d.strftime("%d-%b-%Y"), d.strftime("%m/%d/%Y"), d.strftime("%d.%m.%Y"), d.strftime("%B %d, %Y")])

	def make_case(i):
		wb = openpyxl.Workbook(); ws = wb.active; ws.title = R.choice(["Order", "PO", "Sheet1", "work order", "Breakdown"])
		expect = {}
		r = 1
		if R.random() < 0.8:
			ws.cell(r, 1, R.choice(["PURCHASE ORDER", "WORK ORDER", "ACME APPAREL MFG", "Production Order"])); r += 1
		if R.random() < 0.5:
			ws.cell(r, 1, "Plot 12, Industrial Area, Sialkot"); r += 1
		r += R.choice([0, 1])
		po = R.choice(["PO", "", "CM", "AE"]) + str(R.randint(10000, 9999999)) + R.choice(["", "-A", "/1"])
		order_date = datetime.date(2026, R.randint(1, 12), R.randint(1, 28))
		ship = order_date + datetime.timedelta(days=R.randint(30, 120))
		cust = R.choice(CUSTOMERS)
		# document fields: label with value right (1-3 cells) or below, or PO inside a cell
		fields = [("po", po), ("date", order_date), ("ship", ship), ("cust", cust)]
		R.shuffle(fields)
		col = 1
		layout = R.choice(["rows", "pairs", "below"])
		for key, value in fields:
			if R.random() < 0.1:
				continue  # field missing in this file
			label = {"po": PO_LABEL, "date": DATE_LABEL, "ship": SHIP_LABEL, "cust": CUST_LABEL}[key]
			lab = R.choice(label)
			v = fmt_date(value) if key in ("date", "ship") else value
			if key == "po" and R.random() < 0.15:
				ws.cell(1, 14, f"{R.choice(['CM', 'ACME', ''])} PO# {po}".strip())  # PO written inside a title cell
			elif layout == "rows":
				ws.cell(r, 1, lab); ws.cell(r, 1 + R.choice([1, 2, 3]), v); r += 1
			elif layout == "pairs":
				ws.cell(r, col, lab); ws.cell(r, col + 1, v); col += 3
				if col > 9: col = 1; r += 1
			else:
				ws.cell(r, col, lab); ws.cell(r + 1, col, v); col += 2
			expect[key] = value
		r += 2 if layout == "below" else 1
		r += R.choice([0, 1, 2])

		sizes = R.choice(SIZE_SETS)
		numeric_sizes = all(s.isdigit() for s in sizes)
		style_head, color_head = R.choice(STYLE_HEAD), R.choice(COLOR_HEAD)
		has_team = R.random() < 0.6
		has_desc = R.random() < 0.4
		has_total = R.random() < 0.7
		extras = R.sample(EXTRA_HEAD, R.choice([0, 1, 2]))
		left = [("style", style_head), ("color", color_head)] + ([("team", R.choice(TEAM_HEAD))] if has_team else []) + ([("desc", R.choice(DESC_HEAD))] if has_desc else [])
		R.shuffle(left)
		before = [e for e in extras if R.random() < 0.5]
		after = [e for e in extras if e not in before]
		header = [h for _k, h in left] + [h for h, _t in before] + [int(s) if numeric_sizes and R.random() < 0.5 else s for s in sizes]
		if has_total:
			header.append(R.choice(TOTAL_HEAD))
		header += [h for h, _t in after]
		header_row = r
		for c, h in enumerate(header, 1):
			ws.cell(r, c, h)
		r += 1
		total = 0
		n_styles = R.choice([1, 2, 3])
		styles = [f"{R.choice(['HN', 'TRK', 'PL', 'SUB', 'JX'])}{R.randint(100, 99999)}" for _ in range(n_styles)]
		carry = R.random() < 0.3
		blank_between = R.random() < 0.3
		grand_row = R.random() < 0.6
		for s_i, style in enumerate(styles):
			for k in range(R.choice([1, 2, 3, 4])):
				row = {}
				row["style"] = style if (k == 0 or not carry) else None
				row["color"] = R.choice(COLORS)
				row["team"] = R.choice(TEAMS)
				row["desc"] = "Sublimated jersey, crew neck, 100% polyester 140 GSM"
				qtys = [R.choice([0, None, R.randint(1, 60), R.randint(1, 60), R.randint(1, 60)]) for _ in sizes]
				if not any(qtys):
					qtys[0] = 5
				row_total = sum(q or 0 for q in qtys)
				total += row_total
				values = [row[k2] for k2, _h in left]
				for _h, t in before:
					values.append({"num": round(R.uniform(2, 20), 2), "text": R.choice(["rush", "ok", None]), "code": f"PL{R.randint(10**9, 10**10)}"}[t])
				values += qtys
				if has_total:
					values.append(row_total)
				for _h, t in after:
					values.append({"num": round(R.uniform(2, 20), 2), "text": R.choice(["rush", "ok", None]), "code": f"PL{R.randint(10**9, 10**10)}"}[t])
				for c, v in enumerate(values, 1):
					ws.cell(r, c, v)
				r += 1
			if blank_between:
				r += 1
		if grand_row:
			r += R.choice([0, 1])
			ws.cell(r, 1, R.choice(["TOTAL", "Grand Total", "Total"]))
			if has_total:
				ws.cell(r, len(left) + len(before) + len(sizes) + 1, total)
			r += 1
		if R.random() < 0.5:
			r += 1; ws.cell(r, 1, "Packing: one team / color / size per carton"); ws.cell(r + 1, 1, "Hangtag: YES")
		buf = io.BytesIO(); wb.save(buf)
		expect.update({"header_row": header_row - 1, "qty": total, "styles": n_styles})
		meta = dict(sizes=sizes, has_total=has_total, extras=[h for h, _ in extras], layout=layout, carry=carry, left=[h for _k, h in left])
		return buf.getvalue(), expect, meta

	for i in range(count):
		yield make_case(i)
