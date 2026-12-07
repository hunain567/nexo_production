"""The learning layer of the Customer Order Import (Self-Learning Foundation, Phase 1).

It sits beside reading (extractor.py), matching (matcher.py) and generation (generation.py) and changes none
of them. It does four things:

1. Records every meaningful decision as a Customer Order Import Learning Event: who, when, on which import
   and customer, what the file said, what the system suggested and what the user chose. Events are written
   on the server only, are never changed, and the same action retried does not make a second event (each
   event has a key made from what it is about; the key is unique in the database).
2. Keeps the reusable knowledge where it already lives, and records where each piece came from:
   - Style, Team, Color, Size, Item and Customer mappings: Customer Order Import Alias, one customer's
     apart from the general ones (no customer). An alias is approved only by a user's explicit decision.
   - Column mappings, the worksheets to leave out and the date order: Customer Order Import Template, one
     per customer.
3. Answers the matching with the approved mappings of this customer and the general ones, never another
   customer's (approved_mappings), and counts how often each alias was used.
4. Lets a manager inspect, disable, enable and correct a mapping (Import Learning page); every change is an
   event and a new version of the alias, and nothing is overwritten.

Learning rules:
- Approved for Learning: the user confirmed a match, chose another record, linked a text in Fix Missing,
  chose an Item, confirmed a column mapping, the sheets to leave out or a date order.
- Not Approved: a rejected match, a line left unmatched, suggestions accepted in bulk without a look, a
  mapping that conflicts with an approved one. Nothing is learned from these.
- Recorded Only: corrections of a single value, uses of an alias, a mapping disabled. Kept as history.
Repeated confirmations raise an alias's Times Confirmed and its Confidence (Confirmed in Several Imports);
use raises Times Used. Neither ever approves anything.
"""

import hashlib
import json

import frappe
from frappe import _
from frappe.utils import cint

from .extractor import normalize

EVENT = "Customer Order Import Learning Event"
ALIAS = "Customer Order Import Alias"
TEMPLATE = "Customer Order Import Template"
IMPORT = "Customer Order Import"

APPROVED, NOT_APPROVED, RECORDED = "Approved for Learning", "Not Approved", "Recorded Only"

# Event type -> the learning status it always has. A decision that is not an explicit approval can never
# be stored as Approved for Learning.
EVENT_TYPES = {
	"Match Confirmed": APPROVED,
	"Alternative Chosen": APPROVED,
	"Match Rejected": NOT_APPROVED,
	"Left Unmatched": NOT_APPROVED,
	"Linked in Fix Missing": APPROVED,
	"Item Chosen": APPROVED,
	"Suggestions Accepted": NOT_APPROVED,
	"Value Corrected": RECORDED,
	"Date Corrected": RECORDED,
	"Sheets Chosen": RECORDED,
	"Column Mapping Confirmed": APPROVED,
	"Column Mapping Corrected": APPROVED,
	"Worksheet Selection Confirmed": APPROVED,
	"Date Format Confirmed": APPROVED,
	"Mapping Learned": APPROVED,
	"Mapping Entered by Hand": APPROVED,
	"Mapping Confirmed Again": APPROVED,
	"Mapping Conflict": NOT_APPROVED,
	"Mapping Disabled": RECORDED,
	"Mapping Enabled": APPROVED,
	"Mapping Corrected": APPROVED,
	"Mapping Used": RECORDED,
}
MAPPING_TYPES = ("Style", "Team", "Color", "Size", "Item", "Customer", "Column", "Date Format", "Worksheet", "Order Details")
SOURCES = (
	"Import Review", "Fix Missing", "Item Choice", "Accept Suggestions", "Order Details", "Import Items", "Sheet Choice",
	"Save as Template", "Customer Order Made", "Template Form", "Alias Form", "Import Learning", "Matching",
)
# Events that are decisions or changes of the knowledge (the uses of an alias are counted apart).
USE_EVENT = "Mapping Used"

# Who may disable, enable or correct a learned mapping.
MANAGER_ROLES = ("System Manager", "Sales Manager")

# Confidence of an alias, from what was recorded (never from a likeness score).
HAND, ONCE, SEVERAL, NOT_RECORDED = "Entered by Hand", "Confirmed Once", "Confirmed in Several Imports", "Not Recorded"

