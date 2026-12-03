"""Find the order table in each worksheet, suggest what each column holds and extract the order rows.

Kept free of Frappe so it can be tested on its own. The caller passes the size names of the Size master
and any column mapping saved for the customer.
"""

import datetime
import re

from .excel_reader import cell_ref, column_letter

try:
	from rapidfuzz import fuzz

	def similarity(a, b):
		return fuzz.ratio(a, b)

except ImportError:  # pragma: no cover
	from difflib import SequenceMatcher

	def similarity(a, b):
		return SequenceMatcher(None, a, b).ratio() * 100


# Column targets. "size_qty" is a column whose header is a size and whose cells are quantities.
COLUMN_TARGETS = {
	"style_code": ("Style", ["style", "style no", "style number", "style code", "style ref", "style #", "article", "article no", "art no", "model", "model no", "design no", "design", "ref no", "item no", "item code"]),
	"product_description": ("Product Description", ["description", "product", "product description", "item description", "product name", "garment", "garment type", "style name", "style description", "item name"]),
	"colorway": ("Colorway", ["colorway", "colourway", "color way", "colour way", "combo", "color combo"]),
	"team": ("Team", ["team", "team name", "club", "club name", "school"]),
	"color": ("Color", ["color", "colour", "garment color", "garment colour", "body color", "body colour", "shade", "color name", "colour name"]),
	"size": ("Size", ["size", "sizes", "size name"]),
	"qty": ("Qty", ["qty", "quantity", "pcs", "pieces", "order qty", "order quantity", "total qty", "total quantity", "total pcs", "units"]),
	"fabric": ("Fabric", ["fabric", "fabric type", "body fabric", "main fabric", "fabric name", "fabric quality", "material", "quality", "fabric description"]),
	"gsm": ("Fabric GSM", ["gsm", "fabric gsm", "weight", "fabric weight", "g m2", "gram"]),
	"width": ("Fabric Width", ["width", "fabric width", "cuttable width", "cut width"]),
	"composition": ("Fabric Composition", ["composition", "fabric composition", "content", "fabric content", "fibre", "fiber"]),
	"consumption": ("Fabric Consumption", ["consumption", "fabric consumption", "cons", "avg", "average", "fabric avg", "fabric average"]),
	"accessory": ("Accessory", ["accessory", "accessories", "trim", "trims", "trims accessories"]),
	"accessory_consumption": ("Accessory Consumption", ["accessory consumption", "accessory qty", "qty per piece", "qty per pc", "per piece", "cons per pc", "consumption per piece"]),
	"uom": ("UOM", ["uom", "unit", "unit of measure"]),
	"size_qty": ("Size Qty", []),
	"ignore": ("Ignore", []),
}

# Values written once for the whole order, found as "label: value" pairs above the table.
DOCUMENT_FIELDS = {
	"customer": ["customer", "customer name", "buyer", "buyer name", "client", "client name", "bill to", "sold to", "account"],
	"customer_po_number": ["po", "po no", "p o", "p o no", "p o number", "p o #", "po #", "po number", "po #", "purchase order", "purchase order no", "purchase order number", "customer po", "order no", "order number", "work order no", "work order number", "wo no", "wo number", "order ref", "order reference", "order #", "po ref", "ref", "ref no", "reference", "reference no", "buyer po", "contract no", "contract number"],
	"order_date": ["order date", "po date", "date of order", "wo date", "date", "dated"],
	"ship_date": ["ship date", "shipment date", "delivery date", "delivery", "ex factory", "ex factory date", "etd", "x fty", "x fty date", "in dc", "cancel date"],
}

# Style and fabric written once above the table, applied to every row of that sheet.
SHEET_FIELDS = {
	"garment_style": ["garment style", "style", "style no", "style number", "style code", "article", "article no", "model"],
	"product_description": ["description", "product", "product description", "style description", "garment", "garment type", "item description"],
	"fabric": ["fabric", "fabric type", "body fabric", "main fabric", "main body fabric", "fabric quality", "quality", "fabrication"],
	"gsm": ["gsm", "fabric gsm", "weight", "fabric weight"],
	"width": ["width", "fabric width", "cuttable width"],
	"composition": ["composition", "fabric composition", "content", "fabric content"],
	"colorway": ["colorway", "colourway", "color way"],
}

# How far to the right of a label its value may sit.
LABEL_SCAN_CELLS = 8

DEFAULT_SIZES = [
	"xxs", "xs", "s", "m", "l", "xl", "xxl", "xxxl", "2xl", "3xl", "4xl", "5xl", "6xl",
	"ys", "ym", "yl", "yxl", "yxs", "small", "medium", "large", "x large", "xx large",
	"xs s", "s m", "m l", "l xl", "xl xxl", "xl 2xl", "2xl 3xl", "xxl xxxl",
	"2y", "4y", "6y", "8y", "10y", "12y", "14y", "16y", "2t", "3t", "4t", "5t", "6t",
	"as", "am", "al", "axl", "axs",
	# Big and tall: 2X = 2XL, 2XT / 2XLT = 2XL tall.
	"1x", "2x", "3x", "4x", "5x", "6x", "7x", "lt", "xlt", "1xt", "2xt", "3xt", "4xt", "5xt", "6xt", "2xlt", "3xlt", "4xlt", "5xlt",
	"7xl", "8xl", "ms", "mm", "ml", "mxl", "ws", "wm", "wl", "wxl",
]

# Second header line under the sizes: only the ordered quantity is read, never shipped or balance.
ORDER_QTY_WORDS = {"po qty", "qty", "order qty", "ordered", "po", "quantity", "pcs"}
NOT_ORDER_WORDS = {"shipped", "ship qty", "shipped qty", "delivered", "dispatched", "balance", "bal", "short", "excess", "received"}

