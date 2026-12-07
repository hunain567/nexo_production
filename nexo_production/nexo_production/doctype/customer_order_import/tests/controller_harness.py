"""Load the Customer Order Import controller and generation code without a site, for unit tests.

When Frappe is installed (the bench's Python), the real frappe package is imported; when it is not, a small
stand-in is put in its place so the modules can be imported at all. Either way, every test patches the
frappe calls it relies on (patched(...)), so no test reads or writes a database.

FakeDoc stands in for a Customer Order Import document: fields are attributes, child tables are lists of
Row objects, and save/check_permission/db_set do nothing. It is mixed in front of the real controller
class, so the controller's own methods run on it unchanged.
"""

import datetime
import sys
import types
from contextlib import ExitStack
from unittest import mock


def _install_frappe_stub():
	try:
		import frappe  # noqa: F401  (the real one, on the bench)

		# Outside a site (plain python on the bench) frappe.local has no flags, and every
		# @frappe.whitelist() method reads frappe.local.flags when it is called. Give it an
		# empty set; under bench execute the site's own flags are already there and kept.
		if getattr(frappe.local, "flags", None) is None:
			frappe.local.flags = frappe._dict()
		return False
	except ImportError:
		pass

	from dateutil import parser

	frappe = types.ModuleType("frappe")

	class ValidationError(Exception):
		pass

	def throw(message, *args, **kwargs):
		raise ValidationError(message)

	def whitelist(*args, **kwargs):
		if args and callable(args[0]):
			return args[0]
		return lambda f: f

	frappe.ValidationError = ValidationError
	frappe._ = lambda text, *args: text
	frappe.throw = throw
	frappe.whitelist = whitelist
	frappe.msgprint = lambda *a, **k: None
	frappe.log_error = lambda *a, **k: None
	frappe.get_traceback = lambda: ""
	frappe.get_all = lambda *a, **k: []
	frappe.get_doc = lambda *a, **k: None
	frappe.new_doc = lambda *a, **k: None
	frappe.parse_json = lambda value: value
	frappe.session = types.SimpleNamespace(user="test@example.com")
	frappe.db = types.SimpleNamespace(
		get_value=lambda *a, **k: None,
		exists=lambda *a, **k: None,
		savepoint=lambda *a, **k: None,
		rollback=lambda *a, **k: None,
		commit=lambda *a, **k: None,
		set_value=lambda *a, **k: None,
		get_single_value=lambda *a, **k: None,
		get_descendants=lambda *a, **k: [],
		sql=lambda *a, **k: [[0, None]],
	)
	frappe.get_meta = lambda doctype: types.SimpleNamespace(has_field=lambda field: False)
	frappe.cache = lambda: types.SimpleNamespace(get_value=lambda *a, **k: None, set_value=lambda *a, **k: None, delete_value=lambda *a, **k: None)

	utils = types.ModuleType("frappe.utils")

	def cint(value):
		try:
			return int(float(value or 0))
		except (TypeError, ValueError):
			return 0

	def flt(value, precision=None):
		try:
			return float(value or 0)
		except (TypeError, ValueError):
			return 0.0

	def getdate(value=None):
		# Like Frappe v15: a text date is read month first.
		if isinstance(value, datetime.datetime):
			return value.date()
		if isinstance(value, datetime.date):
			return value
		return parser.parse(str(value)).date()

	utils.cint, utils.flt, utils.getdate = cint, flt, getdate
	utils.now_datetime = datetime.datetime.now
	utils.escape_html = lambda text: str(text)
	utils.strip_html = lambda text: str(text)
	frappe.utils = utils

	model = types.ModuleType("frappe.model")
	document = types.ModuleType("frappe.model.document")

	class Document:
		pass

	document.Document = Document
	model.document = document
	frappe.model = model

	sys.modules.update({"frappe": frappe, "frappe.utils": utils, "frappe.model": model, "frappe.model.document": document})
	return True


STUBBED = _install_frappe_stub()

from .. import customer_order_import as controller  # noqa: E402
from .. import generation  # noqa: E402
from .. import learning  # noqa: E402
from .. import validation  # noqa: E402

# Learning events written during a patched block: (event type, decision source, values). The real ones need
# a site; test_site_learning.py checks them in the database.
RECORDED = []


def fake_record(event_type, source, **values):
	RECORDED.append((event_type, source, values))
	return f"EV-{len(RECORDED)}", True


class Row:
	"""A child table row: attributes, plus get() and set() like Frappe's."""

	_count = 0

	def __init__(self, **values):
		Row._count += 1
		self.name = f"row-{Row._count}"  # Frappe gives every child row a name
		self.__dict__.update(values)

	def get(self, key, default=None):
		return self.__dict__.get(key, default)

	def set(self, key, value):
		self.__dict__[key] = value

	def update(self, values):
		self.__dict__.update(values)

	def db_set(self, key, value):
		self.__dict__[key] = value


class Flags(types.SimpleNamespace):
	"""Document flags, like Frappe's: a flag never set reads as None."""

	def __getattr__(self, name):
		return None


TABLES = ("items", "materials", "sheets", "mappings", "unmapped", "checks", "style_rows", "consumption", "requirements", "bom_preview", "results", "matches")


