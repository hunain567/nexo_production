"""Match a fabric or accessory read from the customer's file to an existing Item.

Kept free of Frappe so it can be tested on its own. Rules:
1. An exact match (item code or item name, ignoring case and signs) or a saved alias is the answer.
2. Otherwise the closest items are scored on their text and their GSM, width and composition and listed as
   suggestions. A suggestion is never chosen automatically; the user picks it.
3. Nothing is ever created here.
"""

import re

from .extractor import normalize

try:
	from rapidfuzz import fuzz

	def token_score(a, b):
		return max(fuzz.token_set_ratio(a, b), fuzz.partial_ratio(a, b) * 0.9)

except ImportError:  # pragma: no cover
	from difflib import SequenceMatcher

	def token_score(a, b):
		return SequenceMatcher(None, a, b).ratio() * 100


# Below this score an item is not worth suggesting.
DEFAULT_THRESHOLD = 60
# Two suggestions this close are both plausible: the match is Ambiguous.
AMBIGUOUS_GAP = 5
MAX_SUGGESTIONS = 5

# Words that say nothing about which fabric it is.
NOISE_WORDS = {"fabric", "fabrics", "the", "and", "with", "for", "of", "g", "gm", "gms", "gsm", "inch", "inches", "cm"}

FIBRES = {
	"polyester": ["polyester", "poly", "pes", "pet"],
	"cotton": ["cotton", "cot", "co"],
	"spandex": ["spandex", "elastane", "lycra", "ea", "el"],
	"nylon": ["nylon", "polyamide", "pa"],
	"viscose": ["viscose", "rayon", "cv"],
	"wool": ["wool", "wo"],
	"acrylic": ["acrylic", "pan"],
}


def clean_words(text):
	words = [w for w in normalize(text).split() if w not in NOISE_WORDS and not re.fullmatch(r"\d+(g|gm|gms)?", w)]
	return " ".join(words)


def number_range(value):
	"""(low, high) from 180, '180', '130-140g', '130 to 140 GSM'; None when there is no number."""
	if value is None or value == "":
		return None
	if isinstance(value, (int, float)):
		return (float(value), float(value))
	numbers = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", str(value).replace(",", ""))]
	if not numbers:
		return None
	return (min(numbers[:2]), max(numbers[:2]))


def gsm_in_text(text):
	"""GSM written inside a description, e.g. 'Interlock 180 GSM' or '180gsm'."""
	match = re.search(r"(\d{2,3}(?:\s*[-/]\s*\d{2,3})?)\s*(?:g\s*/?\s*m2|gsm|gms|gm|g)\b", str(text or ""), re.I)
	return number_range(match.group(1)) if match else None


def composition(text):
	"""{'polyester': 100} from '100% Polyester', '95/5 Poly Spandex', '95% PES 5% EA'. A fibre without a
	percentage gets 0, meaning 'present'."""
	raw = str(text or "")
	tokens = normalize(raw.replace("%", " % ")).split()
	found = []
	for i, token in enumerate(tokens):
		fibre = next((f for f, names in FIBRES.items() if token in names), None)
		if fibre and fibre not in [f for f, _i in found]:
			found.append((fibre, i))
	if not found:
		return {}
	ratio = re.search(r"\b(\d{1,3})\s*/\s*(\d{1,3})\b", raw)
	if ratio and len(found) == 2:
		return {found[0][0]: int(ratio.group(1)), found[1][0]: int(ratio.group(2))}
	out = {}
	for fibre, i in found:
		percent = 0
		# '100 % polyester' or 'polyester 100 %'
		if i >= 2 and tokens[i - 1] == "%" and tokens[i - 2].isdigit():
			percent = int(tokens[i - 2])
		elif i >= 1 and tokens[i - 1].isdigit():
			percent = int(tokens[i - 1])
		elif i + 1 < len(tokens) and tokens[i + 1].isdigit():
			percent = int(tokens[i + 1])
		out[fibre] = percent
	return out


def compare_ranges(wanted, have, tolerance):
	"""1 when they overlap (within tolerance), 0 when far apart, None when one is unknown."""
	if not wanted or not have:
		return None
	low, high = wanted[0] - tolerance, wanted[1] + tolerance
	return 1 if have[1] >= low and have[0] <= high else 0


def compare_composition(wanted, have):
	if not wanted or not have:
		return None
	if set(wanted) != set(have):
		return 0
	for fibre in wanted:
		if wanted[fibre] and have[fibre] and abs(wanted[fibre] - have[fibre]) > 3:
			return 0
	return 1


