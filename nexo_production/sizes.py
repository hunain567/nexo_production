"""The natural order of garment sizes, smallest first, for sizes whose Sort Order is not set."""

import re

# letter sizes, smallest first; 2XL and XXL are the same size
LETTERS = ["XXXXS", "XXXS", "XXS", "XS", "S", "M", "L", "XL", "XXL", "XXXL", "XXXXL", "XXXXXL", "XXXXXXL"]
SHORT = {"SM": "S", "SML": "S", "MD": "M", "MED": "M", "LG": "L", "LRG": "L", "SMALL": "S", "MEDIUM": "M", "LARGE": "L"}


def letter_index(text):
	"""XS → 3, 3XL → XXXL's place; None when it is not a letter size."""
	text = SHORT.get(text, text)
	m = re.fullmatch(r"(\d)(XS|XL)", text)  # 2XS, 3XL ...
	if m:
		text = "X" * (int(m.group(1)) - 1) + m.group(2)
	return LETTERS.index(text) if text in LETTERS else None


def size_rank(name):
	"""A Sort Order for a size: youth sizes, then adult letter sizes, then numbered sizes (28, 30 ... or
	ages), each smallest first. Unknown sizes go last."""
	raw = re.sub(r"\s", "", (name or "").upper())
	text = re.sub(r"[\-_.]", "", re.split(r"[/,]", raw)[0])  # S/M counts as S; Y-M as YM
	for prefix, group in (("YOUTH", 1000), ("Y", 1000), ("KIDS", 1000), ("K", 1000), ("ADULT", 2000), ("A", 2000)):
		if text.startswith(prefix) and letter_index(text[len(prefix):]) is not None:
			return group + letter_index(text[len(prefix):]) * 10
	if letter_index(text) is not None:
		return 2000 + letter_index(text) * 10
	m = re.match(r"(\d+(?:\.\d+)?)", raw)  # 4-6 counts as 4
	if m:
		return 5000 + min(int(float(m.group(1)) * 10), 3999)
	return 9000
