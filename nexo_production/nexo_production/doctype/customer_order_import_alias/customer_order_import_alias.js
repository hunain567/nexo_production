frappe.ui.form.on("Customer Order Import Alias", {
	refresh(frm) {
		if (frm.is_new()) return;
		// What the alias links is changed through Import Learning, which keeps the old alias and its history.
		frm.add_custom_button(__("Import Learning"), () => frappe.set_route("import-learning", { section: "mappings" }));
		frm.set_df_property("alias_for", "read_only", 1);
		frm.set_df_property("text_in_file", "read_only", 1);
		frm.set_df_property("link_name", "read_only", 1);
		frm.set_df_property("customer", "read_only", 1);
	},
});
