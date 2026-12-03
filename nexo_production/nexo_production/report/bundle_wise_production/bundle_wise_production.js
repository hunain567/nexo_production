frappe.query_reports["Bundle Wise Production"] = {
	filters: [
		{ fieldname: "customer_po", label: __("Customer PO"), fieldtype: "Data" },
		{ fieldname: "customer_order", label: __("Customer Order"), fieldtype: "Link", options: "Customer Order" },
		{ fieldname: "customer", label: __("Customer"), fieldtype: "Link", options: "Customer" },
		{ fieldname: "style", label: __("Style"), fieldtype: "Link", options: "Style" },
		{ fieldname: "color", label: __("Color"), fieldtype: "Link", options: "Color" },
		{ fieldname: "size", label: __("Size"), fieldtype: "Link", options: "Size" },
		{ fieldname: "team", label: __("Team"), fieldtype: "Link", options: "Team" },
		{ fieldname: "status", label: __("Status"), fieldtype: "Select", options: "\nCut\nIn Production\nCompleted" },
		{ fieldname: "now_at", label: __("Waiting At"), fieldtype: "Link", options: "Operation" },
		{ fieldname: "cutting_entry", label: __("Cutting Entry"), fieldtype: "Link", options: "Cutting Entry" },
		{ fieldname: "from_date", label: __("Cut From"), fieldtype: "Date" },
		{ fieldname: "to_date", label: __("Cut To"), fieldtype: "Date" },
		{ fieldname: "late_only", label: __("Only Late Bundles"), fieldtype: "Check" },
	],
	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (!data) return value;
		const f = column.fieldname;
		if (f === "status") {
			const c = { Completed: "#16a34a", "In Production": "#d97706", Cut: "#2a78d6" }[data.status] || "#6b7280";
			return `<span style="color:${c};font-weight:600">${value}</span>`;
		}
		if (f === "now_at" && data.now_at) {
			const c = data.status === "Completed" ? "#16a34a" : "#25826b";
			return `<span style="background:${c}1a;color:${c};padding:1px 8px;border-radius:10px;font-weight:600">${value}</span>`;
		}
		if (f.startsWith("op_")) {
			if (!data[f]) return `<span style="color:#9ca3af">-</span>`;
			return `<span style="color:#16a34a">✔</span> ${frappe.datetime.str_to_user(data[f]).slice(0, 16)}`;
		}
		if (f === "days_waiting" && data.days_waiting > 3) return `<span style="color:#dc2626;font-weight:600">${value}</span>`;
		return value;
	},
};
