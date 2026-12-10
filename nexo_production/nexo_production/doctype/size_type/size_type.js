frappe.ui.form.on("Size Type", {
	setup(frm) {
		frm.set_query("size", "sizes", () => ({ filters: { disabled: 0 } }));
	},
	onload(frm) {
		frm.get_field("sizes").grid.set_multiple_add("size");
	},
});