MAX_TEXT = 140
MAX_CONTEXT = 2000
LOCK_WAIT = 10  # seconds a change of a mapping waits for another change of the same mapping


# ------------------------------------------------------------------ events


def make_key(*parts):
	"""The event's key: what the event is about, not who or when, so the same action retried is the same
	event."""
	text = "\x1f".join("" if p is None else str(p) for p in parts)
	return hashlib.sha1(text.encode("utf-8")).hexdigest()


def short(value, length=MAX_TEXT):
	if value is None:
		return None
	value = str(value)
	return value[:length]


def record(event_type, source, mapping_type=None, customer=None, import_name=None, text=None, suggested=None,
		chosen=None, link_doctype=None, record_name=None, alias=None, template=None, note=None, context=None, key=None):
	"""Write one learning event, or find the one already written for the same action. Returns (name,
	created). The user and time are the server's; the learning status follows from the event type."""
	if event_type not in EVENT_TYPES:
		frappe.throw(_("Unknown learning event {0}.").format(event_type))
	normalized = normalize(text) if text else None
	if key is None:
		key = (import_name, customer, mapping_type, normalized, suggested, chosen, alias, template)
	event_key = make_key(event_type, *(key if isinstance(key, (list, tuple)) else (key,)))
	existing = frappe.db.get_value(EVENT, {"event_key": event_key}, "name")
	if existing:
		return existing, False
	if isinstance(context, (dict, list)):
		context = json.dumps(context, default=str, sort_keys=True)
	doc = frappe.get_doc(
		{
			"doctype": EVENT,
			"event_type": event_type,
			"learning_status": EVENT_TYPES[event_type],
			"mapping_type": mapping_type,
			"customer": customer,
			"customer_order_import": import_name,
			"decision_source": source,
			"text_in_file": short(text),
			"normalized_text": short(normalized),
			"suggested": short(suggested),
			"chosen": short(chosen),
			"link_doctype": link_doctype if record_name else None,
			"record": record_name,
			"alias": alias,
			"template": template,
			"user": frappe.session.user,
			"event_time": frappe.utils.now_datetime(),
			"note": short(note, 1000),
			"context": short(context, MAX_CONTEXT),
			"event_key": event_key,
		}
	)
	doc.flags.from_learning_service = True
	doc.flags.ignore_permissions = True
	try:
		doc.insert()
	except (frappe.UniqueValidationError, frappe.DuplicateEntryError):
		# The same action, written at the same moment by another request.
		return frappe.db.get_value(EVENT, {"event_key": event_key}, "name"), False
	return doc.name, True


def check_event(doc):
	"""Server-side checks of an event before it is written (called by the DocType)."""
	if doc.event_type not in EVENT_TYPES:
		frappe.throw(_("Unknown learning event {0}.").format(doc.event_type))
	if doc.learning_status != EVENT_TYPES[doc.event_type]:
		frappe.throw(
			_("A {0} event is always {1}.").format(_(doc.event_type), _(EVENT_TYPES[doc.event_type])), frappe.ValidationError
		)
	if doc.mapping_type and doc.mapping_type not in MAPPING_TYPES:
		frappe.throw(_("Unknown mapping type {0}.").format(doc.mapping_type))
	if doc.decision_source and doc.decision_source not in SOURCES:
		frappe.throw(_("Unknown decision source {0}.").format(doc.decision_source))
	doc.user = frappe.session.user
	if doc.customer_order_import and doc.customer:
		# An event of an import is about that import's customer, as the database has it.
		customer = frappe.db.get_value(IMPORT, doc.customer_order_import, "customer")
		if customer and customer != doc.customer:
			frappe.throw(_("The event's customer is not the customer of {0}.").format(doc.customer_order_import))
	if doc.alias and doc.event_type != USE_EVENT and doc.customer:
		# A mapping event is about that alias's customer (a general alias has none).
		alias_customer = frappe.db.get_value(ALIAS, doc.alias, "customer")
		if alias_customer and alias_customer != doc.customer:
			frappe.throw(_("The event's customer is not the customer of alias {0}.").format(doc.alias))


# ------------------------------------------------------------------ locks


def lock_name(alias_for, customer, text):
	key = hashlib.sha1(f"{alias_for}\x1f{customer or ''}\x1f{normalize(text)}".encode("utf-8")).hexdigest()[:40]
	return f"coi-alias-{key}"