class FakeDocMixin:
	def __init__(self, **values):
		for table in TABLES:
			self.__dict__[table] = []
		defaults = {
			"name": "COI-TEST-0001", "doctype": "Customer Order Import", "status": "Matched", "plan_production": 0,
			"keep_style_codes": 0, "allow_duplicate_po": 0, "create_missing_teams": 1, "customer": None,
			"customer_name": None, "customer_text": None, "customer_po_number": None, "order_date": None,
			"ship_date": None, "template": None, "file_hash": None, "file_name": "test.xlsx",
			"import_file": "/private/files/test.xlsx", "warnings": "", "duplicate_of": None,
			"existing_customer_order": None, "customer_order": None, "approved_by": None, "total_qty": 0,
			"extraction_key": None, "extraction_warnings": None, "extracted_on": None, "matched_on": None,
			"read_issues": None, "accepted_mismatch_reason": None, "accepted_mismatch_key": None,
			"mismatch_accepted_by": None, "mismatch_accepted_on": None,
		}
		defaults.update(values)
		for key, value in defaults.items():
			if key in TABLES:
				self.__dict__[key] = [v if isinstance(v, Row) else Row(**v) for v in value]
			else:
				self.__dict__[key] = value
		self.flags = Flags(status_change=False, ignore_permissions=False)
		self.saved = 0

	def get(self, key, default=None):
		return self.__dict__.get(key, default)

	def set(self, key, value):
		if key in TABLES:
			self.__dict__[key] = [v if isinstance(v, Row) else Row(**v) for v in (value or [])]
		else:
			self.__dict__[key] = value

	def append(self, table, values):
		row = values if isinstance(values, Row) else Row(**values)
		row.idx = len(self.__dict__[table]) + 1
		self.__dict__[table].append(row)
		return row

	def save(self, *args, **kwargs):
		self.saved += 1

	def db_set(self, key, value, *args, **kwargs):
		self.__dict__[key] = value

	def reload(self):
		pass  # the tests' import is the one in the database

	def add_comment(self, comment_type, text=None, *args, **kwargs):
		self.__dict__.setdefault("comments", []).append(text)

	def check_permission(self, *args, **kwargs):
		return True

	def get_doc_before_save(self):
		return None


class FakeImport(FakeDocMixin, controller.CustomerOrderImport):
	"""A Customer Order Import with the real controller methods and no database."""


def fake_sql(query, *args, **kwargs):
	"""frappe.db.sql: a database lock is always free; counts are 0."""
	if "get_lock" in query:
		return [[1]]
	return [[0, None]]


def make_db(**overrides):
	"""A stand-in for frappe.db: every call answers 'nothing found' unless overridden."""
	values = dict(
		get_value=lambda *a, **k: None,
		exists=lambda *a, **k: None,
		savepoint=lambda *a, **k: None,
		rollback=lambda *a, **k: None,
		commit=lambda *a, **k: None,
		set_value=lambda *a, **k: None,
		get_single_value=lambda *a, **k: None,
		get_descendants=lambda *a, **k: [],
		sql=fake_sql,
		after_commit=types.SimpleNamespace(add=lambda fn: None),
		after_rollback=types.SimpleNamespace(add=lambda fn: None),
	)
	values.update(overrides)
	return types.SimpleNamespace(**values)


def no_meta(doctype):
	return types.SimpleNamespace(has_field=lambda field: False)


def patched(module, **attributes):
	"""Replace module._ with plain text and the named frappe attributes (whole objects, e.g. db=make_db())
	for the length of a with block. frappe.db and frappe.session are always replaced, since the real ones
	need a site."""
	stack = ExitStack()
	stack.enter_context(mock.patch.object(module, "_", lambda text, *args: text))
	if module is not validation:
		# The checks are written in validation.py; the real _ needs a site's translations.
		stack.enter_context(mock.patch.object(validation, "_", lambda text, *args: text))
	attributes.setdefault("db", make_db())
	attributes.setdefault("session", types.SimpleNamespace(user="test@example.com"))
	attributes.setdefault("throw", throw)
	attributes.setdefault("PermissionError", PermissionDenied)
	attributes.setdefault("msgprint", lambda *a, **k: None)
	attributes.setdefault("log_error", lambda *a, **k: None)
	attributes.setdefault("get_all", lambda *a, **k: [])
	attributes.setdefault("get_meta", no_meta)
	attributes.setdefault("has_permission", lambda *a, **k: True)
	attributes.setdefault("get_roles", lambda *a, **k: ["System Manager"])
	for name, value in attributes.items():
		stack.enter_context(mock.patch.object(module.frappe, name, value, create=True))
	del RECORDED[:]
	stack.enter_context(mock.patch.object(learning, "record", fake_record))
	stack.enter_context(mock.patch.object(learning, "note_usage", lambda *a, **k: 0))
	stack.enter_context(mock.patch.object(learning, "_", lambda text, *args: text))
	# The real now_datetime reads the site's time zone.
	stack.enter_context(mock.patch.object(module.frappe.utils, "now_datetime", lambda: datetime.datetime(2026, 12, 4, 12, 0), create=True))
	return stack


class Thrown(Exception):
	"""What frappe.throw raises inside the tests."""


class PermissionDenied(Thrown):
	"""frappe.PermissionError inside the tests."""


def throw(message, exc=None, *args, **kwargs):
	if isinstance(exc, type) and issubclass(exc, Thrown):
		raise exc(message)
	raise Thrown(message)
