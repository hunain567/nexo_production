import json

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt, nowdate

from nexo_production.nexo_production.doctype.cutting_entry.cutting_entry import cutting_plan as plm_sizes

MAX_LAYS = 20


class CuttingPlan(Document):
	"""How one PLM's pieces are cut: lays, each with the pieces of every size in one ply and the number of
	plies. A lay becomes a Cutting Entry, with its bundles, when it is cut. What has to be cut always comes
	from the PLM, so a revised order shows its new quantities here."""

	def validate(self):
		plm = frappe.db.get_value("PLM", self.plm, ["customer_order", "style"], as_dict=True)
		self.customer_order, self.style = plm.customer_order, plm.style
		other = frappe.db.get_value("Cutting Plan", {"plm": self.plm, "name": ("!=", self.name or "")})
		if other:
			frappe.throw(_("Cutting Plan {0} already exists for {1}.").format(other, self.plm))
		self.validate_lays()
		self.set_status()

	def validate_lays(self):
		before = self.get_doc_before_save()
		old = {row.name: row for row in before.lays} if before else {}
		for row in self.lays:
			ratio = read_ratio(row.ratio)
			if self.cutting_type == "Panel":
				row.plies = 1
			if not ratio:
				frappe.throw(_("Lay {0} ({1}): enter the pieces of at least one size, or remove it.").format(row.idx, row.color))
			if cint(row.plies) <= 0:
				frappe.throw(_("Lay {0} ({1}): enter the Plies.").format(row.idx, row.color))
			if self.cutting_type == "Lay" and cint(self.max_plies) and cint(row.plies) > cint(self.max_plies) and not row.cutting_entry:
				frappe.throw(_("Lay {0} ({1}): {2} plies is more than Max Plies {3}.").format(row.idx, row.color, row.plies, self.max_plies))
			row.ratio = json.dumps(ratio)
			row.pieces = sum(ratio.values()) * cint(row.plies)
		# a lay that went to a Cutting Entry stays as it is
		now = {row.name: row for row in self.lays}
		for name, row in old.items():
			if not row.cutting_entry:
				continue
			same = now.get(name)
			if not same or (same.color, same.team or "", cint(same.plies), read_ratio(same.ratio)) != (
				row.color, row.team or "", cint(row.plies), read_ratio(row.ratio)
			):
				frappe.throw(_("Lay {0} is in {1} already. Change the pieces there.").format(row.idx, row.cutting_entry))
			same.cutting_entry = row.cutting_entry

	def set_status(self):
		rows = plm_sizes(self.plm)
		self.planned_qty = sum(cint(r.planned_qty) for r in rows)
		self.cut_qty = sum(cint(r.cut_before) for r in rows)
		if rows and all(cint(r.cut_before) >= cint(r.planned_qty) for r in rows):
			self.status = "Completed"
		elif self.cut_qty:
			self.status = "In Cutting"
		else:
			self.status = "Planned" if self.lays else "Draft"

	@frappe.whitelist()
	def create_cutting_entry(self, lays):
		"""A draft Cutting Entry from the chosen lays, with their bundles filled in."""
		self.check_permission("write")
		names = frappe.parse_json(lays)
		rows = [row for row in self.lays if row.name in names and not row.cutting_entry]
		if not rows:
			frappe.throw(_("These lays have a Cutting Entry already."))
		bundles = []
		for row in rows:
			for size, count in read_ratio(row.ratio).items():
				# a panel lay is all pieces in one stack; a fabric lay is a stack of plies for every piece in the marker
				stacks = [count] if self.cutting_type == "Panel" else [cint(row.plies)] * count
				for stack in stacks:
					for qty in split(stack, cint(self.bundle_size)):
						bundles.append({"color": row.color, "team": row.team, "size": size, "qty": qty})
		entry = frappe.get_doc(
			{
				"doctype": "Cutting Entry",
				"customer_order": self.customer_order,
				"plm": self.plm,
				"style": self.style,
				"posting_date": nowdate(),
				"bundles": bundles,
			}
		).insert()
		for row in rows:
			row.db_set("cutting_entry", entry.name)
		return entry.name


def read_ratio(ratio):
	"""{size: pieces in one ply}, without the sizes left empty."""
	data = frappe.parse_json(ratio) if ratio else {}
	return {size: cint(n) for size, n in (data or {}).items() if cint(n) > 0}