def lock_mapping(alias_for, customer, text, timeout=None):
	"""Hold a database lock (MariaDB GET_LOCK) on one mapping (kind, customer, text) until the request's
	transaction ends, so two users can't save or change the same mapping at once."""
	name = lock_name(alias_for, customer, text)
	got = frappe.db.sql("select get_lock(%s, %s)", (name, LOCK_WAIT if timeout is None else timeout))
	if not got or not got[0][0]:
		frappe.throw(_("Another user is changing {0} '{1}' right now. Try again in a moment.").format(_(alias_for), text))

	def release():
		frappe.db.sql("select release_lock(%s)", (name,))

	frappe.db.after_commit.add(release)
	frappe.db.after_rollback.add(release)
	return name


# ------------------------------------------------------------------ knowledge for matching


def approved_mappings(customer=None):
	"""(this customer's aliases, general aliases, {(alias_for, method, normalized text): alias name}):
	approved ones only, read in one query. The first two are {alias_for: {normalized text: link}}. Another
	customer's aliases are never read."""
	or_filters = [["customer", "is", "not set"]]
	if customer:
		or_filters.append(["customer", "=", customer])
	filters = {}
	if frappe.get_meta(ALIAS).has_field("status"):
		filters["status"] = "Approved"  # a Disabled alias is never used
	customer_aliases, general_aliases, names = {}, {}, {}
	for row in frappe.get_all(ALIAS, filters=filters, or_filters=or_filters, fields=["name", "alias_for", "normalized_text", "link_name", "customer"]):
		if row.customer and row.customer != customer:
			continue
		target = customer_aliases if row.customer else general_aliases
		target.setdefault(row.alias_for, {})[row.normalized_text] = row.link_name
		names[(row.alias_for, "Customer alias" if row.customer else "General alias", row.normalized_text)] = row.name
	return customer_aliases, general_aliases, names


def classify(source, times_confirmed):
	"""Confidence of an alias, from its recorded confirmations."""
	if source in ("Entered by Hand", "Corrected by Hand"):
		return HAND
	if source == "Saved Before Approval Was Recorded" and cint(times_confirmed) <= 0:
		return NOT_RECORDED
	return SEVERAL if cint(times_confirmed) >= 2 else ONCE


def has_learning_fields():
	return frappe.get_meta(ALIAS).has_field("times_confirmed")


def mapping_learned(alias_name, alias_for, text, link, customer, import_name, source):
	"""A new approved alias was saved from a user's decision."""
	record("Mapping Learned", source, mapping_type=alias_for, customer=customer, import_name=import_name, text=text,
		chosen=link, link_doctype=alias_for, record_name=link, alias=alias_name, key=(alias_name,))


def confirmed_again(alias_name, alias_for, text, link, customer, import_name, source):
	"""A user confirmed an existing approved alias again, in another import: Times Confirmed rises by one
	(once per import) and the Confidence follows. The alias stays as it is otherwise."""
	if not import_name or not alias_name:
		return False
	if frappe.db.get_value(ALIAS, alias_name, "source_import") == import_name:
		return False  # learned in this very import
	_name, created = record("Mapping Confirmed Again", source, mapping_type=alias_for, customer=customer,
		import_name=import_name, text=text, chosen=link, link_doctype=alias_for, record_name=link, alias=alias_name,
		key=(alias_name, import_name))
	if created and has_learning_fields():
		frappe.db.sql(
			f"update `tab{ALIAS}` set times_confirmed = ifnull(times_confirmed, 0) + 1 where name = %s", (alias_name,)
		)
		source_, times = frappe.db.get_value(ALIAS, alias_name, ["source", "times_confirmed"])
		frappe.db.sql(f"update `tab{ALIAS}` set confidence = %s where name = %s", (classify(source_, times), alias_name))
	return created


def mapping_conflict(existing_alias, existing_link, alias_for, text, link, customer, import_name, source):
	"""A user's decision disagrees with an approved alias: nothing is changed, and the disagreement is kept
	until a manager disables or corrects the alias."""
	record("Mapping Conflict", source, mapping_type=alias_for, customer=customer, import_name=import_name, text=text,
		suggested=existing_link, chosen=link, link_doctype=alias_for, record_name=link if link else None,
		alias=existing_alias, note=_("An approved alias links this text to {0}; it was not changed.").format(existing_link),
		key=(existing_alias, normalize(text), link, import_name))


