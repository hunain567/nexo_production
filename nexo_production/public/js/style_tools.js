// Apply Fabric: one fabric on several parts at once.
frappe.provide("nexo_production");

(function () {
	const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));

	nexo_production.apply_fabric = function (frm) {
		const parts = (frm.doc.parts || []).filter((p) => p.part_name);
		if (!parts.length) return frappe.msgprint(__("Enter the Parts first."));
		const chosen = frm.get_field("parts").grid.get_selected_children().map((p) => p.name);
		const d = new frappe.ui.Dialog({
			title: __("Apply Fabric"),
			fields: [
				{ fieldname: "fabric", fieldtype: "Link", options: "Item", label: __("Fabric"), reqd: 1, get_query: () => ({ filters: { disabled: 0 } }) },
				{
					fieldname: "parts", fieldtype: "MultiCheck", label: __("Parts"), columns: 2, select_all: 1,
					options: parts.map((p) => ({ value: p.name, label: `${esc(p.part_name)}${p.fabric_name || p.fabric ? ` (${esc(p.fabric_name || p.fabric)})` : ""}`, checked: chosen.length ? chosen.includes(p.name) : 1 })),
				},
			],
			primary_action_label: __("Apply"),
			primary_action(values) {
				const names = values.parts || [];
				if (!names.length) return frappe.msgprint(__("Select the Parts."));
				d.hide();
				const rows = parts.filter((p) => names.includes(p.name));
				Promise.all(rows.map((p) => frappe.model.set_value(p.doctype, p.name, "fabric", values.fabric))).then(() => {
					frm.refresh_field("parts");
					frappe.show_alert({ message: __("Fabric set on {0} parts.", [rows.length]), indicator: "green" });
				});
			},
		});
		d.show();
	};

	["PLM"].forEach((doctype) => {
		const loaded = "nexo_apply_fabric:" + doctype;
		if (window[loaded]) return;
		window[loaded] = true;
		frappe.ui.form.on(doctype, {
			refresh(frm) {
				const field = frm.get_field("parts");
				if (field && field.grid) field.grid.add_custom_button(__("Apply Fabric"), () => nexo_production.apply_fabric(frm));
			},
		});
	});
})();
