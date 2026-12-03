// Tools > Set Rate: one rate for all items, or for the ticked rows.
frappe.ui.form.on("Sales Order", {
	refresh(frm) {
		if (frm.doc.docstatus !== 0 || !(frm.doc.items || []).length) return;
		frm.add_custom_button(__("Set Rate"), () => set_rate_dialog(frm), __("Tools"));
	},
});

function set_rate_dialog(frm) {
	const selected = frm.fields_dict.items.grid.get_selected_children();
	const d = new frappe.ui.Dialog({
		title: __("Set Rate"),
		fields: [
			{
				fieldtype: "Currency",
				fieldname: "rate",
				label: __("Rate"),
				options: "currency",
				reqd: 1,
			},
			{
				fieldtype: "Select",
				fieldname: "apply_to",
				label: __("Apply To"),
				options: [__("All Items"), __("Selected Rows")].join("\n"),
				default: selected.length ? __("Selected Rows") : __("All Items"),
				description: selected.length
					? __("{0} rows are ticked in Items.", [selected.length])
					: __("Tick rows in Items to set a rate for some of them only."),
			},
		],
		primary_action_label: __("Set"),
		primary_action(values) {
			const rows = values.apply_to === __("Selected Rows") ? selected : frm.doc.items;
			if (!rows.length) {
				frappe.msgprint(__("Tick at least one row in Items."));
				return;
			}
			d.hide();
			rows.reduce(
				(chain, row) => chain.then(() => frappe.model.set_value(row.doctype, row.name, "rate", values.rate)),
				Promise.resolve()
			).then(() => {
				frm.refresh_field("items");
				frappe.show_alert({ message: __("Rate set on {0} items", [rows.length]), indicator: "green" });
			});
		},
	});
	d.show();
}
