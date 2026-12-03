import frappe

CHILD_TABLES = ["parts", "markers", "marker_colors", "accessories", "packing_items"]
STANDARD_KEYS = {
    "name", "owner", "creation", "modified", "modified_by", "docstatus",
    "idx", "parent", "parentfield", "parenttype", "doctype",
}


@frappe.whitelist()
def get_style_data(style):
    """Return route and production child rows saved on a Style, ready to load into a PLM."""
    doc = frappe.get_doc("Style", style)
    doc.check_permission("read")

    data = {"route": doc.route}
    for table in CHILD_TABLES:
        data[table] = [
            {k: v for k, v in row.as_dict().items() if k not in STANDARD_KEYS and v is not None}
            for row in doc.get(table)
        ]
    return data
