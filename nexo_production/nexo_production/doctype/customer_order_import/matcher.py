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


def match_name(text, names, aliases=None):
	"""A master record (Style, Team, Color, Size) for a text: alias, exact, or the same after ignoring case,
	spaces and signs ('S/M' = 's m' = 'SM' is not assumed). Returns (name, how) or (None, None)."""
	if not text:
		return None, None
	key = normalize(text)
	if aliases and key in aliases and aliases[key] in names:
		return aliases[key], "Alias"
	if text in names:
		return text, "Exact"
	lowered = {n.lower(): n for n in names}
	if text.lower() in lowered:
		return lowered[text.lower()], "Exact"
	normalized = {}
	for n in names:
		normalized.setdefault(normalize(n), []).append(n)
	same = normalized.get(key) or []
	if len(same) == 1:
		return same[0], "Exact"
	return None, None
