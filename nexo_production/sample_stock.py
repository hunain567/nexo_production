"""Sample stock for a second company, Nexolite: fabrics, accessories and packing material with about four months
of receipts and issues, so the Stock Dashboard has real-looking data.
	bench --site spry.local execute nexo_production.sample_stock.make
	bench --site spry.local execute nexo_production.sample_stock.remove
Everything made is listed in a hidden default, so remove() takes out exactly that (the company itself is kept;
delete it from the Company form if it is not wanted).
"""

import json
import random
from datetime import time

import frappe
from frappe.utils import add_days, getdate, nowdate

COMPANY = "Nexolite"
RECORDS_KEY = "nexo_sample_stock_records"

# store, item group
STORES = (
	("Fabric Store", "Fabric"),
	("Accessories Store", "Accessories"),
	("Packing Store", "Packing Material"),
)

# code, name, group, uom, rate, opening qty, issue per day (avg), reorder level (0 = none), still moving
ITEMS = (
	("FAB-INT180-WHT", "Interlock 180 GSM Polyester White", "Fabric", "Kg", 1450, 1200, 38, 0, True),
	("FAB-INT180-BLK", "Interlock 180 GSM Polyester Black", "Fabric", "Kg", 1520, 650, 18, 0, True),
	("FAB-MESH140-WHT", "Bird Eye Mesh 140 GSM White", "Fabric", "Kg", 1380, 900, 26, 0, True),
	("FAB-DRY160-WHT", "Dry Fit Micro Polyester 160 GSM White", "Fabric", "Kg", 1600, 1000, 30, 0, True),
	("FAB-DRY160-NVY", "Dry Fit Micro Polyester 160 GSM Navy", "Fabric", "Kg", 1680, 420, 11, 0, True),
	("FAB-PIQ200-WHT", "Polo Pique 200 GSM White", "Fabric", "Kg", 1550, 380, 9, 0, True),
	("FAB-FLC280-BLK", "Polyester Fleece 280 GSM Black", "Fabric", "Kg", 1850, 300, 6, 0, True),
	("FAB-SPX220-WHT", "Poly Spandex 220 GSM White", "Fabric", "Kg", 2100, 260, 0, 0, False),
	("FAB-RIB1X1-WHT", "Rib 1x1 Polyester White", "Fabric", "Kg", 1300, 140, 3, 0, True),
	("FAB-RIB1X1-NVY", "Rib 1x1 Polyester Navy", "Fabric", "Kg", 1350, 90, 2, 0, True),
	("ACC-ZIP5-BLK", "YKK Nylon Zip #5 Black 20 cm", "Accessories", "Nos", 38, 6000, 140, 1500, True),
	("ACC-ZIP5-NVY", "YKK Nylon Zip #5 Navy 20 cm", "Accessories", "Nos", 38, 2500, 70, 800, True),
	("ACC-ZIPOE60-BLK", "Open End Zip 60 cm Black", "Accessories", "Nos", 95, 1200, 28, 300, True),
	("ACC-THR120-WHT", "Polyester Thread Tex 27 White 5000 m", "Accessories", "Cone", 210, 400, 9, 120, True),
	("ACC-THR120-BLK", "Polyester Thread Tex 27 Black 5000 m", "Accessories", "Cone", 210, 260, 7, 80, True),
	("ACC-THR120-NVY", "Polyester Thread Tex 27 Navy 5000 m", "Accessories", "Cone", 210, 120, 4, 60, True),
	("ACC-ELS30-WHT", "Knitted Elastic 30 mm White", "Accessories", "Meter", 22, 5000, 110, 1500, True),
	("ACC-CORD10-WHT", "Flat Drawcord 10 mm White", "Accessories", "Meter", 14, 3000, 60, 800, True),
	("ACC-SNAP12-BLK", "Snap Button 12 mm Black", "Accessories", "Nos", 6, 5200, 0, 0, False),
	("ACC-VELCRO25-BLK", "Hook and Loop Tape 25 mm Black", "Accessories", "Meter", 35, 800, 0, 0, False),
	("ACC-LBL-MAIN", "Woven Main Label", "Accessories", "Nos", 4.5, 12000, 260, 3000, True),
	("ACC-LBL-CARE", "Satin Wash Care Label", "Accessories", "Nos", 1.8, 12000, 260, 3000, True),
	("ACC-LBL-SIZE", "Woven Size Label", "Accessories", "Nos", 1.2, 15000, 260, 3000, True),
	("ACC-HT-LOGO", "Heat Transfer Logo TPU 6 cm", "Accessories", "Nos", 18, 4000, 120, 1000, True),
	("PKG-POLY1216", "Poly Bag 12x16 with Flap and Warning Print", "Packing Material", "Nos", 3.5, 9000, 230, 2500, True),
	("PKG-CTN5PLY", "Export Carton 5 Ply 60x40x40 cm", "Packing Material", "Nos", 420, 450, 10, 120, True),
	("PKG-HANGTAG", "Hang Tag with Seal String", "Packing Material", "Nos", 6, 8000, 230, 2500, True),
	("PKG-TISSUE", "Tissue Paper Sheet 50x70 cm", "Packing Material", "Nos", 2, 6000, 120, 1500, True),
	("PKG-TAPE48", "Packing Tape 48 mm Brown", "Packing Material", "Roll", 120, 150, 4, 40, True),
	("PKG-SILICA2G", "Silica Gel Sachet 2 g", "Packing Material", "Nos", 0.8, 10000, 230, 2000, True),
)

