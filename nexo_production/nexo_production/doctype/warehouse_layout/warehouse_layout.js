// The layout itself is drawn on the Warehouse Layout page; this form only holds the saved data.
frappe.ui.form.on("Warehouse Layout", {
	refresh(frm) {
		const open = () => {
			frappe.route_options = { warehouse: frm.doc.warehouse };
			frappe.set_route("warehouse-floor-plan");
		};
		frm.add_custom_button(__("Open Layout Designer"), open).addClass("btn-primary");
		frm.set_intro(__("Racks are drawn on the layout designer page. Click Open Layout Designer."), "blue");
	},
});
