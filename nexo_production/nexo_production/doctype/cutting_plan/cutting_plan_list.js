frappe.listview_settings["Cutting Plan"] = {
	get_indicator: (doc) => [
		__(doc.status),
		{ Planned: "blue", "In Cutting": "orange", Completed: "green" }[doc.status] || "gray",
		`status,=,${doc.status}`,
	],
};
