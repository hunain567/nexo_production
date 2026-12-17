frappe.listview_settings["Pending Stock Entry"] = {
	get_indicator(doc) {
		return [__(doc.status), { Pending: "orange", Posted: "green", Cancelled: "red" }[doc.status], "status,=," + doc.status];
	},
	onload(listview) {
		if (frappe.user.has_role(["Manufacturing Manager", "System Manager"])) {
			listview.page.add_inner_button(__("Post Pending Now"), () =>
				frappe.call("nexo_production.production.post_pending_now").then((r) => {
					frappe.show_alert({ message: __("{0} posted, {1} still waiting", [r.message.posted, r.message.waiting]), indicator: "green" });
					listview.refresh();
				})
			);
		}
	},
};