# Rows whose first text is one of these are totals, not order rows.
TOTAL_WORDS = ("total", "grand total", "sub total", "subtotal", "ttl", "g total", "gtotal")

# Columns carried down from the row above when left blank on a row that has quantities.
CARRY_DOWN = ("style_code", "product_description", "colorway", "team", "color", "fabric", "gsm", "width", "composition")

HEADER_SCAN_ROWS = 40


def normalize(text):
	"""Lower case, '#' kept as a word, every other sign removed, spaces collapsed."""
	if text is None:
		return ""
	text = str(text).lower().replace("#", " # ")
	text = re.sub(r"[^a-z0-9#]+", " ", text)
	return re.sub(r"\s+", " ", text).strip()


def guess_target(header, size_names):
	"""Best target for a column header and how sure we are (0-100)."""
	key = normalize(header)
	if not key:
		return None, 0
	if key in size_names:
		return "size_qty", 100
	if MONEY_WORDS & set(key.split()):
		# Price, rate, amount: money, never part of the order quantities.
		return "ignore", 95

	best, score = None, 0
	for target, (_label, synonyms) in COLUMN_TARGETS.items():
		for syn in synonyms:
			if key == syn:
				return target, 100
			if re.search(r"\b" + re.escape(syn) + r"\b", key) and len(syn) >= 3:
				points = 70 + int(20 * len(syn) / max(len(key), 1))
			elif len(key) >= 4:
				points = similarity(key, syn) * 0.9
			else:
				continue
			if points > score:
				best, score = target, points
	return (best, int(score)) if score >= 75 else (None, int(score))


def size_names(master_sizes):
	return {normalize(s) for s in list(master_sizes or []) + DEFAULT_SIZES if normalize(s)}


MONEY_WORDS = {"price", "rate", "amount", "cost", "fob", "value", "usd", "pkr", "eur", "gbp"}

# Short headers that sit over numbers but are never sizes.
NOT_SIZE_WORDS = {
	"total", "qty", "quantity", "pcs", "pc", "price", "rate", "amount", "value", "cost", "fob", "usd", "pkr", "eur",
	"ctn", "ctns", "carton", "cartons", "box", "kg", "kgs", "wt", "weight", "no", "sr", "s no", "sr no", "#", "sl",
	"moq", "gsm", "dzn", "doz", "pack", "ratio", "min", "max", "bal", "page", "year",
}
SIZE_TOKEN = re.compile(r"^[a-z0-9]{1,4}( [a-z0-9]{1,4})?$")
BLOCK_SCAN_ROWS = 30


def whole_number(value):
	"""The value as a whole number >= 0, else None."""
	if isinstance(value, bool):
		return None
	number = to_number(value)
	if number is None or number < 0 or abs(number - round(number)) > 1e-9:
		return None
	return int(round(number))


def size_like_header(value, sizes):
	"""Could this header be a size? Known sizes, and short unknown ones like '2XT', '32W', '7/8' or '28'."""
	if value is None:
		return False
	number = whole_number(value) if not isinstance(value, str) else None
	if number is not None:
		return 0 < number <= 60
	key = normalize(value)
	if not key:
		return False
	if key in sizes:
		return True
	if key in NOT_SIZE_WORDS or key in TOTAL_WORDS or not SIZE_TOKEN.match(key):
		return False
	target, confidence = guess_target(value, sizes)
	return not target or confidence < 90


def size_block(rows, r, sizes):
	"""Size columns of a header row found from the table itself, not from a list of size names:
	short headers over columns that hold only whole numbers, side by side. The block is 'proven' when
	another column holds each row's sum of these columns (the TOTAL column).
	Returns (columns, total column or None, proven)."""
	header = rows[r]
	start = r + 1 + (1 if sub_header(rows, r) else 0)
	data = []
	for row in rows[start : start + BLOCK_SCAN_ROWS]:
		if is_total_row(row):
			break  # notes under the total row are not part of the table
		data.append(row)
	numeric, filled = {}, set()
	for c, value in enumerate(header):
		nums = texts = 0
		for row in data:
			v = row[c] if c < len(row) else None
			if v is None or (isinstance(v, str) and not v.strip()):
				continue
			if whole_number(v) is None:
				texts += 1
			else:
				nums += 1
		if not texts:
			# Only numbers, or nothing at all (a size nobody ordered).
			numeric[c] = value
			if nums:
				filled.add(c)

	candidates = [c for c, value in numeric.items() if size_like_header(value, sizes)]
	# The longest run of neighbouring columns (a merged size over 'PO Qty | Shipped' leaves a gap of one).
	runs, run = [], []
	for c in candidates:
		if run and c - run[-1] > 2:
			runs.append(run)
			run = []
		run.append(c)
	if run:
		runs.append(run)
	# Empty columns at the ends of a run add nothing; the run needs two columns with numbers.
	runs = [run for run in runs if len([c for c in run if c in filled]) >= 2]
	block = max(runs, key=lambda run: len([c for c in run if c in filled]), default=[])
	# A column in the block that holds the sum of the others is their total, whatever its header
	# says ('TTL', 'Pcs'...): it is not a size.
	inner_total = None
	for t in (block[-1:] + block[:1]) if len(block) >= 3 else []:
		others = [c for c in block if c != t]
		checked = equal = 0
		for row in data:
			parts = [whole_number(row[c]) for c in others if c < len(row) and row[c] is not None]
			parts = [p for p in parts if p is not None]
			if not parts or t >= len(row) or whole_number(row[t]) is None:
				continue
			checked += 1
			equal += whole_number(row[t]) == sum(parts)
		# One row can add up by chance (29 = 6 + 15 + 8): a header that is a size name or a size number
		# needs two rows to prove it; one row is enough for a header like 'TTL'.
		is_number = not isinstance(header[t], str) or normalize(header[t]).isdigit()
		enough = checked >= 2 or (not is_number and normalize(header[t]) not in sizes)
		if enough and checked and equal == checked and any(len([c for c in others if c < len(row) and whole_number(row[c])]) >= 2 for row in data):
			inner_total = t
			block = others
			break
	if len(block) < 2:
		return [], None, False
	if all(not isinstance(header[c], str) for c in block):
		# Number headers (28 30 32) must rise, or a row of quantities would look like a header.
		values = [whole_number(header[c]) for c in block]
		if None in values or any(b <= a for a, b in zip(values, values[1:])):
			return [], None, False

	total, proven = None, False
	if inner_total is not None:
		return block, inner_total, True
	for t in numeric:
		if t in block or t not in filled:
			continue
		checked = equal = 0
		for row in data:
			parts = [whole_number(row[c]) for c in block if c < len(row) and row[c] is not None]
			parts = [p for p in parts if p is not None]
			if not parts or t >= len(row) or whole_number(row[t]) is None:
				continue
			checked += 1
			equal += whole_number(row[t]) == sum(parts)
		# One row can add up by chance; a TOTAL column is proven by two rows or more.
		if checked >= 2 and equal >= 0.6 * checked:
			total, proven = t, True
			break
	return block, total, proven