# fictional suppliers, used in the receipt remarks
SUPPLIERS = {
	"Fabric": ("Faisalabad Knit Fabrics", "Al Rehman Knitting Mills", "Crescent Dyeing and Knitting"),
	"Accessories": ("Sialkot Trims House", "Zipper World Lahore", "Label Craft Karachi"),
	"Packing Material": ("Lahore Packaging Industries", "Punjab Carton Mills"),
}
DAYS = 120


def make():
	if frappe.db.get_default(RECORDS_KEY):
		print("Sample stock is already there. Run nexo_production.sample_stock.remove first to make it again.")
		return
	random.seed(7)
	made = {"Stock Entry": [], "Item": [], "Warehouse": [], "Item Group": [], "UOM": [], "Company": []}
	company = make_company(made)
	abbr = frappe.get_cached_value("Company", company, "abbr")
	today = getdate(nowdate())
	start = first_open_date(company, add_days(today, -DAYS))
	stores = {group: make_store(f"{name} - {abbr}", name, company, made) for name, group in STORES}
	for group in {g for _n, g in STORES}:
		make_item_group(group, made)
	for uom in {i[3] for i in ITEMS}:
		make_uom(uom, made)
	items = [make_item(row, company, stores, made) for row in ITEMS]
	items = [i for i in items if i]
	frappe.db.commit()

	events = plan_movements(items, start, today)
	for n, (day, kind, group, lines) in enumerate(events, start=1):
		made["Stock Entry"].append(post_entry(company, day, kind, group, lines, stores))
		if n % 10 == 0:
			frappe.db.commit()
			print(f"  {n} of {len(events)} stock entries posted")
	frappe.db.set_default(RECORDS_KEY, json.dumps(made))
	frappe.db.commit()
	print(f"Done: company {company}, {len(items)} items, {len(made['Stock Entry'])} stock entries.")
	print("Open /app/stock-dashboard and pick Company = Nexolite.")


def make_company(made):
	if frappe.db.exists("Company", COMPANY):
		return COMPANY
	template = frappe.get_all("Company", fields=["country", "default_currency"], limit=1)
	country = template[0].country if template else "Pakistan"
	currency = template[0].default_currency if template else "PKR"
	abbr = next(a for a in ("NL", "NXL", "NXLT", "NLT") if not frappe.db.exists("Company", {"abbr": a}))
	frappe.get_doc(
		{
			"doctype": "Company",
			"company_name": COMPANY,
			"abbr": abbr,
			"country": country,
			"default_currency": currency,
			"create_chart_of_accounts_based_on": "Standard Template",
			"chart_of_accounts": "Standard",
		}
	).insert(ignore_permissions=True)
	made["Company"].append(COMPANY)
	frappe.db.commit()
	print(f"Company {COMPANY} ({abbr}) made.")
	return COMPANY


