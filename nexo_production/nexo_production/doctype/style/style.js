frappe.ui.form.on("Style", {
	refresh(frm) {
		if (frm.is_new() || frm.doc.disabled || !frappe.model.can_create("Customer Order")) return;
		frm.add_custom_button(
			__("Customer Order"),
			() => {
				if (!frm.doc.customer) {
					frappe.msgprint(__("Enter the Customer of this style first."));
					return;
				}
				// the new order opens its Add Style window on this style
				frappe.nexo_order_style = frm.doc.name;
				frappe.new_doc("Customer Order", { customer: frm.doc.customer });
			},
			__("Create")
		);
	},
});