def score_item(material, item):
	"""Score 0-100 for how well an item fits the material, and the reasons shown to the user."""
	text = clean_words(material.get("excel_description"))
	item_text = clean_words(" ".join(str(item.get(k) or "") for k in ("item_name", "item_code", "description")))
	text_score = token_score(text, item_text) if text and item_text else 0
	reasons = [f"Text {int(text_score)}%"]
	score = text_score

	if material.get("material_type") == "Fabric":
		# For a fabric the text counts for 70 points and GSM, composition and width for the other 30.
		score = text_score * 0.7
		wanted_gsm = material.get("gsm_range") or gsm_in_text(material.get("excel_description"))
		have_gsm = number_range(item.get("gsm")) or gsm_in_text(item.get("item_name"))
		gsm = compare_ranges(wanted_gsm, have_gsm, 5)
		wanted_comp = composition(material.get("composition") or material.get("excel_description"))
		have_comp = composition(item.get("composition") or item.get("item_name"))
		comp = compare_composition(wanted_comp, have_comp)
		wanted_width = number_range(material.get("width"))
		width = compare_ranges(wanted_width, number_range(item.get("fabric_width")), 1)

		for label, result, bonus, penalty in (("GSM", gsm, 15, 25), ("Composition", comp, 10, 20), ("Width", width, 5, 10)):
			if result == 1:
				score += bonus
				reasons.append(f"{label} matches")
			elif result == 0:
				score -= penalty
				reasons.append(f"{label} differs")
	return max(0, min(100, int(round(score)))), reasons


def is_exact(material, item):
	key = normalize(material.get("excel_description"))
	return bool(key) and key in (normalize(item.get("item_code")), normalize(item.get("item_name")))


def match_material(material, items, aliases=None, threshold=DEFAULT_THRESHOLD):
	"""Returns {"status", "item", "confidence", "suggestions": [{"item_code", "item_name", "score", "reasons"}]}.
	items: dicts with item_code, item_name, description, gsm, fabric_width, composition.
	aliases: {normalized text in file: item_code} for this material type."""
	key = normalize(material.get("excel_description"))
	codes = {i["item_code"] for i in items}
	if aliases and key in aliases and aliases[key] in codes:
		return {"status": "Alias", "item": aliases[key], "confidence": 100, "suggestions": []}

	exact = [i for i in items if is_exact(material, i)]
	if len(exact) == 1:
		return {"status": "Exact", "item": exact[0]["item_code"], "confidence": 100, "suggestions": []}

	scored = []
	for item in items:
		score, reasons = score_item(material, item)
		if score >= threshold:
			scored.append({"item_code": item["item_code"], "item_name": item.get("item_name"), "score": score, "reasons": reasons})
	scored.sort(key=lambda s: (-s["score"], s["item_code"]))
	suggestions = scored[:MAX_SUGGESTIONS]
	if not suggestions:
		return {"status": "Missing", "item": None, "confidence": 0, "suggestions": []}
	close = len(suggestions) > 1 and suggestions[0]["score"] - suggestions[1]["score"] <= AMBIGUOUS_GAP
	return {
		"status": "Ambiguous" if close or len(exact) > 1 else "Suggested",
		"item": None,
		"confidence": suggestions[0]["score"],
		"suggestions": suggestions,
	}


# ---------------------------------------------------------------- Style, Team, Color and Size
#
# How a text from the file is matched to a record. Each result has a category, in business words:
#   Exact Match        the file's text is the record's name (capital letters aside).
#   High Confidence    an approved rule says so: the customer's alias, a general alias, the customer's
#                      style code prefix or suffix (template), or the same name once spaces and signs are
#                      left out ('Navy-Blue' and 'Navy Blue').
#   Medium Confidence  the same letters and digits with all spaces left out ('S/M' and 'SM'), or an exact
#                      name that belongs to another customer's style. Shown, never linked on its own.
#   Low Confidence     a similar name (a likeness score). Shown, never linked on its own: a similar code
#                      is often a different product.
#   Ambiguous          two records fit equally well. Never linked on its own.
#   No Match           nothing fits.
# Only Exact Match and High Confidence are linked without the user, and only when no other record fits
# as well. Nothing is ever created here.
#
# The likeness score (0-100) is rapidfuzz's ratio of the two normalized texts: how many characters
# have to change, as a share of their length. It says how alike two texts look, not how likely they are
# the same product; it is only used to list Low Confidence suggestions.

