frappe.listview_settings["Customer Order Import"] = {
	add_fields: ["status"],
	get_indicator(doc) {
		const colors = {
			Draft: "gray",
			Extracted: "blue",
			Matched: "blue",
			Validated: "purple",
			Approved: "purple",
			"Order Created": "orange",
			Generating: "orange",
			Completed: "green",
			Failed: "red",
			Cancelled: "red",
		};
		return [__(doc.status), colors[doc.status] || "gray", "status,=," + doc.status];
	},
};
