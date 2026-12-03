frappe.query_reports["Daily Production"] = {
	filters: [
		{ fieldname: "customer_po", label: __("Customer PO"), fieldtype: "Data" },
		{ fieldname: "from_date", label: __("From Date"), fieldtype: "Date", default: frappe.datetime.get_today(), reqd: 1 },
		{ fieldname: "to_date", label: __("To Date"), fieldtype: "Date", default: frappe.datetime.get_today(), reqd: 1 },
		{ fieldname: "size", label: __("Size"), fieldtype: "Link", options: "Size" },
		{ fieldname: "color", label: __("Color"), fieldtype: "Link", options: "Color" },
		{ fieldname: "style", label: __("Style"), fieldtype: "Link", options: "Style" },
		{ fieldname: "operation", label: __("Operation"), fieldtype: "Link", options: "Operation" },
		{ fieldname: "team", label: __("Team"), fieldtype: "Link", options: "Team" },
		{ fieldname: "customer", label: __("Customer"), fieldtype: "Link", options: "Customer" },
	],
	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (data && data.is_total) return `<b>${value}</b>`;
		if (column.fieldname === "ticket" && data && data.ticket) {
			const dt = String(data.ticket).startsWith("MPT") ? "master-production-tool" : "cutting-entry";
			return `<a href="/app/${dt}/${encodeURIComponent(data.ticket)}">${value}</a>`;
		}
		if (column.fieldname === "balance_qty" && data && data.balance_qty > 0) return `<span style="color:#d97706">${value}</span>`;
		return value;
	},
};