EXACT, HIGH, MEDIUM, LOW, AMBIGUOUS, NO_MATCH = (
	"Exact Match", "High Confidence", "Medium Confidence", "Low Confidence", "Ambiguous", "No Match",
)
CATEGORIES = (EXACT, HIGH, MEDIUM, LOW, AMBIGUOUS, NO_MATCH)
AUTO_CATEGORIES = (EXACT, HIGH)

# A similar name is listed when its likeness score is at least this.
SIMILAR_SCORE = 80
MAX_ALTERNATIVES = 5

try:
	from rapidfuzz import fuzz as _fuzz
	from rapidfuzz import process as _process

	def similar_names(key, keys, limit):
		return [(k, int(score)) for k, score, _i in _process.extract(key, keys, scorer=_fuzz.ratio, limit=limit, score_cutoff=SIMILAR_SCORE)]

except ImportError:  # pragma: no cover  (ERPNext v15 installs rapidfuzz)
	from difflib import SequenceMatcher as _SequenceMatcher
	from difflib import get_close_matches

	def similar_names(key, keys, limit):
		# get_close_matches skips most names with cheap upper bounds before the full comparison.
		close = get_close_matches(key, keys, n=limit, cutoff=SIMILAR_SCORE / 100)
		scored = [(k, int(_SequenceMatcher(None, key, k).ratio() * 100)) for k in close]
		return sorted(scored, key=lambda x: (-x[1], x[0]))


def compact(text):
	return normalize(text).replace(" ", "")


class NameIndex:
	"""The records of one DocType, looked up by name, by name without capital letters, signs or spaces.
	Built once for a whole import; every lookup after that is a dictionary lookup (likeness is checked
	only when nothing else fits)."""

	def __init__(self, names):
		self.names = list(dict.fromkeys(n for n in names if n))
		self.exact = set(self.names)
		self.lower, self.normalized, self.compacted = {}, {}, {}
		for n in self.names:
			self.lower.setdefault(n.lower(), []).append(n)
			self.normalized.setdefault(normalize(n), []).append(n)
			self.compacted.setdefault(compact(n), []).append(n)
		self.keys = list(self.normalized)
		# Results for texts matched without aliases or customer rules: the same text asks again (a code
		# on many rows, the same unknown code in many files of a run). Names only, no customer's data.
		self.results = {}

	def __contains__(self, name):
		return name in self.exact


MAX_KEPT_RESULTS = 20000


def match_text(text, index, customer_aliases=None, general_aliases=None, affixes=None, owner_of=None, customer=None):
	"""Every way the text could be a record of the index; see rank_text. A text matched with no aliases and
	no customer rules is matched once per index and the result reused (each caller gets its own copy)."""
	if customer_aliases or general_aliases or affixes or owner_of or not isinstance(text, str):
		return rank_text(text, index, customer_aliases, general_aliases, affixes, owner_of, customer)
	kept = index.results.get(text)
	if kept is None:
		kept = rank_text(text, index)
		if len(index.results) < MAX_KEPT_RESULTS:
			index.results[text] = kept
	return dict(kept, conflicts=list(kept["conflicts"]), alternatives=[dict(a) for a in kept["alternatives"]])