def note_usage(import_name, customer, alias_names):
	"""The aliases that linked rows of this import on their own: Times Used and Last Used On rise once per
	import, however often the import is matched again. Returns how many were counted now."""
	names = sorted({n for n in alias_names or [] if n})
	if not import_name or not names:
		return 0
	keys = {n: make_key(USE_EVENT, n, import_name) for n in names}
	have = set(frappe.get_all(EVENT, filters={"event_key": ["in", list(keys.values())]}, pluck="event_key"))
	todo = [n for n in names if keys[n] not in have]
	if not todo:
		return 0
	rows = {r.name: r for r in frappe.get_all(ALIAS, filters={"name": ["in", todo]}, fields=["name", "alias_for", "text_in_file", "link_name"])}
	now = frappe.utils.now_datetime()
	counted = 0
	for n in todo:
		a = rows.get(n)
		if not a:
			continue
		_name, created = record(USE_EVENT, "Matching", mapping_type=a.alias_for, customer=customer, import_name=import_name,
			text=a.text_in_file, chosen=a.link_name, link_doctype=a.alias_for, record_name=a.link_name, alias=n, key=(n, import_name))
		if created and has_learning_fields():
			frappe.db.sql(
				f"update `tab{ALIAS}` set usage_count = ifnull(usage_count, 0) + 1, last_used_on = %s where name = %s", (now, n)
			)
			counted += 1
	return counted


# ------------------------------------------------------------------ templates (columns, sheets, dates)


def template_snapshot(template):
	"""What a template knows, to compare before and after a save."""
	if not template:
		return {"date_order": None, "skip": set(), "columns": {}}
	columns = {}
	for r in template.get("columns") or []:
		key = (r.sheet_name or "", (r.column_letter or "").strip().upper(), normalize(r.header))
		columns[key] = (r.target, r.size or "", r.header)
	skip = {line.strip() for line in (template.get("skip_sheets") or "").splitlines() if line.strip()}
	return {"date_order": template.get("date_order") or None, "skip": skip, "columns": columns}


def record_template_changes(template, before, source, import_name=None):
	"""Events for what a template learned in one save: column mappings confirmed or corrected, worksheets
	left out, the date order. Returns the number of events written."""
	after = template_snapshot(template)
	before = before or template_snapshot(None)
	customer = template.get("customer") or None
	written = 0

	def add(event_type, mapping_type, text, suggested, chosen, context=None):
		nonlocal written
		_n, created = record(event_type, source, mapping_type=mapping_type, customer=customer, import_name=import_name,
			text=text, suggested=suggested, chosen=chosen, template=template.name, context=context,
			key=(template.name, import_name, mapping_type, normalize(text), suggested, chosen))
		written += 1 if created else 0

	for key, (target, size, header) in sorted(after["columns"].items()):
		old = before["columns"].get(key)
		new_value = f"{target} {size}".strip()
		place = {"sheet": key[0] or None, "column": key[1] or None}
		if old is None:
			add("Column Mapping Confirmed", "Column", header, None, new_value, place)
		elif (old[0], old[1]) != (target, size):
			add("Column Mapping Corrected", "Column", header, f"{old[0]} {old[1]}".strip(), new_value, place)
	for sheet in sorted(after["skip"] - before["skip"]):
		add("Worksheet Selection Confirmed", "Worksheet", sheet, None, _("Left out"))
	if after["date_order"] and after["date_order"] != before["date_order"]:
		add("Date Format Confirmed", "Date Format", after["date_order"], before["date_order"], after["date_order"])
	return written


# ------------------------------------------------------------------ the Import Learning page


def require_reader():
	if not frappe.has_permission(ALIAS, "read"):
		frappe.throw(_("Not permitted to read learned mappings."), frappe.PermissionError)


def is_manager():
	return bool(set(frappe.get_roles()) & set(MANAGER_ROLES))


def require_manager(doc):
	doc.check_permission("write")
	if not is_manager():
		frappe.throw(_("Only a Sales Manager or System Manager can change a learned mapping."), frappe.PermissionError)


def allowed_customers():
	"""None when the user may see every customer; else the customers the user's User Permissions allow."""
	from frappe.permissions import get_user_permissions

	perms = get_user_permissions(frappe.session.user).get("Customer")
	if not perms:
		return None
	return {p.get("doc") for p in perms}


