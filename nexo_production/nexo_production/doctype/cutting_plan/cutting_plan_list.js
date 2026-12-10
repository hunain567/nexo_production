frappe.listview_settings["Cutting Plan"] = {
	get_indicator: (doc) => [
		__(doc.status),
		{ Draft: "gray", Planned: "blue", "In Cutting": "orange", Completed: "green" }[doc.status],
		`status,=,${doc.status}`,
	],
};