def find_header_row(rows, sizes):
	"""Index of the row that looks most like the table header, or None."""
	best, best_score = None, 0
	for r, row in enumerate(rows[:HEADER_SCAN_ROWS]):
		targets = [guess_target(v, sizes)[0] for v in row if isinstance(v, str)]
		found = {t for t in targets if t}
		block, _total, proven = size_block(rows, r, sizes)
		if block and all(not isinstance(row[c], str) for c in block) and not (found - {"size_qty"}):
			block = []  # a row of numbers with no Style or Color header is data, not a header
		size_cols = max(targets.count("size_qty"), len(block))
		score = len(found - {"size_qty"}) + (2 if size_cols >= 2 else 0) + (3 if proven else 0)
		# An order table has quantities; a fabric or trims list has fabrics or accessories.
		useful = "qty" in found or size_cols >= 2 or "size" in found or "fabric" in found or "accessory" in found
		if score >= 2 and useful and score > best_score:
			best, best_score = r, score
	return best


def detect_columns(sheet, header_row, sizes, saved=None, known=None):
	"""Suggested mapping of every column under the header row.
	saved: {"letters": {column letter: (target, size)}, "headers": {normalized header: (target, size)}}
	from the customer's template; a saved column letter wins over a saved header, and both over the guess."""
	saved = saved or {}
	by_letter = saved.get("letters") or {}
	by_header = saved.get("headers") or {}
	rows = sheet["rows"]
	header = rows[header_row] if header_row is not None and header_row < len(rows) else []
	width = max((len(r) for r in rows), default=0)
	sub = sub_header(rows, header_row)
	block, total_col, proven = size_block(rows, header_row, sizes) if header_row is not None and header_row < len(rows) else ([], None, False)
	has_sizes = bool(block) or any(guess_target(v, sizes)[0] == "size_qty" for v in header if isinstance(v, str))
	columns = []
	for c in range(width):
		text = header[c] if c < len(header) else None
		samples = [rows[r][c] for r in range(header_row + 1, min(header_row + 30, len(rows))) if c < len(rows[r]) and rows[r][c] is not None]
		letter = column_letter(c)
		if text is None and not samples and letter not in by_letter:
			continue
		key = normalize(text)
		size = ""
		if letter in by_letter:
			(target, size), confidence, source = by_letter[letter], 100, "Template"
		elif key and key in by_header:
			(target, size), confidence, source = by_header[key], 100, "Template"
		else:
			target, confidence = guess_target(text, sizes)
			if c in block and (not target or confidence < 90):
				# Found from the numbers under it; surer when a TOTAL column adds up to it.
				target, confidence = "size_qty", 95 if proven else 80
			elif c == total_col:
				target, confidence = "ignore", 100
			elif not target and known:
				target, confidence = known_values_target(samples, known)
			source = "Detected" if target else ""
			below = sub.get(c)
			if below in NOT_ORDER_WORDS:
				# 'Shipped' under a size or a total: never part of the order.
				target, confidence, source = "ignore", 100, "Detected"
			elif has_sizes and normalize(text) in TOTAL_WORDS:
				# A total column next to size columns repeats their sum.
				target, confidence, source = "ignore", 100, "Detected"
		if target == "size_qty" and not size and text is not None:
			number = whole_number(text) if not isinstance(text, str) else None
			size = str(number) if number is not None else str(text).strip()
		columns.append(
			{
				"column": letter,
				"col_index": c,
				"header": "" if text is None else str(text),
				"sample_value": ", ".join(str(s) for s in samples[:3])[:140],
				"target": target or "",
				"size": size or "",
				"confidence": confidence,
				"source": source,
			}
		)
	return columns


def known_values_target(samples, known):
	"""A column with an unclear header named from its values: if most of them are Styles (or Colors,
	Teams...) already in the system, that is what the column holds. known: {target: set of normalized names}."""
	texts = [normalize(v) for v in samples if isinstance(v, str) and normalize(v)]
	if len(texts) < 2:
		return None, 0
	best, share = None, 0
	for target, names in known.items():
		hits = sum(1 for t in texts if t in names) / len(texts)
		if hits > share:
			best, share = target, hits
	return (best, int(60 + 30 * share)) if share >= 0.5 else (None, 0)


def sub_header(rows, header_row):
	"""{column: word} of a second header line like 'PO Qty | Shipped' right under the header, or {}."""
	if header_row is None or header_row + 1 >= len(rows):
		return {}
	line = rows[header_row + 1]
	words = {c: normalize(v) for c, v in enumerate(line) if isinstance(v, str) and normalize(v)}
	known = [w for w in words.values() if w in ORDER_QTY_WORDS or w in NOT_ORDER_WORDS]
	return words if len(known) >= 2 else {}