def rank_text(text, index, customer_aliases=None, general_aliases=None, affixes=None, owner_of=None, customer=None):
	"""Every way the text could be a record of the index, ranked, with the reasons in plain words.

	customer_aliases / general_aliases: {normalized text: record} approved for this customer / for all.
	affixes: the customer's style code prefixes and suffixes to leave out (template), e.g. ['CM-', '-AU'].
	owner_of: {record: customer} for records that belong to one customer (Styles).
	Returns {"text", "normalized", "proposed", "category", "method", "reason", "conflicts", "alternatives",
	"auto"}; alternatives: [{"name", "category", "method"}] other records that could fit."""
	out = {"text": text, "normalized": normalize(text), "proposed": None, "category": NO_MATCH, "method": "",
		"reason": "", "conflicts": [], "alternatives": [], "auto": False}
	if not text or not str(text).strip():
		out["reason"] = "The file has no value here."
		return out
	text = str(text).strip()
	key = normalize(text)
	found = []  # (rank, record, category, method, why); a lower rank is a stronger signal

	def add(rank, record, category, method, why):
		if record in index and not any(f[1] == record and f[0] <= rank for f in found):
			found.append((rank, record, category, method, why))

	customer_aliases = customer_aliases or {}
	general_aliases = general_aliases or {}
	if key in customer_aliases:
		add(0, customer_aliases[key], HIGH, "Customer alias", "an approved alias of this customer says so")
	if text in index.exact:
		add(1, text, EXACT, "Same name", "the record has exactly this name")
	for n in index.lower.get(text.lower(), []):
		add(1, n, EXACT, "Same name", "the record has this name (capital letters aside)")
	if key in general_aliases:
		add(2, general_aliases[key], HIGH, "General alias", "an approved alias for all customers says so")
	for n in index.normalized.get(key, []):
		add(3, n, HIGH, "Same name without signs", "the same name once spaces and signs are left out")
	for affix in affixes or []:
		a = affix.strip()
		if not a:
			continue
		for stripped in (text[len(a):] if text.upper().startswith(a.upper()) else None, text[: -len(a)] if text.upper().endswith(a.upper()) else None):
			if stripped and stripped.strip(" -_/."):
				for n in index.normalized.get(normalize(stripped), []):
					add(4, n, HIGH, "Customer style rule", f"the customer's template says to leave out '{a}'")
	for n in index.compacted.get(compact(text), []):
		add(5, n, MEDIUM, "Same letters and digits", "the same letters and digits, but the spaces or signs differ")
	if not found:
		for k, score in similar_names(key, index.keys, MAX_ALTERNATIVES):
			for n in index.normalized[k]:
				# Closer names rank first; two within 5 points of each other are equally likely.
				add(6 + (100 - score) / 100, n, LOW, "Similar name", f"a similar name (likeness {score} of 100)")

	# A record that belongs to another customer's style is not linked on its own, however exact.
	if owner_of and customer:
		checked = []
		for rank, record, category, method, why in found:
			owner = owner_of.get(record)
			if owner and owner != customer and category in AUTO_CATEGORIES:
				checked.append((max(rank, 5), record, MEDIUM, method, why + f", but it belongs to customer {owner}"))
			else:
				checked.append((rank, record, category, method, why))
		found = checked

	if not found:
		out["reason"] = f"No record is named '{text}' or close to it."
		return out
	found.sort(key=lambda f: (f[0], f[1]))
	best_rank = found[0][0]
	tie = 0.05 if best_rank >= 6 else 0  # likeness within 5 points
	best = [f for f in found if f[0] - best_rank <= tie]
	rest = [f for f in found if f[0] != best_rank]
	out["alternatives"] = [{"name": f[1], "category": f[2], "method": f[3]} for f in (best[1:] + rest)][:MAX_ALTERNATIVES]

	# Signals that point to different records are told to the user.
	others = sorted({f[1] for f in found if f[1] != best[0][1] and f[2] in AUTO_CATEGORIES})
	if others:
		out["conflicts"].append(f"other rules point to {', '.join(others)}")
	if len(best) > 1:
		out.update(category=AMBIGUOUS, method=best[0][3], proposed=None,
			reason=f"{len(best)} records fit equally well ({', '.join(f[1] for f in best[:4])}): {best[0][4]}. Choose one.")
		out["alternatives"] = [{"name": f[1], "category": f[2], "method": f[3]} for f in found][:MAX_ALTERNATIVES]
		return out
	rank, record, category, method, why = best[0]
	if others and category != EXACT and method != "Customer alias":
		# Two approved rules disagree: the user decides.
		out.update(category=AMBIGUOUS, method=method, proposed=record,
			reason=f"{record}: {why}; {out['conflicts'][0]}. Choose the right one.")
		return out
	out.update(proposed=record, category=category, method=method, auto=category in AUTO_CATEGORIES)
	out["reason"] = f"{record}: {why}." + (f" Note: {'; '.join(out['conflicts'])}." if out["conflicts"] else "")
	if not out["auto"]:
		out["reason"] += " Check it and confirm, or choose another record."
	return out


_INDEXES = {}


def name_index(names):
	"""The index of a list of master record names, kept for the lists last used (names only; no
	customer's aliases or rules are kept here)."""
	key = tuple(names)
	index = _INDEXES.get(key)
	if index is None:
		if len(_INDEXES) >= 8:
			_INDEXES.clear()
		index = _INDEXES[key] = NameIndex(names)
	return index


def match_name(text, names, aliases=None):
	"""A master record (Style, Team, Color, Size) for a text, as linked without the user: an approved
	alias, the same name, or the same name once case, spaces and signs are left out ('S/M' = 's m'; 'SM'
	is not assumed). Returns (name, how) or (None, None); how is "Alias" or "Exact"."""
	if not text:
		return None, None
	result = match_text(text, name_index(names), customer_aliases=aliases)
	if not result["auto"]:
		return None, None
	return result["proposed"], "Alias" if "alias" in result["method"].lower() else "Exact"