def first_open_date(company, wanted):
	"""The earliest date from `wanted` on that has a Fiscal Year for this company; adds the company to
	fiscal years that are limited to other companies."""
	from erpnext.accounts.utils import get_fiscal_year

	for fy in frappe.get_all(
		"Fiscal Year", filters={"disabled": 0, "year_end_date": [">=", wanted]}, pluck="name"
	):
		doc = frappe.get_doc("Fiscal Year", fy)
		if doc.companies and company not in [c.company for c in doc.companies]:
			doc.append("companies", {"company": company})
			doc.save(ignore_permissions=True)
	day = getdate(wanted)
	while day <= getdate(nowdate()):
		try:
			get_fiscal_year(day, company=company)
			return day
		except Exception:
			day = add_days(day, 1)
	frappe.throw(f"No Fiscal Year covers today for {company}. Make one first (Accounting > Fiscal Year).")


def make_store(name, label, company, made):
	if frappe.db.exists("Warehouse", name):
		return name
	parent = frappe.db.get_value("Warehouse", {"company": company, "is_group": 1}, "name", order_by="lft asc")
	doc = frappe.get_doc(
		{"doctype": "Warehouse", "warehouse_name": label, "company": company, "parent_warehouse": parent}
	).insert(ignore_permissions=True)
	made["Warehouse"].append(doc.name)
	return doc.name


def make_item_group(name, made):
	if frappe.db.exists("Item Group", name):
		return
	root = "All Item Groups" if frappe.db.exists("Item Group", "All Item Groups") else frappe.db.get_value(
		"Item Group", {"is_group": 1}, "name", order_by="lft asc"
	)
	frappe.get_doc({"doctype": "Item Group", "item_group_name": name, "parent_item_group": root}).insert(ignore_permissions=True)
	made["Item Group"].append(name)


def make_uom(name, made):
	if frappe.db.exists("UOM", name):
		return
	frappe.get_doc({"doctype": "UOM", "uom_name": name, "must_be_whole_number": 1 if name in ("Cone", "Roll") else 0}).insert(
		ignore_permissions=True
	)
	made["UOM"].append(name)


def make_item(row, company, stores, made):
	code, name, group, uom, rate, opening, per_day, reorder, moving = row
	if frappe.db.exists("Item", code):
		print(f"  Item {code} already exists, left as it is.")
		return None
	doc = frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": code,
			"item_name": name,
			"description": name,
			"item_group": group,
			"stock_uom": uom,
			"is_stock_item": 1,
			"include_item_in_manufacturing": 1,
			"valuation_rate": rate,
			"item_defaults": [{"company": company, "default_warehouse": stores[group]}],
		}
	)
	if reorder:
		doc.append(
			"reorder_levels",
			{
				"warehouse": stores[group],
				"warehouse_reorder_level": reorder,
				"warehouse_reorder_qty": reorder * 3,
				"material_request_type": "Purchase",
			},
		)
	doc.insert(ignore_permissions=True)
	made["Item"].append(doc.name)
	return frappe._dict(code=doc.name, group=group, uom=uom, rate=rate, opening=opening, per_day=per_day, reorder=reorder, moving=moving)


