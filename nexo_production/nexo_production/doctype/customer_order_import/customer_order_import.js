frappe.ui.form.on("Customer Order Import", {
	setup(frm) {
		frappe.realtime.on("customer_order_import", (data) => {
			if (!frm.doc || data.name !== frm.doc.name) return;
			frm.reload_doc();
			if (data.ok) show_summary(data.summary);
			else frappe.msgprint({ title: __("Import Failed"), message: data.message, indicator: "red" });
		});
	},

	refresh(frm) {
		show_warnings(frm);
		if (frm.is_new() || !frm.doc.import_file) return;
		if (["Generating", "Completed", "Cancelled"].includes(frm.doc.status)) return;

		const first = !frm.doc.sheets || !frm.doc.sheets.length;
		frm.add_custom_button(__("Analyze File"), () => {
			const go = () => run(frm, "analyze");
			if (first) return go();
			frappe.confirm(
				__("Analyze the file again? Header rows and column mapping are detected again; changes made to them are lost."),
				go
			);
		}, first ? null : __("Actions"));
		if (first) {
			frm.change_custom_button_type(__("Analyze File"), null, "primary");
			return;
		}

		frm.add_custom_button(__("Read Again"), () => run(frm, "extract"), __("Actions"));
		frm.add_custom_button(__("Save Mapping as Template"), () => save_template(frm), __("Actions"));
	},

	after_save(frm) {
		// A new file is analyzed as soon as it is saved, so the user does not need another click.
		if (frm.doc.import_file && (!frm.doc.sheets || !frm.doc.sheets.length) && frm.doc.status === "Draft") {
			run(frm, "analyze");
		}
	},

	import_file(frm) {
		if (frm.doc.import_file && !frm.is_new() && frm.doc.sheets && frm.doc.sheets.length) {
			frappe.show_alert({ message: __("New file attached. Save, then click Actions > Analyze File."), indicator: "orange" });
		}
	},
});

function run(frm, action) {
	const call = () =>
		frappe
			.call({
				method: "nexo_production.nexo_production.doctype.customer_order_import.customer_order_import.run_action",
				args: { name: frm.doc.name, action },
				freeze: true,
				freeze_message: __("Reading the Excel file..."),
			})
			.then((r) => {
				const res = r.message || {};
				if (res.done) {
					frm.reload_doc().then(() => show_summary(res.summary));
				} else if (res.message) {
					frappe.show_alert({ message: res.message, indicator: "blue" }, 10);
				}
			});
	if (frm.is_dirty()) return frm.save().then(call);
	return call();
}

function save_template(frm) {
	const save = (name) =>
		frm.call({ method: "save_as_template", doc: frm.doc, args: { template_name: name } }).then(() => frm.reload_doc());
	if (frm.doc.template || frm.doc.customer) return save();
	frappe.prompt(
		{ fieldname: "template_name", fieldtype: "Data", label: __("Template Name"), reqd: 1 },
		(v) => save(v.template_name),
		__("Save Mapping as Template"),
		__("Save")
	);
}

function show_summary(s) {
	if (!s) return;
	const lines = [
		__("{0} rows read, total qty {1}, {2} styles.", [s.items, s.qty || 0, s.styles]),
		__("{0} fabrics and accessories found.", [s.materials]),
		__("{0} values could not be mapped; see the Unmapped Values tab.", [s.unmapped]),
	];
	frappe.msgprint({
		title: __("File Read"),
		message: lines.join("<br>") + (s.warnings && s.warnings.length ? "<br><br>" + __("Check the warnings on the Details tab.") : ""),
		indicator: s.warnings && s.warnings.length ? "orange" : "green",
	});
}

function show_warnings(frm) {
	const warnings = (frm.doc.warnings || "").split("\n").filter(Boolean);
	if (!warnings.length) return;
	const duplicate = frm.doc.duplicate_of || frm.doc.existing_customer_order;
	frm.dashboard.set_headline_alert(
		__("{0} warnings. See the Warnings section on the Details tab.", [warnings.length]),
		duplicate ? "red" : "orange"
	);
}