def find_document_fields(sheet, before_row=None):
	"""Order details written above the table, e.g. 'PO No: 4501' or 'Buyer' with the value in a cell
	to its right or below it. Returns {field: (value, cell)} and the set of cells used."""
	found, used = find_labels(sheet, before_row, DOCUMENT_FIELDS)
	if "customer_po_number" not in found:
		po = po_in_text(sheet, before_row)
		if po:
			found["customer_po_number"] = po
	return found, used


def find_sheet_fields(sheet, before_row=None):
	"""Style and fabric written once above the table; they apply to every row of the sheet."""
	return find_labels(sheet, before_row, SHEET_FIELDS)


def find_labels(sheet, before_row, fields):
	rows = sheet["rows"]
	last = before_row if before_row is not None else min(len(rows), HEADER_SCAN_ROWS)
	found, used = {}, set()
	for r in range(min(last, len(rows))):
		row = rows[r]
		for c, value in enumerate(row):
			if not isinstance(value, str):
				continue
			# A merged label repeats across its cells; read it once.
			if c > 0 and row[c - 1] == value:
				continue
			label, inline = value, None
			if ":" in value:
				label, inline = value.split(":", 1)
				inline = clean_inline(inline)
			key = normalize(label)
			field = label_field(key, fields)
			if not field:
				continue
			if field in found:
				# The same label again (e.g. a second 'Dated:-'): it is a label, not a value to review.
				if inline is None:
					used.add((r, c))
				continue
			cell = (r, c)
			check = VALUE_CHECKS.get(field)
			if inline is not None and (is_label(inline) or (check and not check(inline))):
				inline = None
			if inline is None:
				inline, cell = value_beside(rows, r, c, value, check)
			if inline is not None:
				text = str(inline).strip()
				if field == "customer_po_number":
					# 'CM PO# 2139018' beside the label: the number only.
					inner = PO_IN_TEXT.search(text)
					if inner:
						text = inner.group(1)
				found[field] = (text, cell_ref(*cell))
				used.update({(r, c), cell})
	return found, used


def label_field(key, fields):
	"""The field a label names; a small typo ('DELVIERY') is accepted for labels of 6 letters or more."""
	field = next((f for f, syns in fields.items() if key in syns), None)
	if field or len(key) < 6:
		return field
	for f, syns in fields.items():
		for syn in syns:
			if len(syn) >= 6 and abs(len(syn) - len(key)) <= 2 and similarity(key, syn) >= 85:
				return f
	return None


PO_IN_TEXT = re.compile(r"(?:^|[\s(])P\.?\s?O\.?\s*(?:#|NO\.?|NUMBER|NUM)\s*[:.\-]?\s*([A-Z0-9][A-Z0-9\-/]{2,})", re.I)


def po_in_text(sheet, before_row=None):
	"""A PO written inside a cell with other words, e.g. 'CM PO# 2139018'. Returns (value, cell) or None."""
	rows = sheet["rows"]
	for r in range(min(before_row if before_row is not None else len(rows), len(rows))):
		for c, value in enumerate(rows[r]):
			if isinstance(value, str):
				match = PO_IN_TEXT.search(value)
				if match:
					return match.group(1), cell_ref(r, c)
	return None


def clean_inline(text):
	"""'-' or ' ' after a colon ('Dated:-') is not a value."""
	text = (text or "").strip()
	return text if re.search(r"[A-Za-z0-9]", text) else None


def value_beside(rows, r, c, label, check=None):
	"""First filled cell to the right of a label (stopping at the next label), else the cell below it.
	check: a test the value must pass, e.g. a date; cells that fail it are passed over."""
	row = rows[r]
	for cc in range(c + 1, min(c + 1 + LABEL_SCAN_CELLS, len(row))):
		value = row[cc]
		if value is None or value == label:
			continue
		if is_label(value) or not clean_inline(str(value)):
			break
		if check and not check(value):
			continue
		return value, (r, cc)
	if r + 1 < len(rows) and c < len(rows[r + 1]):
		value = rows[r + 1][c]
		if value not in (None, label) and not is_label(value) and clean_inline(str(value)) and (not check or check(value)):
			return value, (r + 1, c)
	return None, (r, c)


DATE_FIELDS = ("order_date", "ship_date")
DATE_PATTERNS = (
	re.compile(r"^\d{4}-\d{1,2}-\d{1,2}"),
	re.compile(r"\b\d{1,2}[-/ .][A-Za-z]{3,9}[-/ .,]+\d{2,4}\b"),
	re.compile(r"\b[A-Za-z]{3,9}[-/ .]\d{1,2}[-/ .,]+\d{2,4}\b"),
	re.compile(r"\b\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}\b"),
)


def is_date_like(value):
	if isinstance(value, (datetime.date, datetime.datetime)):
		return True
	return any(p.search(str(value)) for p in DATE_PATTERNS)


def is_po_like(value):
	"""A PO number: short, with a digit in it ('AE45323', '4501-A'); not a title or an address."""
	text = str(value).strip()
	return bool(re.search(r"\d", text)) and len(text) <= 30 and len(text.split()) <= 3 and not is_date_like(value)


def is_name_like(value):
	"""A customer name: has letters; not a date or a number."""
	text = str(value).strip()
	return (
		bool(re.search(r"[A-Za-z]{2}", text))
		and not is_date_like(value)
		and not PO_IN_TEXT.search(text)
		and len(text) <= 140
	)


# What a value must look like for the label it sits next to.
VALUE_CHECKS = {"order_date": is_date_like, "ship_date": is_date_like, "customer_po_number": is_po_like, "customer": is_name_like}


