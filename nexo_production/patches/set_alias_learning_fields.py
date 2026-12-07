"""Customer Order Import Alias got Times Confirmed, Times Used and Confidence (Learning Phase 1). Aliases
saved from a user's confirmation before count as confirmed once; the Confidence follows from the source,
as learning.classify gives it. Times Used starts at 0: uses before this were not recorded. Nothing else is
changed."""

import frappe


def execute():
	if not frappe.db.has_column("Customer Order Import Alias", "times_confirmed"):
		return
	frappe.db.sql(
		"""update `tabCustomer Order Import Alias`
		set times_confirmed = 1
		where ifnull(times_confirmed, 0) = 0 and source in ('Confirmed in an Import', 'Saved When an Order Was Made')"""
	)
	frappe.db.sql(
		"""update `tabCustomer Order Import Alias`
		set confidence = case
			when source in ('Entered by Hand', 'Corrected by Hand') then 'Entered by Hand'
			when source = 'Saved Before Approval Was Recorded' and ifnull(times_confirmed, 0) <= 0 then 'Not Recorded'
			when ifnull(times_confirmed, 0) >= 2 then 'Confirmed in Several Imports'
			else 'Confirmed Once' end
		where ifnull(confidence, '') = ''"""
	)
