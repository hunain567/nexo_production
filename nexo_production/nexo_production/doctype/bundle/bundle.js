frappe.ui.form.on("Bundle", {
	refresh(frm) {
		frm.disable_save();
		if (frm.doc.status !== "Cancelled" && (frm.doc.operations || []).length > 1
			&& frappe.user.has_role(["Manufacturing Manager", "System Manager"])) {
			frm.add_custom_button(__("Undo Last Scan"), () => {
				const last = frm.doc.operations[frm.doc.operations.length - 1];
				frappe.confirm(__("Undo the {0} scan of this bundle? Its stock entries will be cancelled.", [last.operation]), () =>
					frm.call({ method: "undo_last_scan", doc: frm.doc, freeze: true }).then(() => frm.reload_doc()));
			});
		}
		frm.add_custom_button(__("Bundle Scan"), () => frappe.set_route("bundle-scan"));
	},
});
