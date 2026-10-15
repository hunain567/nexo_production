frappe.ui.form.on("Master Production Tool", {
	refresh(frm) {
		frm.set_df_property("items", "cannot_add_rows", true);
		if (frm.doc.docstatus === 0) {
			frm.add_custom_button(__("Fetch Items"), () => {
				if (!frm.doc.customer_order || !frm.doc.operation) {
					frappe.msgprint(__("Select Customer Order and Operation first."));
					return;
				}
				frm.call({ method: "fetch_items", doc: frm.doc, freeze: true }).then(() => frm.refresh_fields());
			}).addClass("btn-primary");
		}
	},
});