def visible(customer, allowed):
	return allowed is None or not customer or customer in allowed


ALIAS_FIELDS = ["name", "alias_for", "text_in_file", "link_name", "customer", "status", "source", "confidence",
	"times_confirmed", "usage_count", "last_used_on", "confirmed_by", "confirmed_on", "source_import", "replaces", "replaced_by"]


def alias_fields():
	meta = frappe.get_meta(ALIAS)
	return [f for f in ALIAS_FIELDS if f == "name" or meta.has_field(f)]


def open_imports(customer=None, allowed=None):
	"""Imports a user can still decide on (not closed, not locked, no Customer Order yet)."""
	filters = {"status": ["not in", ["Cancelled", "Completed", "Order Created", "Approved", "Generating"]]}
	if customer:
		filters["customer"] = customer
	rows = frappe.get_list(IMPORT, filters=filters, fields=["name", "customer"], limit_page_length=500, order_by="modified desc")
	return [r for r in rows if visible(r.customer, allowed)]


def pending_decisions(customer=None, mapping_type=None, allowed=None):
	"""Lines of Matches in open imports that wait for a user's decision: a suggestion nobody confirmed or
	rejected yet, or two records that fit equally well."""
	imports = open_imports(customer, allowed)
	if not imports:
		return []
	by_name = {r.name: r.customer for r in imports}
	conditions, values = ["parent in %(parents)s", "decision = 'Suggested'"], {"parents": list(by_name)}
	if mapping_type:
		conditions.append("match_for = %(match_for)s")
		values["match_for"] = mapping_type
	rows = frappe.db.sql(
		f"""select parent, match_for, text_in_file, proposed, category, `rows`
		from `tabCustomer Order Import Match` where {' and '.join(conditions)}
		order by modified desc limit 200""",
		values,
		as_dict=True,
	)
	for r in rows:
		r["customer"] = by_name.get(r.parent)
	return rows


def find_conflicts(customer=None, mapping_type=None, allowed=None):
	"""Mappings that disagree, from the stored data:
	- Unresolved: a user's decision disagreed with an approved alias that is still approved and unchanged.
	- Overrides General: this customer's approved alias links a text elsewhere than the general alias.
	- Duplicate: two approved aliases of one customer for one text with different records."""
	out = []
	filters = {"event_type": "Mapping Conflict"}
	if customer:
		filters["customer"] = customer
	if mapping_type:
		filters["mapping_type"] = mapping_type
	events = frappe.get_list(EVENT, filters=filters, fields=["name", "alias", "customer", "mapping_type", "text_in_file",
		"suggested", "chosen", "customer_order_import", "user", "event_time"], order_by="creation desc", limit_page_length=500)
	aliases = {}
	if events:
		for a in frappe.get_all(ALIAS, filters={"name": ["in", list({e.alias for e in events if e.alias})]}, fields=["name", "status", "link_name"]):
			aliases[a.name] = a
	seen = set()
	for e in events:
		a = aliases.get(e.alias)
		if not a or a.status != "Approved" or a.link_name == e.chosen or not visible(e.customer, allowed):
			continue  # resolved: the alias was disabled or corrected, or now agrees
		key = (e.alias, e.chosen)
		if key in seen:
			continue
		seen.add(key)
		out.append({"kind": "Unresolved", "alias": e.alias, "customer": e.customer, "mapping_type": e.mapping_type,
			"text": e.text_in_file, "approved": a.link_name, "other": e.chosen, "event": e.name,
			"import": e.customer_order_import, "user": e.user, "when": e.event_time})

	conditions, values = ["c.status = 'Approved'", "g.status = 'Approved'", "ifnull(c.customer, '') != ''", "ifnull(g.customer, '') = ''",
		"c.alias_for = g.alias_for", "c.normalized_text = g.normalized_text", "c.link_name != g.link_name"], {}
	if customer:
		conditions.append("c.customer = %(customer)s")
		values["customer"] = customer
	if mapping_type:
		conditions.append("c.alias_for = %(mapping_type)s")
		values["mapping_type"] = mapping_type
	for r in frappe.db.sql(
		f"""select c.name as alias, c.customer, c.alias_for, c.text_in_file, c.link_name as approved,
			g.name as general_alias, g.link_name as general_link
		from `tab{ALIAS}` c, `tab{ALIAS}` g where {' and '.join(conditions)} limit 200""",
		values,
		as_dict=True,
	):
		if visible(r.customer, allowed):
			out.append({"kind": "Overrides General", "alias": r.alias, "customer": r.customer, "mapping_type": r.alias_for,
				"text": r.text_in_file, "approved": r.approved, "other": r.general_link, "other_alias": r.general_alias})

	conditions, values = ["status = 'Approved'"], {}
	if customer:
		conditions.append("customer = %(customer)s")
		values["customer"] = customer
	if mapping_type:
		conditions.append("alias_for = %(mapping_type)s")
		values["mapping_type"] = mapping_type
	for r in frappe.db.sql(
		f"""select alias_for, ifnull(customer, '') as customer, normalized_text, min(text_in_file) as text_in_file,
			group_concat(distinct link_name order by link_name separator ', ') as links,
			group_concat(name order by name separator ', ') as aliases
		from `tab{ALIAS}` where {' and '.join(conditions)}
		group by alias_for, ifnull(customer, ''), normalized_text having count(distinct link_name) > 1 limit 200""",
		values,
		as_dict=True,
	):
		if visible(r.customer, allowed):
			out.append({"kind": "Duplicate", "alias": r.aliases.split(", ")[0], "customer": r.customer or None,
				"mapping_type": r.alias_for, "text": r.text_in_file, "approved": r.links, "other": r.aliases})
	return out