def plan_movements(items, start, today):
	"""Opening stock on the first day, then issues to production most working days and a fresh lot from
	the supplier when an item runs low. A few items end below their reorder level, one runs out, and the
	items that stopped moving keep only their opening stock (dead stock)."""
	whole = {"Nos", "Cone", "Roll"}
	stock = {i.code: 0.0 for i in items}
	events = [(start, "Receipt", group, [(i, i.opening, i.rate) for i in items if i.group == group]) for _n, group in STORES]
	for i in items:
		stock[i.code] = i.opening
	# items that end low on purpose: no refill in the last weeks
	run_out = {"ACC-THR120-NVY"}
	end_low = {"ACC-ZIP5-NVY", "PKG-CTN5PLY", "ACC-LBL-CARE"}
	day = add_days(start, 2)
	while day < today:  # nothing today, so no entry is after the current time
		if day.weekday() != 6:
			for _n, group in STORES:
				if random.random() > 0.45:
					continue
				lines = []
				for i in items:
					if i.group != group or not i.moving or random.random() < 0.35:
						continue
					qty = i.per_day * random.uniform(2.6, 5.8)
					qty = round(qty) if i.uom in whole else round(qty, 1)
					qty = min(qty, stock[i.code])
					if qty > 0:
						lines.append((i, qty, None))
						stock[i.code] -= qty
				if lines:
					events.append((day, "Issue", group, lines))
				refill = []
				for i in items:
					if i.group != group or not i.moving:
						continue
					late = (today - day).days < 24
					if i.code in run_out and (today - day).days < 40:
						continue
					if i.code in end_low and late:
						continue
					low = max(i.reorder, i.per_day * 8)
					if stock[i.code] < low:
						lot = max(i.opening * random.uniform(0.6, 1.0), i.per_day * 25)
						lot = round(lot / 10) * 10 if i.uom in whole else round(lot)
						price = round(i.rate * random.uniform(0.97, 1.06), 2)
						refill.append((i, lot, price))
						stock[i.code] += lot
				if refill:
					events.append((day, "Receipt", group, refill))
		day = add_days(day, 1)
	# a last big issue so these really end out of stock / below their reorder level
	last_day = add_days(today, -2 if today.weekday() == 0 else -1)
	for i in items:
		if i.code in run_out or i.code in end_low:
			target = 0 if i.code in run_out else round(i.reorder * 0.6)
			qty = stock[i.code] - target
			qty = round(qty) if i.uom in whole else round(qty, 1)
			if qty > 0:
				events.append((last_day, "Issue", i.group, [(i, qty, None)]))
				stock[i.code] -= qty
	events.sort(key=lambda e: (e[0], 0 if e[1] == "Receipt" else 1))
	return events


def post_entry(company, day, kind, group, lines, stores):
	store = stores[group]
	receipt = kind == "Receipt"
	hour = random.randint(9, 11) if receipt else random.randint(12, 17)
	doc = frappe.get_doc(
		{
			"doctype": "Stock Entry",
			"stock_entry_type": "Material Receipt" if receipt else "Material Issue",
			"company": company,
			"set_posting_time": 1,
			"posting_date": day,
			"posting_time": time(hour, random.randint(0, 59)),
			"remarks": (
				f"Received from {random.choice(SUPPLIERS[group])}, DC # {random.randint(1100, 9800)}"
				if receipt
				else f"Issued to production, requisition # {random.randint(300, 999)}"
			),
			"items": [
				{
					"item_code": i.code,
					"qty": qty,
					"uom": i.uom,
					"conversion_factor": 1,
					("t_warehouse" if receipt else "s_warehouse"): store,
					**({"basic_rate": rate, "allow_zero_valuation_rate": 0} if receipt else {}),
				}
				for i, qty, rate in lines
			],
		}
	)
	doc.insert(ignore_permissions=True)
	doc.submit()
	return doc.name


def remove():
	made = json.loads(frappe.db.get_default(RECORDS_KEY) or "{}")
	entries = made.get("Stock Entry", [])
	for name in reversed(entries):
		if frappe.db.get_value("Stock Entry", name, "docstatus") == 1:
			frappe.get_doc("Stock Entry", name).cancel()
		if frappe.db.exists("Stock Entry", name):
			frappe.delete_doc("Stock Entry", name, force=True, ignore_permissions=True)
	frappe.db.commit()
	for name in frappe.get_all("Warehouse Layout", filters={"warehouse": ["in", made.get("Warehouse") or [""]]}, pluck="name"):
		frappe.delete_doc("Warehouse Layout", name, ignore_permissions=True)
	for doctype in ("Item", "Warehouse", "Item Group", "UOM"):
		for name in reversed(made.get(doctype, [])):
			if not frappe.db.exists(doctype, name):
				continue
			try:
				frappe.delete_doc(doctype, name, ignore_permissions=True)
			except Exception:
				frappe.db.rollback()
				print(f"Kept {doctype} {name}: it is used somewhere else.")
	frappe.db.set_default(RECORDS_KEY, "")
	frappe.db.commit()
	print(f"Removed {len(entries)} stock entries and {len(made.get('Item', []))} items.")
	if made.get("Company"):
		print(f"Company {COMPANY} is kept. Delete it from its Company form if you don't want it.")