def split(pieces, most):
	"""Even bundles of at most that many pieces: 60 with 25 is 20 + 20 + 20."""
	if pieces <= 0:
		return []
	count = -(-pieces // most) if most > 0 else 1
	return [pieces // count + (1 if i < pieces % count else 0) for i in range(count)]


@frappe.whitelist()
def get_data(plm, cutting_plan=None):
	"""What the plan shows beside its lays: the sizes to cut, the fabric per piece, and which Cutting
	Entries of its lays are submitted."""
	doc = frappe.get_doc("PLM", plm)
	doc.check_permission("read")
	entries = frappe.get_all("Cutting Plan Lay", filters={"parent": cutting_plan or "", "cutting_entry": ["is", "set"]}, pluck="cutting_entry")
	colors = doc.marker_color_map()
	fabrics = []
	for m in doc.markers:
		for color, team in dict.fromkeys((q.color, q.team or "") for q in doc.quantities):
			fabrics.append(
				{
					"fabric": m.fabric,
					"fabric_name": m.fabric_name or m.fabric,
					"fabric_color": colors.get((color, team, m.marker)) or colors.get((color, "", m.marker)) or color,
					"color": color,
					"team": team,
					"per_piece": flt(m.consumption),
					"uom": m.uom,
				}
			)
	return {
		"sizes": plm_sizes(plm),
		"fabrics": fabrics,
		"entries": dict(
			frappe.get_all("Cutting Entry", filters={"name": ["in", entries or [""]]}, fields=["name", "docstatus"], as_list=True)
		),
	}


@frappe.whitelist()
def suggest_lays(plm, cutting_type="Lay", max_plies=50, max_pieces=10, drafts=None):
	"""Lays for what is left to cut. drafts: {"color|team|size" as a JSON list: pieces} already in draft Cutting Entries."""
	drafts = frappe.parse_json(drafts) if drafts else {}
	groups = {}
	for r in plm_sizes(plm):
		team = r.team or ""
		left = cint(r.planned_qty) - cint(r.cut_before) - cint(drafts.get(json.dumps([r.color, team, r.size], separators=(",", ":"), ensure_ascii=False)))
		if left > 0:
			groups.setdefault((r.color, team), {})[r.size] = left
	lays = []
	for (color, team), left in groups.items():
		if cutting_type == "Panel":
			found = [(1, left)]
		else:
			found = fit_lays(left, max(cint(max_plies), 1), max(cint(max_pieces), 1))
		for plies, ratio in found:
			lays.append({"color": color, "team": team or None, "plies": plies, "ratio": json.dumps(ratio)})
	return lays


def fit_lays(left, max_plies, max_pieces):
	"""Few lays that cut the pieces exactly. Each time the lay that cuts the most pieces without going over any
	size is taken; of two that cut the same, the one with fewer garments in its marker."""
	left = dict(left)
	lays = []
	while any(left.values()) and len(lays) < MAX_LAYS:
		best = None
		for plies in range(1, min(max_plies, max(left.values())) + 1):
			ratio, room = {}, max_pieces
			for size, qty in sorted(left.items(), key=lambda x: -x[1]):
				n = min(qty // plies, room)
				if n:
					ratio[size] = n
					room -= n
			pieces = plies * sum(ratio.values())
			score = (pieces, plies)
			if ratio and (best is None or score > best[0]):
				best = (score, plies, ratio)
		_score, plies, ratio = best
		for size, n in ratio.items():
			left[size] -= n * plies
		# sizes in the order they came
		lays.append((plies, {size: ratio[size] for size in left if size in ratio}))
	return lays


def guess_type(plm):
	"""Panel when the fabric is heat transferred (sublimation) before Cutting."""
	names = [op.operation.lower() for op, stage in zip(plm.operations, plm.sku_stages()) if stage == "fabric"]
	return "Panel" if any("heat transfer" in n or "sublimation" in n for n in names) else "Lay"


@frappe.whitelist()
def make_cutting_plan(plm):
	"""The PLM's Cutting Plan: the one it has, or a new one with lays suggested."""
	existing = frappe.db.get_value("Cutting Plan", {"plm": plm})
	if existing:
		return existing
	plm = frappe.get_doc("PLM", plm)
	plm.check_permission("read")
	doc = frappe.new_doc("Cutting Plan")
	doc.update({"customer_order": plm.customer_order, "plm": plm.name, "cutting_type": guess_type(plm)})
	for lay in suggest_lays(plm.name, doc.cutting_type, doc.max_plies, doc.max_pieces):
		doc.append("lays", lay)
	return doc.insert().name


@frappe.whitelist()
def make_for_order(customer_order):
	"""A Cutting Plan for every PLM of the order."""
	plms = frappe.get_all("PLM", filters={"customer_order": customer_order}, pluck="name", order_by="creation asc")
	if not plms:
		frappe.throw(_("Make the PLMs first."))
	return [make_cutting_plan(plm) for plm in plms]


def update_from_entry(entry, unlink=False):
	"""Called by the Cutting Entry: when it is cancelled or deleted its lays are free again."""
	if unlink:
		for name in frappe.get_all("Cutting Plan Lay", filters={"cutting_entry": entry.name}, pluck="name"):
			frappe.db.set_value("Cutting Plan Lay", name, "cutting_entry", None)
	name = frappe.db.get_value("Cutting Plan", {"plm": entry.plm})
	if name:
		plan = frappe.get_doc("Cutting Plan", name)
		plan.set_status()
		plan.db_set({"status": plan.status, "planned_qty": plan.planned_qty, "cut_qty": plan.cut_qty})
