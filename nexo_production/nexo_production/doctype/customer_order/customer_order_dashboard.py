from frappe import _


def get_data():
	return {
		"fieldname": "customer_order",
		"transactions": [
			{"label": _("Planning"), "items": ["PLM"]},
			{"label": _("Sales"), "items": ["Sales Order"]},
			{"label": _("Production"), "items": ["Production Plan", "Work Order", "Master Production Tool", "Cutting Plan", "Cutting Entry", "Bundle"]},
			{"label": _("Purchase and Stock"), "items": ["Purchase Order", "Stock Entry"]},
		],
	}
