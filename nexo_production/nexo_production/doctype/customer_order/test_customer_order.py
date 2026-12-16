import frappe
from frappe.tests.utils import FrappeTestCase


def ensure(doctype, name, **fields):
	if not frappe.db.exists(doctype, name):
		frappe.get_doc({"doctype": doctype, **fields}).insert()


def make_order(**kw):
	ensure("Customer", "_Test Nexo Customer", customer_name="_Test Nexo Customer", customer_type="Company")
	ensure("Dress Category", "Shirt", category_name="Shirt")
	ensure("Style", "HERIPDPLY", style_code="HERIPDPLY", dress_category="Shirt")
	ensure("Style", "303HAP0", style_code="303HAP0", dress_category="Shirt")
	ensure("Color", "Deep Royal", __newname="Deep Royal", color="#1F3A93")
	ensure("Color", "Navy", __newname="Navy", color="#000080")
	for i, size in enumerate(("1X", "2X")):
		ensure("Size", size, size_name=size, sort_order=i)
	doc = frappe.get_doc(
		{
			"doctype": "Customer Order",
			"customer": "_Test Nexo Customer",
			"customer_po_number": "E31469-A",
			"order_category": "Bulk",
			"items": [
				{"style": "HERIPDPLY", "colorway": "A", "color": "Deep Royal", "size": "1X", "qty": 26},
				{"style": "HERIPDPLY", "colorway": "A", "color": "Deep Royal", "size": "2X", "qty": 35},
				{"style": "303HAP0", "colorway": "A", "color": "Navy", "size": "1X", "qty": 10},
			],
			**kw,
		}
	)
	return doc.insert()


class TestCustomerOrder(FrappeTestCase):
	def test_styles_and_totals(self):
		order = make_order()
		self.assertEqual(order.order_qty, 71)
		self.assertEqual({r.style: r.total_qty for r in order.styles}, {"HERIPDPLY": 61, "303HAP0": 10})

	def test_rate_kept_when_rows_change(self):
		order = make_order()
		order.styles[0].rate = 5
		order.save()
		order.items[0].qty = 30
		order.save()
		row = next(r for r in order.styles if r.style == "HERIPDPLY")
		self.assertEqual((row.rate, row.total_qty, row.amount), (5, 65, 325))
		self.assertEqual(order.total_amount, 325)

	def test_duplicate_row_rejected(self):
		order = make_order()
		order.append("items", {"style": "HERIPDPLY", "colorway": "A", "color": "Deep Royal", "size": "1X", "qty": 1})
		self.assertRaises(frappe.ValidationError, order.save)

	def test_zero_qty_rejected(self):
		order = make_order()
		order.items[0].qty = 0
		self.assertRaises(frappe.ValidationError, order.save)

	def test_ship_date_before_order_date_rejected(self):
		self.assertRaises(
			frappe.ValidationError, make_order, order_date="2026-02-16", ship_date="2026-02-01"
		)

	def test_status_flow_and_history(self):
		order = make_order()
		order.status = "Shipped"
		self.assertRaises(frappe.ValidationError, order.save)
		order.reload()
		order.status = "Confirmed"
		order.save()
		self.assertEqual([r.status for r in order.status_log], ["Draft", "Confirmed"])

	def test_revision_needs_reason_and_is_logged(self):
		order = make_order()
		order.status = "Confirmed"
		order.save()
		order.items[0].qty = 30
		self.assertRaises(frappe.ValidationError, order.save)
		order.revision_reason = "Customer added 4 pcs"
		order.save()
		self.assertEqual(order.revision, 1)
		self.assertEqual(order.revisions[0].changes, "HERIPDPLY Deep Royal 1X: 26 -> 30")
		self.assertFalse(order.revision_reason)