def is_label(value):
	"""True for text that is itself a label like 'Buyer:' or 'PO No', not a value."""
	if not isinstance(value, str):
		return False
	text = value.strip()
	if text.endswith(":") or text.endswith(":-"):
		return True
	key = normalize(text)
	return any(key in syns for syns in list(DOCUMENT_FIELDS.values()) + list(SHEET_FIELDS.values()))


def split_style(text):
	"""'SUB50284 Women's Racerback' -> ('SUB50284', "Women's Racerback"). The first word is the style code
	when it has a digit in it; otherwise the whole text is the description."""
	text = (text or "").strip()
	if "//" in text:
		# '341863W-SUB//BULLEEN LIONS 2026 CREW JUMPER//...': the code, then the description.
		first, _sep, rest = text.partition("//")
		first = first.strip()
		if re.search(r"\d", first) and " " not in first:
			return first, rest.replace("//", " - ").strip() or None
	first, _sep, rest = text.partition(" ")
	if re.search(r"\d", first):
		return first, rest.strip() or None
	return None, text or None


def to_number(value):
	if value is None or value == "":
		return None
	if isinstance(value, (int, float)):
		return value
	text = str(value).replace(",", "").strip()
	match = re.fullmatch(r"-?\d+(\.\d+)?", text)
	return float(text) if match else None


def first_number(value):
	"""180 from '180 GSM', 58 from '58"' or '58 inch'."""
	if value is None:
		return None
	if isinstance(value, (int, float)):
		return value
	match = re.search(r"\d+(\.\d+)?", str(value).replace(",", ""))
	return float(match.group()) if match else None


def last_number(value):
	"""140 from '130-140g'; the same as first_number when only one number is given."""
	if value is None:
		return None
	if isinstance(value, (int, float)):
		return value
	numbers = re.findall(r"\d+(?:\.\d+)?", str(value).replace(",", ""))
	return float(numbers[1]) if len(numbers) > 1 else first_number(value)


def is_total_row(row):
	first = next((v for v in row if isinstance(v, str)), "")
	return normalize(first) in TOTAL_WORDS or normalize(first).startswith("total ")


def extract_sheet(sheet, header_row, columns, defaults=None):
	"""Order rows, fabrics, accessories and unmapped values of one sheet, read with the given mapping.
	columns: [{"col_index", "column", "header", "target", "size"}].
	defaults: {target: value} written once above the table (style, fabric...), used where a row has none."""
	defaults = {k: v for k, v in (defaults or {}).items() if v not in (None, "")}
	fabric_source = defaults.pop("_fabric_source", None)
	rows = sheet["rows"]
	name = sheet["name"]
	items, materials, unmapped, warnings = [], [], [], []
	by_target = {}
	for col in columns:
		if col.get("target"):
			by_target.setdefault(col["target"], []).append(col)
	single = {t: cols[0]["col_index"] for t, cols in by_target.items() if t not in ("size_qty", "accessory", "ignore")}
	for t, cols in by_target.items():
		if t not in ("size_qty", "accessory", "ignore") and len(cols) > 1:
			warnings.append(
				f"Sheet {name}: {COLUMN_TARGETS[t][0]} is mapped to {len(cols)} columns; column {cols[0]['column']} is used."
			)
	size_cols = by_target.get("size_qty", [])
	accessory_cols = by_target.get("accessory", [])
	unmapped_cols = [col for col in columns if not col.get("target")]
	if not size_cols and "qty" not in single and not accessory_cols and "fabric" not in single:
		warnings.append(f"Sheet {name}: no Qty, size, fabric or accessory column is mapped, so nothing is read from it.")

	# The file's own TOTAL column and TOTAL row are used to check what was read.
	total_cols = [col["col_index"] for col in by_target.get("ignore", []) if "total" in normalize(col.get("header")).split()]
	total_col = total_cols[0] if size_cols and total_cols else None
	row_mismatches = []
	read_all = read_since_total = 0

	carried = {}
	seen_materials = set()
	running = {}
	for r in range(header_row + 1, len(rows)):
		row = rows[r]
		if is_total_row(row) and (size_cols or "qty" in single):
			stated = to_number(row[total_col]) if total_col is not None and total_col < len(row) else None
			if stated is None:
				stated = to_number(row[single["qty"]]) if "qty" in single and single["qty"] < len(row) else None
			if stated is not None and stated not in (read_since_total, read_all):
				warnings.append(
					f"Sheet {name} row {r + 1}: the file's total is {fmt_number(stated)} but "
					f"{fmt_number(read_since_total)} was read. Check the rows above it."
				)
			read_since_total = 0
		if all(v is None for v in row) or is_total_row(row):
			running = {}
			continue
		if is_sum_row(row, single, size_cols, running):
			# A row without style, team or color whose quantities are the sum of the rows above: a total.
			running = {}
			continue

		def get(target):
			c = single.get(target)
			return row[c] if c is not None and c < len(row) else None

		values = {t: get(t) for t in single}
		size_values = [(col, row[col["col_index"]] if col["col_index"] < len(row) else None) for col in size_cols]
		has_qty = any(to_number(v) for _c, v in size_values) or to_number(values.get("qty"))
		if not has_qty and is_sub_header(values, size_values):
			continue
		if has_qty:
			for t in CARRY_DOWN:
				if values.get(t) is None and t in single and carried.get(t) is not None:
					values[t] = carried[t]
		for t in CARRY_DOWN:
			if values.get(t) is not None:
				carried[t] = values[t]
		for t, value in defaults.items():
			if values.get(t) is None:
				values[t] = value

		style = values.get("style_code")
		base = {
			"sheet": name,
			"row_no": r + 1,
			"style_code": none_or_str(style),
			"product_description": none_or_str(values.get("product_description")),
			"colorway": none_or_str(values.get("colorway")),
			"team_text": none_or_str(values.get("team")),
			"color_text": none_or_str(values.get("color")),
		}
		for col, value in size_values:
			running[col["col_index"]] = running.get(col["col_index"], 0) + (to_number(value) or 0)
		if size_cols:
			row_qty = 0
			for col, value in size_values:
				qty = to_number(value)
				if value is not None and qty is None:
					unmapped.append(value_row(name, r, col, value, "Size qty is not a number"))
				if qty:
					row_qty += qty
					items.append({**base, "size_text": col["size"], "qty": qty, "source": cell_ref(r, col["col_index"])})
			stated = to_number(row[total_col]) if total_col is not None and total_col < len(row) else None
			if stated is not None and row_qty and stated != row_qty:
				row_mismatches.append(f"row {r + 1}: sizes {fmt_number(row_qty)}, total {fmt_number(stated)}")
			read_all += row_qty
			read_since_total += row_qty
		elif "qty" in single:
			qty = to_number(values.get("qty"))
			if values.get("qty") is not None and qty is None:
				unmapped.append(value_row(name, r, {"col_index": single["qty"], "header": "Qty"}, values.get("qty"), "Qty is not a number"))
			if qty:
				read_all += qty
				read_since_total += qty
				items.append(
					{**base, "size_text": none_or_str(values.get("size")), "qty": qty, "source": cell_ref(r, single["qty"])}
				)

		fabric = values.get("fabric")
		if fabric is None:
			# Fabric details given without a fabric name are still kept, described by what is given.
			details = [values.get(t) for t in ("composition", "gsm", "width") if values.get(t) is not None]
			if details:
				fabric = " ".join(str(d) for d in details)
		if fabric is not None:
			material = {
				"material_type": "Fabric",
				"style_code": base["style_code"],
				"excel_description": str(fabric),
				"gsm": first_number(values.get("gsm")),
				"gsm_to": last_number(values.get("gsm")),
				"width": none_or_str(values.get("width")),
				"composition": none_or_str(values.get("composition")),
				"color_text": base["color_text"],
				"consumption": to_number(values.get("consumption")),
				"uom": none_or_str(values.get("uom")),
				"source": material_source(name, r, single, fabric_source),
			}
			add_material(materials, seen_materials, material)
		for col in accessory_cols:
			value = row[col["col_index"]] if col["col_index"] < len(row) else None
			if value is None:
				continue
			header = col.get("header") or ""
			description = str(value)
			if header and normalize(header) not in COLUMN_TARGETS["accessory"][1]:
				description = f"{header}: {value}"
			material = {
				"material_type": "Accessory",
				"style_code": base["style_code"],
				"excel_description": description,
				"color_text": base["color_text"],
				"consumption": to_number(values.get("accessory_consumption")) if len(accessory_cols) == 1 else None,
				"uom": none_or_str(values.get("uom")) if len(accessory_cols) == 1 else None,
				"source": f"{name}!{cell_ref(r, col['col_index'])}",
			}
			add_material(materials, seen_materials, material)

		for col in unmapped_cols:
			c = col["col_index"]
			value = row[c] if c < len(row) else None
			# A merged cell spills its text into the next columns; it is read once.
			if value is not None and not (isinstance(value, str) and c > 0 and row[c - 1] == value):
				unmapped.append(value_row(name, r, col, value, "Column not mapped"))
	if row_mismatches:
		shown = "; ".join(row_mismatches[:5]) + (f" and {len(row_mismatches) - 5} more" if len(row_mismatches) > 5 else "")
		warnings.append(f"Sheet {name}: the size quantities do not add up to the TOTAL column ({shown}). Check those rows in the file.")
	return items, materials, unmapped, warnings


