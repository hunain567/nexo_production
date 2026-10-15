frappe.ui.form.on("Customer Order", {
	after_save(frm) {
		frm.revising = false;
		frm.refresh();
	},
	setup(frm) {
		const active = { filters: { disabled: 0 } };
		frm.set_query("size", "items", () => active);
		frm.set_query("team", "items", () => active);
		frm.set_query("style", "items", () => active);
	},
	refresh(frm) {
		const open = ["Confirmed", "In Production"].includes(frm.doc.status);
		// A confirmed order's Style Detail is changed only through Revise Order, with a reason.
		const locked = open && !frm.revising;
		frm.set_df_property("items", "read_only", locked ? 1 : 0);
		frm.set_df_property("revision_reason", "read_only", locked ? 1 : 0);
		frm.set_df_property("revision_reason", "reqd", open && frm.revising ? 1 : 0);
		if (open && !frm.revising && !frm.is_dirty()) {
			frm.add_custom_button(__("Revise Order"), () => {
				frm.revising = true;
				frm.refresh();
				frm.scroll_to_field("revision_reason");
				frappe.show_alert(
					__("Change sizes and quantities, enter the reason and save. PLMs, SKUs and BOMs of the changed styles update on save.")
				);
			});
		}

		if (open && !frm.is_dirty()) {
			const run = (method) =>
				frm.call({ method, doc: frm.doc, freeze: true }).then(() => frm.reload_doc());
			if (!frm.doc.sales_order) {
				frm.add_custom_button(__("Sales Order"), () => run("create_sales_order"), __("Create"));
			} else if (!frm.doc.production_plan) {
				frm.add_custom_button(__("Production Plan"), () => run("create_production_plan"), __("Create"));
			} else if (!frm.doc.work_orders) {
				frm.add_custom_button(__("Work Orders"), () => run("create_work_orders"), __("Create"));
			}
			if (frm.doc.work_orders) {
				frm.add_custom_button(__("Work Orders"), () =>
					frappe.set_route("List", "Work Order", { customer_order: frm.doc.name })
				, __("View"));
			}
		}
		const pending = (frm.doc.styles || []).filter((r) => !r.plm).map((r) => r.style);
		if (frm.is_dirty() || !open || !pending.length) return;

		frm.add_custom_button(__("Create PLM"), () => {
			const make = (style) => frappe.new_doc("PLM", { customer_order: frm.doc.name, style });
			if (pending.length === 1) return make(pending[0]);
			frappe.prompt(
				{ fieldname: "style", fieldtype: "Select", label: __("Style"), options: pending, reqd: 1 },
				(v) => make(v.style),
				__("Create PLM"),
				__("Create")
			);
		});
	},
});

frappe.ui.form.on("Customer Order Item", {
	qty: (frm) => update_total(frm),
	items_remove: (frm) => update_total(frm),
});

function update_total(frm) {
	frm.set_value("order_qty", (frm.doc.items || []).reduce((s, r) => s + (r.qty || 0), 0));
}
