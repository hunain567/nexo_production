"""Customer Styles: the style book. Every style customers have given us in Customer Orders, per customer,
with its picture, how many orders it came in (New = one order, Repeat = more than one) and when."""

import frappe
from frappe.utils import flt


@frappe.whitelist()
def get_data(customer=None, status="All", search=None):
	conditions = ["co.status != 'Cancelled'"]
	values = {}
	if customer:
		conditions.append("co.customer = %(customer)s")
		values["customer"] = customer
	if search:
		conditions.append("(cos.style like %(search)s or st.style_name like %(search)s or co.customer_po_number like %(search)s)")
		values["search"] = f"%{search}%"

	rows = frappe.db.sql(
		f"""select co.customer, co.customer_name, cos.style, st.style_name, st.image, st.dress_category, st.gender,
			co.name as customer_order, co.customer_po_number as po, co.order_date, cos.total_qty as qty
		from `tabCustomer Order Style` cos
		join `tabCustomer Order` co on co.name = cos.parent and cos.parenttype = 'Customer Order'
		left join `tabStyle` st on st.name = cos.style
		where {" and ".join(conditions)}
		order by co.order_date asc""",
		values,
		as_dict=True,
	)

	styles = {}
	for r in rows:
		s = styles.setdefault(
			(r.customer, r.style),
			{
				"customer": r.customer,
				"customer_name": r.customer_name or r.customer,
				"style": r.style,
				"style_name": r.style_name,
				"image": r.image,
				"dress_category": r.dress_category,
				"gender": r.gender,
				"qty": 0,
				"orders": [],
			},
		)
		s["qty"] += flt(r.qty)
		s["orders"].append({"name": r.customer_order, "po": r.po, "date": str(r.order_date or "")})

	out = []
	for s in styles.values():
		s["times"] = len({o["name"] for o in s["orders"]})
		s["status"] = "Repeat" if s["times"] > 1 else "New"
		s["first_order"] = s["orders"][0]["date"]
		s["last_order"] = s["orders"][-1]["date"]
		if status in ("New", "Repeat") and s["status"] != status:
			continue
		out.append(s)
	out.sort(key=lambda s: (s["customer_name"], s["style"]))
	return {"styles": out}