def fmt_number(value):
	return str(int(value)) if float(value).is_integer() else str(value)


def material_source(sheet, r, single, fabric_source):
	"""Cell a fabric was read from: its column on this row, else the label above the table."""
	for target in ("fabric", "composition", "gsm", "width"):
		if target in single:
			return f"{sheet}!{cell_ref(r, single[target])}"
	return f"{sheet}!{fabric_source}" if fabric_source else sheet


def is_sum_row(row, single, size_cols, running):
	if not size_cols or not running:
		return False
	for target in ("style_code", "colorway", "team", "color", "product_description"):
		c = single.get(target)
		if c is not None and c < len(row) and row[c] not in (None, ""):
			return False
	numbers = {col["col_index"]: to_number(row[col["col_index"]]) if col["col_index"] < len(row) else None for col in size_cols}
	if not any(numbers.values()):
		return False
	return all((numbers[c] or 0) == running.get(c, 0) for c in numbers)


def is_sub_header(values, size_values):
	"""A second header line under the first, e.g. 'PO Qty | Shipped' under each size: only text in the
	quantity columns and nothing in the style, team or color columns."""
	qty_cells = [v for _c, v in size_values if v is not None]
	if values.get("qty") is not None:
		qty_cells.append(values["qty"])
	if not qty_cells or any(to_number(v) is not None for v in qty_cells):
		return False
	return not any(values.get(t) for t in ("style_code", "team", "color", "colorway", "fabric", "accessory"))


def sheet_defaults(fields):
	"""Row defaults from the style and fabric found above a sheet's table.
	'_fabric_source' holds the cell the fabric was read from."""
	out = {}
	if fields.get("fabric"):
		out["_fabric_source"] = fields["fabric"][1]
	if fields.get("garment_style"):
		code, description = split_style(fields["garment_style"][0])
		out["style_code"] = code
		out["product_description"] = description
	for target in ("product_description", "fabric", "gsm", "width", "composition", "colorway"):
		if fields.get(target) and not out.get(target):
			out[target] = fields[target][0]
	return out


