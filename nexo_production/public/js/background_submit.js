// Cutting Entry and Master Production Tool are submitted in the background, so big bookings do not time out.
(function () {
	["Cutting Entry", "Master Production Tool"].forEach((doctype) => {
		frappe.ui.form.on(doctype, {
			before_submit(frm) {
				frappe.validated = false;
				frappe
					.call({
						method: "nexo_production.production.submit_in_background",
						args: { doctype: frm.doctype, name: frm.doc.name },
					})
					.then((r) => {
						frm.dashboard.set_headline_alert(__("Submitting in the background..."), "blue");
						frappe.show_alert({ message: r.message, indicator: "blue" }, 7);
					});
			},
		});
	});

	if (!window.nexo_bg_submit_listener) {
		window.nexo_bg_submit_listener = true;
		frappe.realtime.on("nexo_bg_submit", (data) => {
			frappe.show_alert({ message: data.message, indicator: data.ok ? "green" : "red" }, 10);
			if (!data.ok) frappe.msgprint({ title: __("Submit"), message: data.message, indicator: "red" });
			const frm = window.cur_frm;
			if (frm && frm.doctype === data.doctype && frm.doc.name === data.name) {
				frm.dashboard.clear_headline();
				frm.reload_doc();
			}
		});
	}
})();