@frappe.whitelist()
def get_overview(customer=None, mapping_type=None):
	"""The Import Learning page: counts and lists, all read from the stored data."""
	require_reader()
	customer = customer or None
	mapping_type = mapping_type or None
	if mapping_type and mapping_type not in MAPPING_TYPES:
		frappe.throw(_("Unknown mapping type {0}.").format(mapping_type))
	allowed = allowed_customers()
	if customer and not visible(customer, allowed):
		frappe.throw(_("Not permitted to see customer {0}.").format(customer), frappe.PermissionError)

	alias_filters = {}
	if customer:
		alias_filters["customer"] = customer
	if mapping_type:
		alias_filters["alias_for"] = mapping_type
	event_filters = {}
	if customer:
		event_filters["customer"] = customer
	if mapping_type:
		event_filters["mapping_type"] = mapping_type

	def count_events(extra):
		return frappe.get_list(EVENT, filters={**event_filters, **extra}, fields=["count(name) as n"])[0].n

	status_counts = {r.status: r.n for r in frappe.get_list(ALIAS, filters=alias_filters, fields=["status", "count(name) as n"], group_by="status")}
	customer_counts = frappe.get_list(
		ALIAS, filters={**alias_filters, "status": "Approved", "customer": ["is", "set"]},
		fields=["customer", "count(name) as n"], group_by="customer", order_by="n desc", limit_page_length=50,
	)
	general = frappe.get_list(ALIAS, filters={**alias_filters, "status": "Approved", "customer": ["is", "not set"]}, fields=["count(name) as n"])[0].n
	fields = alias_fields()
	recent = frappe.get_list(ALIAS, filters={**alias_filters, "status": "Approved"}, fields=fields, order_by="creation desc", limit_page_length=20)
	frequent = frappe.get_list(ALIAS, filters={**alias_filters, "status": "Approved", "usage_count": [">", 0]}, fields=fields,
		order_by="usage_count desc, modified desc", limit_page_length=20) if "usage_count" in fields else []
	disabled = frappe.get_list(ALIAS, filters={**alias_filters, "status": "Disabled"}, fields=fields, order_by="modified desc", limit_page_length=20)
	events = frappe.get_list(EVENT, filters={**event_filters, "event_type": ["!=", USE_EVENT]}, fields=["name", "event_type",
		"learning_status", "mapping_type", "customer", "customer_order_import", "text_in_file", "suggested", "chosen",
		"alias", "template", "user", "event_time", "decision_source"], order_by="creation desc", limit_page_length=30)
	by_status = {r.learning_status: r.n for r in frappe.get_list(EVENT, filters={**event_filters, "event_type": ["!=", USE_EVENT]},
		fields=["learning_status", "count(name) as n"], group_by="learning_status")}
	conflicts = find_conflicts(customer, mapping_type, allowed)
	pending = pending_decisions(customer, mapping_type if mapping_type in ("Style", "Team", "Color", "Size") else None, allowed) \
		if not mapping_type or mapping_type in ("Style", "Team", "Color", "Size") else []
	templates = []
	if not mapping_type or mapping_type in ("Column", "Date Format", "Worksheet"):
		t_filters = {"customer": customer} if customer else {}
		for t in frappe.get_list(TEMPLATE, filters=t_filters, fields=["name", "customer", "disabled", "date_order", "skip_sheets", "modified"],
				order_by="modified desc", limit_page_length=50):
			if visible(t.customer, allowed):
				t["columns"] = frappe.db.count("Customer Order Import Template Column", {"parent": t.name, "parenttype": TEMPLATE})
				t["skip_sheets"] = len([l for l in (t.skip_sheets or "").splitlines() if l.strip()])
				templates.append(t)

	def keep(rows):
		return [r for r in rows if visible(r.get("customer"), allowed)]

	return {
		"metrics": {
			"events": count_events({"event_type": ["!=", USE_EVENT]}),
			"uses": count_events({"event_type": USE_EVENT}),
			"approved_events": by_status.get(APPROVED, 0),
			"not_approved_events": by_status.get(NOT_APPROVED, 0),
			"recorded_events": by_status.get(RECORDED, 0),
			"approved": status_counts.get("Approved", 0),
			"disabled": status_counts.get("Disabled", 0),
			"general": general,
			"customer_specific": sum(r.n for r in customer_counts),
			"pending": len(pending),
			"conflicts": len(conflicts),
			"templates": len(templates),
		},
		"customers": keep([{"customer": r.customer, "count": r.n} for r in customer_counts]),
		"recent": keep(recent),
		"frequent": keep(frequent),
		"disabled": keep(disabled),
		"events": keep(events),
		"conflicts": conflicts,
		"pending": pending,
		"templates": templates,
		"can_manage": is_manager() and bool(frappe.has_permission(ALIAS, "write")),
		"mapping_types": list(MAPPING_TYPES),
	}


