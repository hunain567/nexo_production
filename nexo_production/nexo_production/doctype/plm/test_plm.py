import frappe
from frappe.tests.utils import FrappeTestCase

from nexo_production.nexo_production.doctype.customer_order.test_customer_order import ensure, make_order


def make_fabric(code):
	ensure("UOM", "Kg", uom_name="Kg")
	ensure("Item Group", "_Test Nexo Fabric", item_group_name="_Test Nexo Fabric", parent_item_group="All Item Groups")
	ensure("Item", code, item_code=code, item_name=code, item_group="_Test Nexo Fabric", stock_uom="Kg", is_stock_item=1)


def make_plm(order, **kw):
	make_fabric("_TEST-KNF-41")
	make_fabric("_TEST-KNF-43")
	for part in ("Front", "Back", "Sleeve"):
		ensure("Part", part, part_name=part)
	return frappe.get_doc(
		{
			"doctype": "PLM",
			"customer_order": order.name,
			"style": "HERIPDPLY",
			"parts": [
				{"part_name": "Front", "fabric": "_TEST-KNF-41", "marker": "M-01"},
				{"part_name": "Back", "fabric": "_TEST-KNF-41", "marker": "M-01"},
				{"part_name": "Sleeve", "fabric": "_TEST-KNF-43", "marker": "M-02"},
			],
			**kw,
		}
	)


def set_consumption(plm):
	for m in plm.markers:
		m.consumption = {"M-01": 0.5, "M-02": 0.35}[m.marker]
	return plm


def confirmed_order():
	order = make_order()
	order.status = "Confirmed"
	order.save()
	return order


