import frappe

from nexo_production.sizes import size_rank


def execute():
	"""Every size gets its natural place, smallest first: youth sizes, then XS, S, M, L, XL..., then numbered
	sizes. Sizes it does not know keep their old order among themselves, after the others."""
	sizes = frappe.get_all("Size", fields=["name", "size_name", "sort_order"], order_by="sort_order asc, name asc")
	unknown = 0
	for s in sizes:
		rank = size_rank(s.size_name or s.name)
		if rank == 9000:
			rank += unknown
			unknown += 1
		frappe.db.set_value("Size", s.name, "sort_order", rank, update_modified=False)