@frappe.whitelist()
def get_mapping(name):
	"""One learned mapping: its fields, every learning event about it, its versions and the aliases it
	replaced or was replaced by."""
	doc = frappe.get_doc(ALIAS, name)
	doc.check_permission("read")
	if not visible(doc.customer, allowed_customers()):
		frappe.throw(_("Not permitted."), frappe.PermissionError)
	chain = [name]
	for field in ("replaces", "replaced_by"):
		current = doc.get(field)
		while current and current not in chain and len(chain) < 20:
			chain.append(current)
			current = frappe.db.get_value(ALIAS, current, field)
	events = frappe.get_list(EVENT, filters={"alias": ["in", chain]}, fields=["name", "event_type", "learning_status", "alias",
		"customer_order_import", "decision_source", "suggested", "chosen", "user", "event_time", "note"],
		order_by="creation desc", limit_page_length=200)
	versions = []
	for v in frappe.get_all("Version", filters={"ref_doctype": ALIAS, "docname": ["in", chain]}, fields=["docname", "owner", "creation", "data"],
			order_by="creation desc", limit_page_length=100):
		try:
			changed = json.loads(v.data or "{}").get("changed") or []
		except ValueError:
			changed = []
		versions.append({"alias": v.docname, "user": v.owner, "when": v.creation,
			"changes": [{"field": c[0], "from": c[1], "to": c[2]} for c in changed if len(c) == 3]})
	related = frappe.get_all(ALIAS, filters={"name": ["in", chain[1:]]}, fields=alias_fields()) if len(chain) > 1 else []
	return {
		"mapping": {f: doc.get(f) for f in alias_fields()},
		"events": events,
		"versions": versions,
		"related": related,
		"can_manage": is_manager() and bool(frappe.has_permission(ALIAS, "write", doc=doc)),
	}


def check_reason(reason):
	reason = (reason or "").strip()
	if len(reason) < 5:
		frappe.throw(_("Write the reason for this change (at least 5 characters)."))
	return reason[:500]


def locked_alias(name):
	"""The alias, read again after its mapping is locked, so a change is made on the current state."""
	row = frappe.db.get_value(ALIAS, name, ["alias_for", "customer", "text_in_file"], as_dict=True)
	if not row:
		frappe.throw(_("Alias {0} does not exist.").format(name), frappe.DoesNotExistError)
	lock_mapping(row.alias_for, row.customer, row.text_in_file)
	doc = frappe.get_doc(ALIAS, name)
	require_manager(doc)
	return doc