def repeated_rows(items):
	"""Rows that repeat the same style, colorway, team, color and size, e.g. a summary sheet that
	lists every team again. Returns {key: [sheet!cell, ...]} for keys found more than once."""
	seen = {}
	for row in items:
		key = tuple(normalize(row.get(k)) for k in ("style_code", "colorway", "team_text", "color_text", "size_text"))
		seen.setdefault(key, []).append(f"{row['sheet']}!{row['source']}")
	return {key: cells for key, cells in seen.items() if len(cells) > 1}


def is_summary_sheet(name):
	key = normalize(name)
	return any(word in key.split() for word in ("total", "totals", "summary", "recap"))


def add_material(materials, seen, material):
	key = (
		material["material_type"],
		material.get("style_code") or "",
		normalize(material["excel_description"]),
		material.get("gsm"),
		normalize(material.get("width")),
		normalize(material.get("composition")),
		normalize(material.get("color_text")) if material["material_type"] == "Accessory" else "",
	)
	if key not in seen:
		seen.add(key)
		materials.append(material)


def value_row(sheet, r, col, value, reason):
	return {
		"sheet": sheet,
		"cell": cell_ref(r, col["col_index"]),
		"header": col.get("header") or "",
		"cell_value": str(value)[:140],
		"reason": reason,
	}


def none_or_str(value):
	return None if value is None else str(value).strip()


def leftover_cells(sheet, until_row, used, reason):
	"""Every filled cell above the table (or in a sheet without one) that was not read as an order field."""
	rows = sheet["rows"]
	out = []
	for r in range(min(until_row, len(rows))):
		for c, value in enumerate(rows[r]):
			if value is None or (r, c) in used:
				continue
			# A merged cell repeats its text across and down; list it once. Numbers are always listed.
			if isinstance(value, str) and (
				(c > 0 and rows[r][c - 1] == value) or (r > 0 and c < len(rows[r - 1]) and rows[r - 1][c] == value)
			):
				continue
			out.append({"sheet": sheet["name"], "cell": cell_ref(r, c), "header": "", "cell_value": str(value)[:140], "reason": reason})
	return out


# ---------------------------------------------------------------- one style written with a team or color ending

STYLE_ENDING_SEPARATORS = " -_/."


def is_abbreviation(short, text):
	"""'GEO' of 'GEORGIA', 'NOT' of 'NOTRE DAME', '49' of '49ERS', 'BLK' of 'BLACK': the same first
	letter or digit and the rest in order; or the initials, e.g. 'HG' of 'HEATHER GREY'."""
	short = re.sub(r"[^A-Z0-9]", "", str(short).upper())
	letters = re.sub(r"[^A-Z0-9]", "", str(text or "").upper())
	if not short or not letters or short[0] != letters[0]:
		return False
	initials = "".join(w[0] for w in re.findall(r"[A-Z0-9]+", str(text).upper()))
	if short == initials:
		return True
	rest = iter(letters[1:])
	return all(ch in rest for ch in short[1:])


def variant_bases(code, value):
	"""Every style the code could be once the part naming the team or color is taken off its start or
	end: for LI-HNFLOX (LIONS) that is HNFLOX, for HNFLOXSST-CF (CHIEFS) HNFLOXSST.
	Returns {style: (cut at a dash or space, the part is the team's whole name or a whole word of it,
	the part is how people shorten a name: its first letters or initials)}."""
	words = {w for w in re.findall(r"[A-Z0-9]+", str(value).upper())}
	whole = re.sub(r"[^A-Z0-9]", "", str(value).upper())
	bases = {}
	for length in range(2, min(len(code) - 2, 20) + 1):
		for part, base, joint, inner in (
			(code[-length:], code[:-length], code[-length - 1 : -length], code[-length - 1 : -length]),
			(code[:length], code[length:], code[length : length + 1], code[length : length + 1]),
		):
			# A cut at a dash or space is surer than one inside a word: LIONS JERSEY is JERSEY, not S JERSEY.
			clean = joint in STYLE_ENDING_SEPARATORS or part[-1:] in STYLE_ENDING_SEPARATORS or part[:1] in STYLE_ENDING_SEPARATORS
			base = base.strip(STYLE_ENDING_SEPARATORS)
			bare = part.strip(STYLE_ENDING_SEPARATORS)
			if len(re.sub(r"[^A-Za-z0-9]", "", base)) < 3:
				continue
			if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ]*[A-Za-z0-9]", bare or "-"):
				continue
			if bare.isdigit():
				if not re.search(r"[A-Za-z]", str(value)):
					continue  # a number names a team only inside a name like 49ERS
				if not clean and inner.isdigit():
					continue  # digits glued to digits are one number: SUB50284 is not SUB502 + '84'
			if is_abbreviation(part, value):
				key = re.sub(r"[^A-Z0-9]", "", bare.upper())
				full = key == whole or key in words
				# How people shorten a name: its first letters (EA, EAG for EAGLES) or its initials.
				natural = full or whole.startswith(key) or key == "".join(w[0] for w in re.findall(r"[A-Z0-9]+", str(value).upper()))
				old = bases.get(base, (False, False, False))
				bases[base] = (old[0] or clean, old[1] or full, old[2] or natural)
	return bases


def shared_joint(base, codes):
	"""How many letters every code has right next to the style, on the team's side."""
	parts = []
	for code in codes:
		if code.startswith(base):
			parts.append(code[len(base) :].strip(STYLE_ENDING_SEPARATORS).upper())
		elif code.endswith(base):
			parts.append(code[: -len(base)].strip(STYLE_ENDING_SEPARATORS).upper()[::-1])
		else:
			return 0
	if len(parts) < 2 or not all(parts):
		return 0
	n = 0
	while all(len(p) > n for p in parts) and len({p[n] for p in parts}) == 1:
		n += 1
	return n


