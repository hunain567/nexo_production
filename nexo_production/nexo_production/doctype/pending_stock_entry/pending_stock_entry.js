frappe.ui.form.on("Pending Stock Entry", {
	refresh(frm) {
		frm.disable_save();
		if (frm.doc.status === "Pending" && frappe.user.has_role(["Manufacturing Manager", "System Manager"])) {
			frm.add_custom_button(__("Post Now"), () =>
				frm.call("post_now").then((r) => {
					frm.reload_doc();
					frappe.show_alert({
						message: r.message === "Posted" ? __("Stock Entry posted") : __("Still waiting: see Reason"),
						indicator: r.message === "Posted" ? "green" : "orange",
					});
				})
			);
		}
	},
});