@frappe.whitelist(methods=["POST"])
def disable_mapping(name, reason):
	"""Stop using an approved mapping. It is kept, with its history."""
	reason = check_reason(reason)
	doc = locked_alias(name)
	if doc.status != "Approved":
		frappe.throw(_("Alias {0} is already disabled.").format(name))
	before = str(doc.modified)
	doc.status = "Disabled"
	doc.status_reason = reason
	doc.flags.from_learning = True
	doc.save(ignore_permissions=True)
	record("Mapping Disabled", "Import Learning", mapping_type=doc.alias_for, customer=doc.customer, text=doc.text_in_file,
		suggested=doc.link_name, link_doctype=doc.alias_for, record_name=doc.link_name, alias=doc.name, note=reason, key=(doc.name, before))
	return {"status": doc.status}


@frappe.whitelist(methods=["POST"])
def enable_mapping(name, reason):
	"""Use a disabled mapping again, if no other approved mapping links the same text."""
	reason = check_reason(reason)
	doc = locked_alias(name)
	if doc.status == "Approved":
		frappe.throw(_("Alias {0} is already approved.").format(name))
	if doc.get("replaced_by"):
		frappe.throw(_("Alias {0} was replaced by {1}. Correct {1} instead.").format(name, doc.replaced_by))
	if not frappe.db.exists(doc.alias_for, doc.link_name):
		frappe.throw(_("{0} {1} does not exist any more.").format(_(doc.alias_for), doc.link_name))
	before = str(doc.modified)
	doc.status = "Approved"
	doc.status_reason = reason
	doc.flags.from_learning = True
	doc.save(ignore_permissions=True)  # the alias's own check refuses a second approved mapping for the text
	record("Mapping Enabled", "Import Learning", mapping_type=doc.alias_for, customer=doc.customer, text=doc.text_in_file,
		chosen=doc.link_name, link_doctype=doc.alias_for, record_name=doc.link_name, alias=doc.name, note=reason, key=(doc.name, before))
	return {"status": doc.status}


@frappe.whitelist(methods=["POST"])
def correct_mapping(name, link, reason):
	"""Link a text to another record: the alias is disabled and kept, and a new approved alias replaces it,
	so both and the change between them stay in the history. Returns the new alias."""
	reason = check_reason(reason)
	doc = locked_alias(name)
	link = (link or "").strip()
	if not link:
		frappe.throw(_("Choose the record the text should link to."))
	if doc.get("replaced_by"):
		frappe.throw(_("Alias {0} was already replaced by {1}. Correct {1} instead.").format(name, doc.replaced_by))
	if link == doc.link_name:
		frappe.throw(_("The alias already links to {0}.").format(link))
	if not frappe.db.exists(doc.alias_for, link):
		frappe.throw(_("{0} {1} does not exist.").format(_(doc.alias_for), link))
	if doc.status == "Approved":
		doc.status = "Disabled"
	doc.status_reason = reason
	doc.flags.from_learning = True
	doc.save(ignore_permissions=True)

	new = frappe.get_doc(
		{
			"doctype": ALIAS,
			"alias_for": doc.alias_for,
			"text_in_file": doc.text_in_file,
			"link_name": link,
			"customer": doc.customer,
			"status": "Approved",
			"source": "Corrected by Hand",
			"confirmed_by": frappe.session.user,
			"confirmed_on": frappe.utils.now_datetime(),
			"replaces": doc.name,
			"status_reason": reason,
		}
	)
	new.flags.from_learning = True
	new.insert(ignore_permissions=True)
	doc.db_set("replaced_by", new.name)
	record("Mapping Corrected", "Import Learning", mapping_type=doc.alias_for, customer=doc.customer, text=doc.text_in_file,
		suggested=doc.link_name, chosen=link, link_doctype=doc.alias_for, record_name=link, alias=new.name, note=reason,
		context={"replaces": doc.name}, key=(doc.name, new.name))
	return {"alias": new.name}


@frappe.whitelist()
def link_options(name):
	"""The DocType a mapping links to, for the Correct dialog."""
	doc = frappe.get_doc(ALIAS, name)
	doc.check_permission("read")
	return {"doctype": doc.alias_for}
