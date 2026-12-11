import frappe
from frappe import _
from frappe.utils import cstr

CHILD_TABLES = ["parts", "markers", "marker_colors", "accessories", "packing_items"]
# what a Customer wants on every style
CUSTOMER_TABLES = ["accessories", "packing_items"]
STANDARD_KEYS = {
    "name", "owner", "creation", "modified", "modified_by", "docstatus",
    "idx", "parent", "parentfield", "parenttype", "doctype",
}


def rows_of(doc, table, skip=()):
    """The rows of a table as plain values, ready to be added to another document."""
    return [
        {k: v for k, v in row.as_dict().items() if k not in STANDARD_KEYS and k not in skip and v is not None and not k.startswith("__")}
        for row in doc.get(table)
    ]


@frappe.whitelist()
def get_style_data(style):
    """Route and production child rows saved on a Style, with the customer's own accessories and packing,
    ready to load into a PLM."""
    doc = frappe.get_doc("Style", style)
    doc.check_permission("read")

    data = {"route": doc.route}
    for table in CHILD_TABLES:
        data[table] = rows_of(doc, table)
    add_customer_rows(data, doc.customer)
    return data


def add_customer_rows(data, customer):
    """The customer's accessories and packing that the style does not have yet."""
    if not customer or not frappe.db.exists("Customer Accessories", customer):
        return
    doc = frappe.get_doc("Customer Accessories", customer)
    for table in CUSTOMER_TABLES:
        have = {(r.get("item"), r.get("size") or "") for r in data[table]}
        items = {item for item, _size in have}
        for row in rows_of(doc, table, skip=("required_qty",)):
            # a style that has the item in sizes of its own keeps it that way
            if row.get("item") not in items:
                data[table].append(row)


@frappe.whitelist()
def save_customer_accessories(plm, accessories, packing_items):
    """Adds the chosen accessories and packing rows of a PLM to the ones this customer gets on every style."""
    source = frappe.get_doc("PLM", plm)
    source.check_permission("read")
    if frappe.db.exists("Customer Accessories", source.customer):
        doc = frappe.get_doc("Customer Accessories", source.customer)
        doc.check_permission("write")
    else:
        doc = frappe.new_doc("Customer Accessories")
        doc.customer = source.customer
    for table, chosen in ((CUSTOMER_TABLES[0], accessories), (CUSTOMER_TABLES[1], packing_items)):
        chosen = set(frappe.parse_json(chosen))
        keep = [row for row in doc.get(table) if row.item not in chosen]
        doc.set(table, keep)
        for row in rows_of(source, table, skip=("required_qty", "team")):
            if row.get("item") in chosen:
                doc.append(table, row)
    doc.save()
    return doc.name


@frappe.whitelist()
def save_to_style(plm):
    """Takes what was entered in a PLM back to its Style, so the next order of the style starts with it."""
    source = frappe.get_doc("PLM", plm)
    source.check_permission("read")
    style = frappe.get_doc("Style", source.style)
    style.check_permission("write")
    copy_to_style(source, style)
    style.save()
    return style.name


def copy_to_style(plm, style):
    style.route = plm.route or style.route
    for table in ("parts", "markers", "accessories", "packing_items"):
        style.set(table, [])
        for row in rows_of(plm, table, skip=("required_qty",)):
            style.append(table, row)
    # colors of other orders stay, the ones of this order are taken from it
    key = lambda r: (r.get("garment_color"), cstr(r.get("team")), r.get("marker"))
    rows = rows_of(plm, "marker_colors")
    mine = {key(r) for r in rows}
    markers = {m.marker for m in style.markers}
    others = [r for r in rows_of(style, "marker_colors") if key(r) not in mine and r.get("marker") in markers]
    style.set("marker_colors", [])
    for row in others + rows:
        style.append("marker_colors", row)