class TestPLM(FrappeTestCase):
	def test_needs_confirmed_order(self):
		self.assertRaises(frappe.ValidationError, make_plm(make_order()).insert)

	def test_quantities_and_planned_qty(self):
		plm = make_plm(confirmed_order()).insert()
		# HERIPDPLY rows: 26 and 35 -> +5% -> 27 and 37
		self.assertEqual([(q.order_qty, q.planned_qty) for q in plm.quantities], [(26, 27), (35, 37)])
		self.assertEqual((plm.total_order_qty, plm.total_planned_qty), (61, 64))

	def test_markers_built_from_parts(self):
		plm = make_plm(confirmed_order()).insert()
		self.assertEqual({m.marker: (m.parts, m.uom) for m in plm.markers}, {"M-01": ("Front, Back", "Kg"), "M-02": ("Sleeve", "Kg")})

	def test_marker_consumption_kept_on_save(self):
		plm = set_consumption(make_plm(confirmed_order()).insert())
		plm.save()
		self.assertEqual({m.marker: m.consumption for m in plm.markers}, {"M-01": 0.5, "M-02": 0.35})

	def test_marker_with_two_fabrics_rejected(self):
		plm = make_plm(confirmed_order())
		plm.parts[1].fabric = "_TEST-KNF-43"
		self.assertRaises(frappe.ValidationError, plm.insert)

	def test_fabric_required_with_contrast_sleeve(self):
		plm = set_consumption(make_plm(confirmed_order()).insert())
		for row in plm.marker_colors:
			if row.marker == "M-02":
				row.fabric_color = "Navy"
		plm.save()
		need = {(r.fabric, r.part_color): round(r.required_qty, 3) for r in plm.fabric_required}
		# 64 planned pieces, all Deep Royal: body 0.5 kg each, sleeve 0.35 kg each in Navy
		self.assertEqual(need, {("_TEST-KNF-41", "Deep Royal"): 32.0, ("_TEST-KNF-43", "Navy"): 22.4})

	def test_links_back_to_customer_order(self):
		order = confirmed_order()
		plm = make_plm(order).insert()
		order.reload()
		row = next(r for r in order.styles if r.style == "HERIPDPLY")
		self.assertEqual(row.plm, plm.name)
		self.assertRaises(frappe.ValidationError, make_plm(order).insert)

	def test_fabric_calculation_with_yield_and_rate(self):
		plm = set_consumption(make_plm(confirmed_order()).insert())
		plm.parts[0].cutting_yield = 95
		plm.parts[1].cutting_yield = 90
		plm.save()
		calc = {r.fabric: r for r in plm.fabric_calculation}
		# M-01 needs 32 kg; lowest part yield on that fabric is 90% -> 32 / 0.9
		self.assertEqual(calc["_TEST-KNF-41"].yield_percent, 90)
		self.assertAlmostEqual(calc["_TEST-KNF-41"].qty_with_yield, 32 / 0.9)
		calc["_TEST-KNF-41"].rate = 500
		plm.save()
		row = next(r for r in plm.fabric_calculation if r.fabric == "_TEST-KNF-41")
		self.assertEqual(row.rate, 500)
		self.assertAlmostEqual(plm.fabric_cost, 32 / 0.9 * 500)
		self.assertAlmostEqual(plm.cost_per_piece, plm.total_material_cost / 61)

	def test_create_skus(self):
		for op in ("_Test Designing", "_Test Cutting"):
			ensure("Operation", op, name=op)
		plm = set_consumption(make_plm(confirmed_order()).insert())
		plm.parts[0].designing = 1
		plm.set("operations", [{"operation": "_Test Designing"}, {"operation": "_Test Cutting"}])
		plm.save()
		plm.create_skus()
		by_op = {}
		for row in plm.skus:
			by_op.setdefault(row.operation, []).append(row)
		# Designing: only the body fabric (Front is ticked), one garment color.
		# Cutting: one per part, color, team and size: 3 parts x 2 rows.
		self.assertEqual([r.fabric for r in by_op["_Test Designing"]], ["_TEST-KNF-41"])
		self.assertEqual(len(by_op["_Test Cutting"]), 6)
		self.assertEqual({r.part for r in by_op["_Test Cutting"]}, {"Front", "Back", "Sleeve"})
		self.assertEqual(frappe.db.get_value("Item", by_op["_Test Cutting"][0].item, "production_operation"), "_Test Cutting")
		# Running it again reuses the same Items
		items = [r.item for r in plm.skus]
		plm.create_skus()
		self.assertEqual([r.item for r in plm.skus], items)

	def test_create_boms(self):
		for op in ("_Test Cutting", "_Test Stitching"):
			ensure("Operation", op, name=op)
		plm = set_consumption(make_plm(confirmed_order()).insert())
		plm.set("operations", [{"operation": "_Test Cutting"}, {"operation": "_Test Stitching"}])
		plm.save()
		plm.create_skus()
		plm.create_boms()
		self.assertTrue(all(row.bom for row in plm.skus))
		stitched = next(r for r in plm.skus if r.operation == "_Test Stitching")
		bom = frappe.get_doc("BOM", stitched.bom)
		# Stitching takes the three cut panels of its color and size
		self.assertEqual(len(bom.items), 3)
		self.assertEqual((bom.plm, bom.style), (plm.name, plm.style))

	def test_order_revision_updates_plm(self):
		order = confirmed_order()
		plm = make_plm(order).insert()
		order.reload()
		order.items[0].qty = 30
		order.revision_reason = "Customer change"
		order.save()
		plm.reload()
		self.assertEqual(plm.order_revision, 1)
		self.assertEqual(plm.total_order_qty, 65)
		row = next(r for r in order.styles if r.style == "HERIPDPLY")
		self.assertEqual(row.plm_status, "Up to date (Rev 1)")

	def test_one_sales_order_for_the_order(self):
		ensure("Operation", "_Test Stitching", name="_Test Stitching")
		order = confirmed_order()
		order.ship_date = "2099-01-01"
		order.styles[0].rate = 12
		order.save()
		order.items = [r for r in order.items if r.style == "HERIPDPLY"]
		order.revision_reason = "Single style for the test"
		order.save()
		plm = set_consumption(make_plm(order).insert())
		plm.set("operations", [{"operation": "_Test Stitching"}])
		plm.save()
		plm.create_skus()
		order.reload()
		so = frappe.get_doc("Sales Order", order.create_sales_order())
		# Customer's qty, not planned: 26 + 35
		self.assertEqual(sum(i.qty for i in so.items), 61)
		self.assertEqual((so.customer_order, so.po_no), (order.name, order.customer_po_number))
