import frappe
from frappe import _
from frappe.model.document import Document

from nexo_production.nexo_production.doctype.plm.plm import PLM


class Style(Document):
	def validate(self):
		# same letter for teams whose parts have the same colors, as on the PLM
		PLM.set_color_combinations(self)

	@frappe.whitelist()
	def load_markers(self):
		"""Build the Markers from the Parts as the PLM does, keeping the consumption entered; the Marker Colors
		follow the new markers, keeping the colors entered for each garment color and team."""
		PLM.validate_parts(self)
		PLM.set_markers(self)
		self.set_marker_colors()

	def set_marker_colors(self):
		colors = {(r.garment_color, r.team or "", r.marker): r for r in self.marker_colors}
		combos = list(dict.fromkeys((r.garment_color, r.team or "") for r in self.marker_colors))
		self.set("marker_colors", [])
		for garment_color, team in combos:
			for m in self.markers:
				old = colors.get((garment_color, team, m.marker))
				self.append(
					"marker_colors",
					{
						"garment_color": garment_color,
						"team": team or None,
						"colorway": old.colorway if old else None,
						"marker": m.marker,
						"fabric": m.fabric,
						"fabric_color": (old.fabric_color if old else None) or garment_color,
					},
				)


@frappe.whitelist()
def create_style(style_code, customer, dress_category=None, style_name=None, gender=None, image=None, copy_from=None):
	"""Make a Style from the Add Style window of the Customer Order. With Copy From, the parts, markers,
	accessories, packing and route of that style are taken over. Returns the name of the Style."""
	style_code = (style_code or "").strip()
	if not style_code:
		frappe.throw(_("Enter the Style Code."))
	if frappe.db.exists("Style", style_code):
		frappe.throw(_("Style {0} already exists.").format(style_code))
	if copy_from:
		source = frappe.get_doc("Style", copy_from)
		source.check_permission("read")
		doc = frappe.copy_doc(source)
	else:
		doc = frappe.new_doc("Style")
	doc.update(
		{
			"style_code": style_code,
			"style_name": style_name,
			"customer": customer,
			"dress_category": dress_category,
			"gender": gender,
			"image": image,
			"disabled": 0,
		}
	)
	doc.insert()
	return doc.name