def split_style_endings(items, known_styles=None):
	"""Some buyers write one style with the team (or color) in its code: NCAAP2193GEO for Georgia,
	HNFLOXSST-CF for Chiefs, LI-HNFLOX for Lions. Such codes are one style with the team as its variant.
	The style is the part that is left in 2 or more codes once each code's own team (or color) short
	form is taken off its start or end, with a different team for each code. A code of the same style
	whose ending is not a short form (UKY for Kentucky) joins when it is that style plus 2-5 letters.
	known_styles: {normalized name: name} of the Styles already in the system; a code that is one of them
	plus its team is read as it, and between two possible styles the one in the system wins.
	Returns {full code: style}."""
	known_styles = known_styles or {}
	rows_by_code = {}
	for item in items:
		if item.get("style_code"):
			rows_by_code.setdefault(item["style_code"], []).append(item)
	# A code that is itself a Style in the system was made on purpose: it is kept.
	rows_by_code = {code: rows for code, rows in rows_by_code.items() if normalize(code) not in known_styles}
	if not rows_by_code or (len(rows_by_code) < 2 and not known_styles):
		return {}

	# A code that is a style already in the file (or in the system) plus its own team or color: HNFLYGCSS-49 for the
	# 49ERS next to HNFLYGCSS for the other teams.
	known = {**known_styles, **{normalize(code): code for code in rows_by_code}}
	on_known = {}
	for field in ("team_text", "color_text", "colorway"):
		for code, rows in rows_by_code.items():
			values = {normalize(r.get(field)): r.get(field) for r in rows if r.get(field)}
			if code in on_known or not values:
				continue
			# A code ordered for two teams (CO for COLTS and COWBOYS) must fit each of them.
			fitting = None
			for value in values.values():
				found = {b for b in variant_bases(code, value) if normalize(b) in known and normalize(b) != normalize(code)}
				fitting = found if fitting is None else fitting & found
			bases = sorted(fitting or [])
			if bases:
				on_known[code] = known[normalize(max(bases, key=len))]

	best = {}
	for field in ("team_text", "color_text", "colorway"):
		value_of = {}
		for code, rows in rows_by_code.items():
			values = {normalize(r.get(field)): r.get(field) for r in rows if r.get(field)}
			if len(values) == 1:
				value_of[code] = next(iter(values.values()))
		result = {}
		left = {code: value for code, value in value_of.items() if code not in on_known}
		while len(left) >= 2:
			candidates, clean_cuts, full_cuts, natural_cuts = {}, {}, {}, {}
			for code, value in left.items():
				for base, (clean, full, natural) in variant_bases(code, value).items():
					candidates.setdefault(base, set()).add(code)
					clean_cuts[base] = clean_cuts.get(base, 0) + clean
					full_cuts[base] = full_cuts.get(base, 0) + full
					natural_cuts[base] = natural_cuts.get(base, 0) + natural
			# The style shared by the most codes; then the one cut at a dash or space; then the one cut
			# after the team's first letters, as people shorten names (JETSUB50284 is SUB50284, not UB50284);
			# then the one cut after the team's whole name (BROWNSHNFLY is HNFLY, not SHNFLY); then the one
			# that takes more of the team's name (ABRHN 100 for AUBURN is HN 100, not RHN 100).
			# Letters that every code has next to the style are the style's own: in AB12CDS, AB12CDM,
			# AB12CDL the style is AB12CD (with sizes), not AB12 with 'CDS' for the CARDINALS.
			fits = []
			for base, codes in candidates.items():
				if len(codes) < 2:
					continue
				shared = shared_joint(base, codes)
				all_full = full_cuts[base] == len(codes)
				if shared >= 2 and len(codes) >= 3 and not all_full:
					continue
				penalty = shared if not all_full else 0
				in_system = normalize(base) in known_styles
				fits.append((len(codes), in_system, clean_cuts[base], -penalty, natural_cuts[base], full_cuts[base], -len(base), base, codes))
			fits = [f for f in fits if len({normalize(left[c]) for c in f[-1]}) == len(f[-1])]
			chosen = None
			for *score, base, codes in sorted(fits, reverse=True):
				codes = set(codes)
				full = score[5]
				pattern = re.compile(
					r"^(?:" + re.escape(base) + r"[" + re.escape(STYLE_ENDING_SEPARATORS) + r"]*[A-Za-z]{2,5}|[A-Za-z]{2,5}["
					+ re.escape(STYLE_ENDING_SEPARATORS) + r"]*" + re.escape(base) + r")$"
				)
				taken = {normalize(left[c]) for c in codes}
				for code, value in left.items():
					if code not in codes and pattern.match(code) and normalize(value) not in taken:
						codes.add(code)
						taken.add(normalize(value))
				# Checked again with the codes that joined: AB12CDS, AB12CDM, AB12CDL, AB12CDXL share 'CD',
				# so they are sizes of AB12CD even if 'CDS' and 'CDL' look like two teams.
				if shared_joint(base, codes) >= 2 and len(codes) >= 3 and full < len(codes):
					continue
				chosen = (base, codes)
				break
			if not chosen:
				break
			base, codes = chosen
			for code in codes:
				result[code] = base
				left.pop(code)
		# A code ordered for two teams with the same short form (BRO for BROWNS and BRONCOS) joins its
		# style when the short form fits each of them.
		styles = {normalize(b): b for b in result.values()}
		for code, rows in rows_by_code.items():
			values = {normalize(r.get(field)): r.get(field) for r in rows if r.get(field)}
			if code in result or code in on_known or len(values) < 2:
				continue
			fitting = None
			for value in values.values():
				found = {normalize(b) for b in variant_bases(code, value)} & set(styles)
				fitting = found if fitting is None else fitting & found
			if fitting:
				result[code] = styles[max(fitting, key=len)]
		if len(result) > len(best):
			best = result
	return {**best, **on_known}
