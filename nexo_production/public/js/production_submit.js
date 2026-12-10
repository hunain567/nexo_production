// Cutting Entry and Master Production Tool are submitted in the background, so big bookings do not time out.
// The form asks how far it is, so it shows progress and the result even when the socket is not connected.
(function () {
	if (window.nexo_production_submit) return;
	window.nexo_production_submit = true;

	["Cutting Entry", "Master Production Tool"].forEach((dt) => {
		frappe.ui.form.on(dt, {
			before_submit(frm) {
				frappe.validated = false;
				frappe
					.call({
						method: "nexo_production.production.submit_in_background",
						args: { doctype: frm.doctype, name: frm.doc.name },
						freeze: true,
						freeze_message: __("Checking..."),
					})
					.then((r) => {
						frappe.show_alert({ message: r.message, indicator: "blue" }, 7);
						watch(frm.doctype, frm.doc.name);
					});
			},
			refresh(frm) {
				// opened while it is being submitted, or after it failed
				if (frm.doc.docstatus === 0 && !frm.is_new()) watch(frm.doctype, frm.doc.name);
			},
		});
	});

	const on_form = (dt, name) => window.cur_frm && cur_frm.doctype === dt && cur_frm.doc.name === name && cur_frm;
	const headline = (frm, text, color) => {
		frm.dashboard.clear_headline();
		frm.dashboard.set_headline_alert(frappe.utils.escape_html(text), color);
	};

	let watching = null;

	function watch(dt, name) {
		clearTimeout(watching);
		let shown = false;
		const ask = () => {
			if (!on_form(dt, name)) return;
			frappe
				.call({ method: "nexo_production.production.get_submit_state", args: { doctype: dt, name }, type: "GET" })
				.then((r) => {
					const frm = on_form(dt, name);
					const s = r.message || {};
					if (!frm) return;
					if (s.state === "queued" || s.state === "running" || s.state === "no_worker") {
						shown = true;
						if (s.state === "no_worker") headline(frm, __("Waiting: no background worker is running on the server."), "orange");
						else if (s.state === "queued") headline(frm, __("Waiting for the background worker..."), "blue");
						else headline(frm, s.total ? __("Submitting in the background: {0} of {1} stock entries", [s.done, s.total]) : __("Submitting in the background..."), "blue");
						clearTimeout(watching);
						watching = setTimeout(ask, 2000);
					} else if (s.state === "done") {
						if (frm.doc.docstatus === 0) frm.reload_doc();
						if (shown) frappe.show_alert({ message: __("{0} submitted.", [name]), indicator: "green" }, 7);
					} else if (s.state === "failed") {
						headline(frm, s.message, "red");
					} else if (s.state === "lost") {
						headline(frm, __("The last submit was interrupted and nothing was saved. Submit again."), "orange");
					}
				});
		};
		ask();
	}

	frappe.realtime.on("nexo_bg_submit", (data) => {
		// the open form finds out by itself
		if (on_form(data.doctype, data.name)) return;
		frappe.show_alert({ message: data.message, indicator: data.ok ? "green" : "red" }, 10);
	});
})();
