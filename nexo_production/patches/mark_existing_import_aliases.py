"""Customer Order Import Alias got Status and Source (Phase 4). Aliases saved before stay in use: they are
marked Approved, with the source 'Saved Before Approval Was Recorded', so they can be told apart and
reviewed. The patch runs once, when the fields are added, so every alias without Confirmed By is an
old one. Nothing else is changed."""

import frappe


def execute():
	if not frappe.db.has_column("Customer Order Import Alias", "status"):
		return
	frappe.db.sql(
		"""update `tabCustomer Order Import Alias`
		set status = 'Approved', source = 'Saved Before Approval Was Recorded'
		where ifnull(confirmed_by, '') = ''"""
	)
