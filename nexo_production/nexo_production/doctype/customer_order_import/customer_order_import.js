frappe.ui.form.on("Customer Order Import", {
	setup(frm) {
		frappe.realtime.on("customer_order_import", (data) => {
			if (!frm.doc || data.name !== frm.doc.name) return;
			frm.reload_doc();
			if (data.ok) show_summary(data.summary);
			else frappe.msgprint({ title: __("Import Failed"), message: data.message, indicator: "red" });
		});
	},

	onload(frm) {
		// The Item of a fabric or accessory is chosen only from its Item Groups.
		frm.match_groups = {};
		["Fabric", "Accessory"].forEach((type) =>
			frappe
				.call({
					method: "nexo_production.nexo_production.doctype.customer_order_import.customer_order_import.match_item_groups",
					args: { material_type: type },
				})
				.then((r) => (frm.match_groups[type] = r.message || []))
		);
		frm.set_query("item", "materials", (doc, cdt, cdn) => {
			const row = locals[cdt][cdn];
			const groups = (frm.match_groups || {})[row.material_type] || [];
			return { filters: Object.assign({ disabled: 0, has_variants: 0 }, groups.length ? { item_group: ["in", groups] } : {}) };
		});
	},

	refresh(frm) {
		import_steps(frm);
		watch_reading(frm);
		if (!frm.is_new() && (frm.doc.items || []).length) {
			frm.add_custom_button(__("Order Summary"), () => open_order_summary(frm));
		}
		show_warnings(frm);
		render_summary(frm);
		check_formatters(frm);
		check_summary(frm);
		const locked = ["Approved", "Order Created", "Generating", "Completed", "Cancelled"].includes(frm.doc.status)
			|| (frm.doc.status === "Failed" && frm.doc.approved_by);
		if (locked) {
			frm.set_read_only();
			frm.disable_save();
			generation_buttons(frm);
			return;
		}
		match_buttons(frm);
		frm.fields_dict.materials.grid.add_custom_button(__("Choose Item"), () => choose_item(frm));
		frm.fields_dict.materials.grid.add_custom_button(__("Accept Top Suggestions"), () =>
			frappe.confirm(__("Use the best suggested Item for every fabric and accessory that has none? You can still change them."), () => {
				const go = () =>
					frm.call({ method: "accept_suggestions", doc: frm.doc, freeze: true }).then((r) => {
						frappe.show_alert({ message: __("{0} Items set.", [r.message || 0]), indicator: "green" });
						frm.reload_doc();
					});
				return frm.is_dirty() ? frm.save().then(go) : go();
			})
		);
		frm.fields_dict.consumption.grid.add_custom_button(__("Use Last PLM Consumption"), () => {
			const go = () =>
				frappe
					.call({
						method: "nexo_production.nexo_production.doctype.customer_order_import.calculations.use_previous_consumption",
						args: { name: frm.doc.name },
						freeze: true,
					})
					.then((r) => {
						frappe.show_alert({ message: __("{0} markers filled from the last PLM.", [r.message || 0]), indicator: "green" });
						frm.reload_doc();
					});
			return frm.is_dirty() ? frm.save().then(go) : go();
		});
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

		const missing = (frm.doc.items || []).some((r) => !r.style || !r.color || !r.size);
		if (missing) {
			frm.add_custom_button(__("Fix Missing"), () => fix_missing(frm));
		}
		if (frm.doc.plan_production) {
			frm.add_custom_button(__("Validate"), () => validate_import(frm));
			if (frm.doc.status === "Validated") {
				frm.add_custom_button(__("Approve"), () => approve(frm));
				frm.change_custom_button_type(__("Approve"), null, "primary");
			}
		} else {
			frm.add_custom_button(__("Create Customer Order"), () => create_order(frm));
			frm.change_custom_button_type(__("Create Customer Order"), null, missing || critical_checks(frm).length ? "default" : "primary");
			block_when_critical(frm, __("Create Customer Order"));
			frm.add_custom_button(__("Check"), () => validate_import(frm), __("Actions"));
		}
		if ((frm.doc.checks || []).some((c) => is_critical(c) && String(c.issue_code || "").startsWith("QTY_"))) {
			frm.add_custom_button(__("Accept Quantity Differences"), () => accept_quantity_differences(frm), __("Actions"));
		}
		if ((frm.doc.checks || []).length) {
			frm.add_custom_button(__("Show Checks"), () => show_checks(frm), __("View"));
		}
		frm.add_custom_button(__("Read Again"), () => run(frm, "extract"), __("Actions"));
		frm.add_custom_button(__("Match Again"), () => run(frm, "match"), __("Actions"));
		frm.add_custom_button(__("Save Mapping as Template"), () => save_template(frm), __("Actions"));
		frm.add_custom_button(__("Cancel Import"), () =>
			frappe.confirm(__("Cancel this import? It is kept in the history but can't be used any more."), () =>
				frm.call({ method: "cancel_import", doc: frm.doc, freeze: true }).then(() => frm.reload_doc())
			), __("Actions"));
		frm.add_custom_button(__("Remember My Matches"), () => {
			const go = () => frm.call({ method: "remember_matches", doc: frm.doc }).then(() => frm.reload_doc());
			return frm.is_dirty() ? frm.save().then(go) : go();
		}, __("Actions"));
	},

	after_save(frm) {
		// A new file is analyzed as soon as it is saved, so the user does not need another click.
		if (frm.doc.import_file && (!frm.doc.sheets || !frm.doc.sheets.length) && frm.doc.status === "Draft") {
			run(frm, "analyze");
		}
	},

	import_file(frm) {
		import_steps(frm);
		if (!frm.doc.import_file) return;
		if (frm.is_new()) {
			// Saving starts the analysis (after_save), so attaching the file is the only step needed.
			frm.save();
		} else if (frm.doc.sheets && frm.doc.sheets.length && !is_locked_status(frm)) {
			frappe.confirm(
				__("A new file is attached. Save and analyze it now? Its header rows and column mapping are detected again."),
				() => frm.save().then(() => run(frm, "analyze")),
				() => frappe.show_alert({ message: __("Not analyzed yet: the checks will stop the order until the new file is analyzed."), indicator: "orange" })
			);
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
				if (res.done && action === "analyze") {
					// After Analyze the order is reviewed in the Order Summary.
					frm.reload_doc().then(() => open_order_summary(frm));
				} else if (res.done) {
					frm.reload_doc().then(() => show_summary(res.summary));
				} else if (res.message) {
					frappe.show_alert({ message: res.message, indicator: "blue" }, 10);
					frm.__coi_reading = true;
					import_steps(frm);
					watch_reading(frm);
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
	if (s.missing) lines.push(__("{0} styles need more information; see the Styles tab.", [s.missing]));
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

const REVIEW = ["Suggested", "Ambiguous", "Missing"];

function choose_item(frm) {
	// The selected row, else the first one that still needs an Item.
	const selected = frm.fields_dict.materials.grid.get_selected_children();
	const row = selected[0] || (frm.doc.materials || []).find((r) => !r.item || REVIEW.includes(r.match_status));
	if (!row) {
		frappe.show_alert({ message: __("Every fabric and accessory has an Item."), indicator: "green" });
		return;
	}
	const suggestions = JSON.parse(row.suggestions || "[]");
	const specs = [
		row.gsm ? __("GSM {0}", [row.gsm_to && row.gsm_to != row.gsm ? row.gsm + "-" + row.gsm_to : row.gsm]) : "",
		row.width ? __("Width {0}", [row.width]) : "",
		row.composition || "",
		row.color_text ? __("Color {0}", [row.color_text]) : "",
	].filter(Boolean);

	let options = suggestions
		.map(
			(s, i) => `<tr>
				<td><input type="radio" name="suggestion" value="${frappe.utils.escape_html(s.item_code)}" ${i === 0 ? "checked" : ""}></td>
				<td><b>${frappe.utils.escape_html(s.item_code)}</b><br><span class="text-muted">${frappe.utils.escape_html(s.item_name || "")}</span></td>
				<td class="text-right">${s.score}%</td>
				<td class="text-muted small">${frappe.utils.escape_html((s.reasons || []).join(", "))}</td>
			</tr>`
		)
		.join("");
	const table = suggestions.length
		? `<table class="table table-bordered table-sm">
				<thead><tr><th></th><th>${__("Item")}</th><th class="text-right">${__("Score")}</th><th>${__("Why")}</th></tr></thead>
				<tbody>${options}</tbody></table>`
		: `<p class="text-muted">${__("No close Item was found. Search for one below, or ask for the Item to be created first.")}</p>`;

	const d = new frappe.ui.Dialog({
		title: __("Choose Item for Row #{0}", [row.idx]),
		size: "large",
		fields: [
			{
				fieldtype: "HTML",
				options: `<p><b>${frappe.utils.escape_html(row.excel_description || "")}</b></p>
					<p class="text-muted">${frappe.utils.escape_html(specs.join(" · "))} · ${__("from")} ${frappe.utils.escape_html(row.source || "")}</p>
					${table}`,
			},
			{
				fieldtype: "Link",
				fieldname: "other_item",
				label: __("Other Item"),
				options: "Item",
				description: __("Leave empty to use the item ticked above."),
				get_query: () => {
					const groups = (frm.match_groups || {})[row.material_type] || [];
					return { filters: Object.assign({ disabled: 0, has_variants: 0 }, groups.length ? { item_group: ["in", groups] } : {}) };
				},
			},
		],
		primary_action_label: __("Use Item"),
		primary_action(values) {
			const picked = values.other_item || d.$wrapper.find("input[name=suggestion]:checked").val();
			if (!picked) {
				frappe.msgprint(__("Tick a suggested item or search for another one."));
				return;
			}
			frappe.model.set_value(row.doctype, row.name, "item", picked);
			d.hide();
			frm.save().then(() => {
				const next = (frm.doc.materials || []).find((r) => !r.item || REVIEW.includes(r.match_status));
				if (next) frappe.show_alert({ message: __("Next: Row #{0} needs an Item.", [next.idx]), indicator: "orange" });
			});
		},
	});
	d.show();
}

function validate_import(frm) {
	const go = () =>
		frm.call({ method: "validate_import", doc: frm.doc, freeze: true, freeze_message: __("Checking...") }).then((r) => {
			const res = r.message || {};
			frm.reload_doc().then(() => {
				frm.scroll_to_field("checks");
				frappe.show_alert(
					res.errors
						? { message: __("{0} errors to fix, {1} warnings. See the Validation tab.", [res.errors, res.warnings]), indicator: "red" }
						: { message: __("No errors, {0} warnings. The import can be approved.", [res.warnings]), indicator: "green" },
					8
				);
			});
		});
	return frm.is_dirty() ? frm.save().then(go) : go();
}

function approve(frm) {
	frappe.confirm(
		__("Approve this import? Its rows, styles and requirements are locked; Reopen to change them."),
		() =>
			frm.call({ method: "approve", doc: frm.doc, freeze: true }).then((r) => {
				frm.reload_doc();
				if (r.message) frappe.show_alert({ message: __("Approved."), indicator: "green" });
			})
	);
}

const GENERATION = "nexo_production.nexo_production.doctype.customer_order_import.generation.";

function generation_buttons(frm) {
	const doc = frm.doc;
	const step = (method, label, message) => {
		frm.add_custom_button(label, () =>
			frappe
				.call({ method: GENERATION + method, args: { name: doc.name }, freeze: true, freeze_message: message })
				.always(() => frm.reload_doc())
		);
		frm.change_custom_button_type(label, null, "primary");
	};
	if (doc.customer_order) {
		frm.add_custom_button(__("Customer Order"), () => frappe.set_route("Form", "Customer Order", doc.customer_order), __("View"));
	}
	if (doc.status === "Failed" && doc.error_log) {
		frm.dashboard.set_headline_alert(
			__("The last run failed and nothing was kept: {0}", [frappe.utils.escape_html(doc.error_log.split("\n")[0])]),
			"red"
		);
	}
	if (doc.status === "Approved" || (doc.status === "Failed" && !doc.customer_order)) {
		const label = doc.status === "Failed" ? __("Try Again") : __("Generate Customer Order");
		step("generate", label, __("Making Teams, Styles and the Customer Order..."));
		block_when_critical(frm, label);
		frm.add_custom_button(__("Reopen"), () => frm.call({ method: "reopen", doc: doc, freeze: true }).then(() => frm.reload_doc()));
	} else if (doc.status === "Order Created" || (doc.status === "Failed" && doc.customer_order)) {
		step("create_plms", doc.status === "Failed" ? __("Try Again") : __("Create PLMs"), __("Making PLMs..."));
		if (doc.status === "Order Created") {
			frm.set_intro(__("Confirm Customer Order {0}, then click Create PLMs.", [doc.customer_order]), "blue");
		}
	}
}

function create_order(frm) {
	// Generation is confirmed in the Order Summary, which shows what will be made and the server's checks.
	const open = () => frappe.set_route("order-summary", frm.doc.name, { section: "generation" });
	return frm.is_dirty() ? frm.save().then(open) : open();
}

function create_order_in_form(frm) {
	const doc = frm.doc;
	const go = () =>
		frappe.confirm(
			__("Make a Customer Order for {0}, PO {1}: {2} rows, total qty {3}?", [
				frappe.utils.escape_html(doc.customer_name || doc.customer || __("(no customer)")),
				frappe.utils.escape_html(doc.customer_po_number || __("(no PO)")),
				(doc.items || []).length,
				doc.total_qty || 0,
			]),
			() =>
				frappe
					.call({ method: GENERATION + "generate", args: { name: doc.name }, freeze: true, freeze_message: __("Making the Customer Order...") })
					.always(() => frm.reload_doc())
		);
	return frm.is_dirty() ? frm.save().then(go) : go();
}

function fix_missing(frm) {
	const labels = { Style: __("Styles"), Color: __("Colors"), Size: __("Sizes") };
	const open = () =>
		frm.call({ method: "get_missing", doc: frm.doc }).then((r) => {
			const missing = r.message || {};
			const fields = [];
			const rows = [];
			["Style", "Color", "Size"].forEach((doctype) => {
				const values = missing[doctype] || [];
				if (!values.length) return;
				fields.push({ fieldtype: "Section Break", label: __("{0} not found", [labels[doctype]]) });
				if (doctype === "Style") {
					fields.push({
						fieldtype: "Link",
						fieldname: "dress_category",
						label: __("Dress Category for new Styles"),
						options: "Dress Category",
					});
				}
				values.forEach((text, i) => {
					const fieldname = `${doctype.toLowerCase()}_${i}`;
					rows.push({ doctype, text, fieldname });
					fields.push({
						fieldtype: "Link",
						fieldname,
						options: doctype,
						label: text,
						description: __("Same as an existing {0}? Select it. Leave empty to create \"{1}\".", [__(doctype), text]),
					});
				});
			});
			if (!rows.length) {
				frappe.show_alert({ message: __("Nothing is missing."), indicator: "green" });
				return;
			}
			const d = new frappe.ui.Dialog({
				title: __("Fix Missing"),
				size: "large",
				fields,
				primary_action_label: __("Create and Link"),
				primary_action(values) {
					const entries = rows.map((row) => ({ doctype: row.doctype, text: row.text, link: values[row.fieldname] || null }));
					frm.call({
						method: "create_missing",
						doc: frm.doc,
						args: { entries, dress_category: values.dress_category },
						freeze: true,
					}).then(() => {
						d.hide();
						frm.reload_doc();
					});
				},
			});
			d.show();
		});
	return frm.is_dirty() ? frm.save().then(open) : open();
}

// Sizes in the order a size run is read; sizes not listed follow in the order the file has them.
const SIZE_ORDER = [
	"2T", "3T", "4T", "5T", "6T", "YXXS", "YXS", "YS", "YM", "YL", "YXL", "2Y", "4Y", "6Y", "8Y", "10Y", "12Y", "14Y", "16Y",
	"XXS", "AXXS", "XS", "AXS", "XS/S", "S", "AS", "S/M", "M", "AM", "M/L", "L", "AL", "LT", "L/XL", "XL", "AXL", "XLT",
	"XL/2XL", "XXL", "2XL", "A2XL", "2XLT", "XXXL", "3XL", "A3XL", "3XLT", "4XL", "4XLT", "5XL", "6XL",
];

function render_summary(frm) {
	const field = frm.fields_dict.order_summary;
	if (!field) return;
	const items = frm.doc.items || [];
	if (!items.length) {
		field.$wrapper.empty();
		return;
	}
	const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
	const name = (link, text) => link || text || "";
	const missing = (link, text) => !link && !!text;

	const sizes = [];
	items.forEach((r) => {
		const size = name(r.size, r.size_text);
		if (size && !sizes.includes(size)) sizes.push(size);
	});
	const rank = (s) => {
		const i = SIZE_ORDER.indexOf(String(s).toUpperCase());
		return i === -1 ? SIZE_ORDER.length + sizes.indexOf(s) : i;
	};
	sizes.sort((a, b) => rank(a) - rank(b));
	const size_missing = {};
	items.forEach((r) => {
		if (missing(r.size, r.size_text)) size_missing[r.size_text] = true;
	});

	const has_team = items.some((r) => r.team || r.team_text);
	const has_colorway = items.some((r) => r.colorway);
	const groups = [];
	const by_key = {};
	items.forEach((r) => {
		const key = [name(r.style, r.style_code), r.colorway || "", name(r.color, r.color_text), name(r.team, r.team_text)].join("|");
		if (!by_key[key]) {
			by_key[key] = { row: r, qty: {}, total: 0 };
			groups.push(by_key[key]);
		}
		const size = name(r.size, r.size_text);
		by_key[key].qty[size] = (by_key[key].qty[size] || 0) + (r.qty || 0);
		by_key[key].total += r.qty || 0;
	});

	const cell = (link, text) =>
		missing(link, text)
			? `<span class="text-danger" title="${__("Not found. Click Fix Missing.")}">${esc(text)}</span>`
			: esc(name(link, text));
	const size_head = (s) =>
		size_missing[s] ? `<span class="text-danger" title="${__("Not found. Click Fix Missing.")}">${esc(s)}</span>` : esc(s);

	const totals = {};
	let grand = 0;
	const body = groups
		.map((g) => {
			const r = g.row;
			grand += g.total;
			const qty_cells = sizes
				.map((s) => {
					totals[s] = (totals[s] || 0) + (g.qty[s] || 0);
					return `<td class="text-right">${g.qty[s] ? format_number(g.qty[s], null, 0) : ""}</td>`;
				})
				.join("");
			return `<tr>
				<td>${cell(r.style, r.style_code)}</td>
				${has_colorway ? `<td>${esc(r.colorway)}</td>` : ""}
				<td>${cell(r.color, r.color_text)}</td>
				${has_team ? `<td>${esc(name(r.team, r.team_text))}${r.team_text && !r.team ? ` <span class="text-muted small">(${__("new")})</span>` : ""}</td>` : ""}
				${qty_cells}
				<td class="text-right"><b>${format_number(g.total, null, 0)}</b></td>
			</tr>`;
		})
		.join("");

	const label_cols = 2 + (has_colorway ? 1 : 0) + (has_team ? 1 : 0);
	const styles = new Set(items.map((r) => name(r.style, r.style_code))).size;
	const colors = new Set(items.map((r) => name(r.color, r.color_text))).size;
	const teams = has_team ? new Set(items.map((r) => name(r.team, r.team_text))).size : 0;
	const not_found = items.some((r) => missing(r.style, r.style_code) || missing(r.color, r.color_text) || missing(r.size, r.size_text));

	field.$wrapper.html(`
		<div class="text-muted small" style="margin-bottom: 8px">
			${__("{0} styles", [styles])} · ${__("{0} colors", [colors])}${has_team ? " · " + __("{0} teams", [teams]) : ""} ·
			${__("{0} sizes", [sizes.length])} · ${__("{0} rows", [items.length])} ·
			<b>${__("Total Qty {0}", [format_number(grand, null, 0)])}</b>
			${not_found ? ` · <span class="text-danger">${__("Red: not in the system yet")}</span>` : ""}
		</div>
		<div style="overflow-x: auto">
			<table class="table table-bordered table-sm" style="margin-bottom: 0">
				<thead>
					<tr>
						<th>${__("Style")}</th>
						${has_colorway ? `<th>${__("Colorway")}</th>` : ""}
						<th>${__("Color")}</th>
						${has_team ? `<th>${__("Team")}</th>` : ""}
						${sizes.map((s) => `<th class="text-right">${size_head(s)}</th>`).join("")}
						<th class="text-right">${__("Total")}</th>
					</tr>
				</thead>
				<tbody>${body}</tbody>
				<tfoot>
					<tr>
						<th colspan="${label_cols}">${__("Total")}</th>
						${sizes.map((s) => `<th class="text-right">${format_number(totals[s] || 0, null, 0)}</th>`).join("")}
						<th class="text-right">${format_number(grand, null, 0)}</th>
					</tr>
				</tfoot>
			</table>
		</div>`);
}

frappe.ui.form.on("Customer Order Import Mapping", {
	target(frm, cdt, cdn) {
		// A column set by hand is learned for the customer's next file when the Customer Order is made.
		frappe.model.set_value(cdt, cdn, "source", "Manual");
	},
	size(frm, cdt, cdn) {
		frappe.model.set_value(cdt, cdn, "source", "Manual");
	},
});

// ------------------------------------------------------------------ Matches

const MATCH_COLORS = {
	"Exact Match": "green",
	"High Confidence": "green",
	"Medium Confidence": "orange",
	"Low Confidence": "orange",
	"Ambiguous": "red",
	"No Match": "gray",
};
const DECISION_COLORS = {
	"Linked by Rule": "green",
	"Confirmed": "blue",
	"Suggested": "orange",
	"Rejected": "red",
	"Left Unmatched": "gray",
	"Not Found": "red",
};

function match_buttons(frm) {
	const grid = frm.fields_dict.matches && frm.fields_dict.matches.grid;
	if (!grid) return;
	// Match and Decision are shown as coloured labels, so a long list can be scanned quickly.
	[["category", MATCH_COLORS], ["decision", DECISION_COLORS]].forEach(([field, colors]) => {
		const df = frappe.meta.get_docfield("Customer Order Import Match", field, frm.doc.name);
		if (df) {
			df.formatter = (value) =>
				value ? `<span class="indicator-pill ${colors[value] || "gray"}">${__(value)}</span>` : "";
		}
	});
	grid.add_custom_button(__("Confirm"), () => decide(frm, "Confirmed"));
	grid.add_custom_button(__("Choose Record"), () => choose_record(frm));
	grid.add_custom_button(__("Reject"), () => decide(frm, "Rejected"));
	grid.add_custom_button(__("Leave Unmatched"), () => decide(frm, "Left Unmatched"));
}

function selected_matches(frm) {
	const rows = frm.fields_dict.matches.grid.get_selected_children();
	if (!rows.length) {
		frappe.msgprint(__("Tick the lines in Matches first."));
		return null;
	}
	return rows;
}

function decide(frm, decision, link) {
	const rows = selected_matches(frm);
	if (!rows) return;
	const go = () =>
		frm.call({
			method: "decide_matches",
			doc: frm.doc,
			args: { names: rows.map((r) => r.name), decision, link: link || null },
			freeze: true,
		}).then((r) => {
			frappe.show_alert({ message: __("{0} lines: {1}.", [(r.message || {}).decided || 0, __(decision)]), indicator: "green" });
			frm.reload_doc();
		});
	return frm.is_dirty() ? frm.save().then(go) : go();
}

function choose_record(frm) {
	const rows = selected_matches(frm);
	if (!rows) return;
	const kinds = [...new Set(rows.map((r) => r.match_for))];
	if (kinds.length > 1) {
		frappe.msgprint(__("Choose a record for lines of one kind at a time (Style, Team, Color or Size)."));
		return;
	}
	const first = rows[0];
	const dialog = new frappe.ui.Dialog({
		title: __("Choose {0}", [__(kinds[0])]),
		fields: [
			{ fieldtype: "HTML", options: `<p>${__("Text in file")}: <b>${frappe.utils.escape_html(rows.map((r) => r.text_in_file).join(", "))}</b></p>` + (first.alternatives ? `<p class="text-muted">${__("Other records that could fit")}: ${frappe.utils.escape_html(first.alternatives)}</p>` : "") },
			{ fieldname: "link", fieldtype: "Link", options: kinds[0], label: __(kinds[0]), reqd: 1, default: first.proposed },
		],
		primary_action_label: __("Confirm"),
		primary_action(values) {
			dialog.hide();
			decide(frm, "Confirmed", values.link);
		},
	});
	dialog.show();
}

// ------------------------------------------------------------------ checks (Phase 5)
// The form only shows the checks; Generate checks everything again on the server.

const LEVEL_COLOR = { Critical: "red", Error: "red", Warning: "orange", Info: "blue" };

function is_critical(c) {
	return c.level === "Critical" || c.level === "Error";
}

function critical_checks(frm) {
	return (frm.doc.checks || []).filter(is_critical);
}

function block_when_critical(frm, label) {
	const critical = critical_checks(frm);
	const button = frm.custom_buttons && frm.custom_buttons[label];
	if (!button || !critical.length) return;
	button.prop("disabled", true).attr("title", __("{0} critical checks must be solved first.", [critical.length]));
}

function go_to_row(frm, check) {
	const row = (frm.doc.items || []).find((r) => r.idx === cint(check.item_row));
	if (!row) {
		frm.scroll_to_field("checks");
		return;
	}
	frm.scroll_to_field("items");
	const grid_row = frm.fields_dict.items.grid.get_row(row.name);
	if (grid_row) {
		grid_row.wrapper.addClass("highlight");
		setTimeout(() => grid_row.wrapper.removeClass("highlight"), 3000);
	}
}

function check_summary(frm) {
	const checks = frm.doc.checks || [];
	if (!checks.length || ["Order Created", "Completed", "Cancelled"].includes(frm.doc.status)) return;
	const critical = critical_checks(frm);
	const warnings = checks.filter((c) => c.level === "Warning").length;
	if (!critical.length) {
		frm.dashboard.set_headline_alert(__("No critical checks, {0} warnings. The Customer Order can be made.", [warnings]), "green");
		return;
	}
	const first = critical[0];
	const where = [first.sheet, first.cell, first.item_row ? __("Row #{0}", [first.item_row]) : ""].filter(Boolean).join(" ");
	frm.dashboard.set_headline_alert(
		`<span>${__("{0} critical, {1} warnings. The Customer Order can't be made yet.", [critical.length, warnings])}<br>
		${frappe.utils.escape_html(first.message)} ${where ? `(${frappe.utils.escape_html(where)})` : ""}</span>
		<button class="btn btn-xs btn-default coi-go-row" style="margin-left:8px">${__("Go to Row")}</button>
		<button class="btn btn-xs btn-default coi-all-checks" style="margin-left:4px">${__("Show Checks")}</button>`,
		"red"
	);
	frm.dashboard.$wrapper.find(".coi-go-row").on("click", () => go_to_row(frm, first));
	frm.dashboard.$wrapper.find(".coi-all-checks").on("click", () => show_checks(frm));
}

function show_checks(frm) {
	const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
	const d = new frappe.ui.Dialog({
		title: __("Checks"),
		size: "extra-large",
		fields: [
			{ fieldname: "level", label: __("Level"), fieldtype: "Select", options: ["", "Critical", "Warning", "Info"].join("\n"),
				change: () => draw() },
			{ fieldtype: "Column Break" },
			{ fieldname: "category", label: __("Category"), fieldtype: "Select",
				options: ["", "Reading", "Matching", "Checking the Order"].join("\n"), change: () => draw() },
			{ fieldtype: "Section Break" },
			{ fieldname: "list", fieldtype: "HTML" },
		],
	});
	const draw = () => {
		const level = d.get_value("level");
		const category = d.get_value("category");
		const rows = (frm.doc.checks || []).filter(
			(c) => (!level || c.level === level || (level === "Critical" && c.level === "Error")) && (!category || c.category === category)
		);
		const body = rows
			.map(
				(c, i) => `<tr>
				<td><span class="indicator-pill ${LEVEL_COLOR[c.level] || "gray"}">${esc(__(c.level))}</span></td>
				<td>${esc(c.issue_code)}</td>
				<td>${esc(c.message)}${c.action ? `<div class="text-muted small">${esc(c.action)}</div>` : ""}</td>
				<td>${esc([c.sheet, c.cell].filter(Boolean).join(" "))}</td>
				<td>${esc(c.expected)}</td><td>${esc(c.actual)}</td>
				<td>${c.item_row ? `<button class="btn btn-xs btn-default" data-i="${i}">${__("Row #{0}", [c.item_row])}</button>` : ""}</td>
			</tr>`
			)
			.join("");
		const html = $(`<table class="table table-bordered table-sm small">
			<thead><tr><th>${__("Level")}</th><th>${__("Code")}</th><th>${__("Message")}</th><th>${__("Cell")}</th>
			<th>${__("Expected")}</th><th>${__("Actual")}</th><th></th></tr></thead>
			<tbody>${body || `<tr><td colspan="7" class="text-muted">${__("No checks")}</td></tr>`}</tbody></table>`);
		html.find("button[data-i]").on("click", function () {
			d.hide();
			go_to_row(frm, rows[cint($(this).attr("data-i"))]);
		});
		d.fields_dict.list.$wrapper.empty().append(html);
	};
	draw();
	d.show();
}

function accept_quantity_differences(frm) {
	const qty = critical_checks(frm).filter((c) => String(c.issue_code || "").startsWith("QTY_"));
	frappe.prompt(
		[
			{ fieldtype: "HTML", options: `<p>${__("These quantities differ from the file's own totals:")}</p><ul>${qty
				.map((c) => `<li>${frappe.utils.escape_html(c.message)}</li>`)
				.join("")}</ul>` },
			{ fieldname: "reason", label: __("Reason"), fieldtype: "Small Text", reqd: 1 },
		],
		(values) =>
			frm.call({ method: "accept_quantity_differences", doc: frm.doc, args: { reason: values.reason }, freeze: true })
				.then(() => frm.reload_doc()),
		__("Accept Quantity Differences"),
		__("Accept")
	);
}

function check_formatters(frm) {
	const df = frappe.meta.get_docfield("Customer Order Import Check", "level", frm.doc.name);
	if (df) {
		df.formatter = (value) =>
			value ? `<span class="indicator-pill ${LEVEL_COLOR[value] || "gray"}">${frappe.utils.escape_html(__(value))}</span>` : "";
	}
}

function open_order_summary(frm) {
	frappe.set_route("order-summary", frm.doc.name);
}

// ------------------------------------------------------------------ steps of an import (Phase 6)
// Where the import stands, shown from what the server saved on it; each step's button runs the
// import's own method or opens the Order Summary.

const IMPORT_STEP_CSS = `
.coi-steps { display: flex; flex-wrap: wrap; gap: 1px; background: var(--border-color);
	border: 1px solid var(--border-color); border-radius: 8px; overflow: hidden; margin-bottom: 12px; }
.coi-step { flex: 1 1 200px; min-width: 0; background: var(--card-bg); padding: 10px 14px; display: grid; grid-template-columns: 24px minmax(0, 1fr);
	gap: 2px 10px; align-content: start; min-height: 64px; }
.coi-step .n { width: 22px; height: 22px; border-radius: 50%; border: 1px solid var(--border-color); display: inline-flex;
	align-items: center; justify-content: center; font-size: 11px; font-weight: 600; color: var(--text-muted); grid-row: span 3; }
.coi-step .t { font-weight: 600; font-size: 13px; color: var(--text-muted); }
.coi-step .d { font-size: 12px; color: var(--text-muted); overflow-wrap: anywhere; }
.coi-step .a { margin-top: 6px; }
.coi-step.done .n { background: var(--green-500, #2c9f5a); border-color: transparent; color: #fff; }
.coi-step.done .t { color: var(--text-color); }
.coi-step.current { box-shadow: inset 0 2px 0 var(--primary); }
.coi-step.current .n { border-color: var(--primary); color: var(--primary); }
.coi-step.current .t { color: var(--text-color); }
.coi-step.failed .n { background: var(--red-500, #e03636); border-color: transparent; color: #fff; }
.coi-step.failed .t { color: var(--red-600, #c4320a); }
.coi-step .spin { display: inline-block; width: 10px; height: 10px; margin-right: 6px; border: 2px solid var(--border-color);
	border-top-color: var(--primary); border-radius: 50%; animation: coi-spin .8s linear infinite; vertical-align: -1px; }
@keyframes coi-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .coi-step .spin { animation: none; } }
/* rows of steps always fill the width: no empty cell at any width */
@media (max-width: 640px) {
	.coi-step { flex-basis: 100%; }
	.coi-step:not(.current):not(.failed) { min-height: 0; padding: 6px 12px; }
	.coi-step:not(.current):not(.failed) .d { display: none; }
}`;

function is_locked_status(frm) {
	return ["Approved", "Order Created", "Generating", "Completed", "Cancelled"].includes(frm.doc.status);
}

function import_steps(frm) {
	if (!document.getElementById("coi-step-css")) {
		$(`<style id="coi-step-css">${IMPORT_STEP_CSS}</style>`).appendTo("head");
	}
	const doc = frm.doc;
	frm.$wrapper.find(".coi-steps").remove();
	if (doc.status === "Cancelled") return;
	const items = doc.items || [];
	const open = (doc.matches || []).filter((m) => ["Suggested", "Not Found"].includes(m.decision)).length;
	const unlinked = items.filter((r) => !r.style || !r.color || !r.size).length;
	const checks = doc.checks || [];
	const critical = checks.filter((c) => c.level === "Critical" || c.level === "Error").length;
	const reading = frm.__coi_reading;
	const made = !!doc.customer_order;
	const failed = doc.status === "Failed" && !made;
	const steps = [
		{
			key: "file", title: __("Attach File"), done: !!doc.import_file,
			text: doc.import_file ? frappe.utils.escape_html(doc.file_name || doc.import_file.split("/").pop()) : __("Drop the customer's .xlsx or .xls file on Excel File below, or click Attach."),
		},
		{
			key: "analyze", title: __("Analyze"), done: !!items.length && !reading,
			text: reading ? `<span class="spin"></span>${__("Reading the file in the background...")}`
				: items.length ? __("{0} rows, {1} pieces from {2} sheets", [items.length, format_number(doc.total_qty || 0, null, 0), (doc.sheets || []).filter((r) => r.include).length])
				: doc.import_file ? __("Read the sheets, header rows and quantities.") : __("After the file is attached."),
			action: doc.import_file && !items.length && !reading && !frm.is_new() ? [__("Analyze File"), () => run(frm, "analyze")] : null,
		},
		{
			key: "match", title: __("Review Matches"), done: !!items.length && !unlinked,
			text: !items.length ? __("Styles, colors, sizes and teams are linked to records.")
				: unlinked ? __("{0} rows not linked; {1} texts to review", [unlinked, open]) : __("All rows are linked."),
			action: items.length && unlinked ? [__("Review Matches"), () => frappe.set_route("order-summary", doc.name, { section: "matching" })] : null,
		},
		{
			key: "check", title: __("Check"), done: !!items.length && !!checks.length && !critical,
			text: !items.length ? __("Duplicates, quantities and the file are checked.")
				: !checks.length ? __("Not checked yet.") : critical ? __("{0} critical checks open", [critical]) : __("No critical checks."),
			action: items.length ? [__("Order Summary"), () => frappe.set_route("order-summary", doc.name, { section: critical ? "validation" : "overview" })] : null,
		},
		{
			key: "generate", title: __("Generate"), done: made, failed,
			text: made ? __("Customer Order {0}", [`<a href="/app/customer-order/${encodeURIComponent(doc.customer_order)}">${frappe.utils.escape_html(doc.customer_order)}</a>`])
				: failed ? __("Failed, nothing was kept: {0}", [frappe.utils.escape_html((doc.error_log || "").split("\n")[0])])
				: __("A Draft Customer Order, after a last confirmation."),
			action: !made && items.length && !doc.plan_production ? [failed ? __("Try Again") : __("Generate"), () => create_order(frm)] : null,
		},
	];
	const current = steps.findIndex((st) => !st.done);
	const $el = $(`<div class="coi-steps" role="list" aria-label="${__("Import steps")}"></div>`);
	steps.forEach((st, i) => {
		const state = st.failed ? "failed" : st.done ? "done" : i === current ? "current" : "";
		const $s = $(`<div class="coi-step ${state}" role="listitem" ${i === current ? 'aria-current="step"' : ""}>
			<span class="n" aria-hidden="true">${st.done ? "✓" : st.failed ? "!" : i + 1}</span>
			<span class="t">${st.title}<span class="sr-only"> — ${st.failed ? __("failed") : st.done ? __("done") : i === current ? __("current step") : __("to do")}</span></span>
			<span class="d">${st.text}</span></div>`);
		if (st.action && (i === current || st.failed)) {
			$(`<div class="a"><button class="btn btn-xs ${i === current ? "btn-primary" : "btn-default"}">${st.action[0]}</button></div>`)
				.appendTo($s).find("button").on("click", st.action[1]);
		}
		$el.append($s);
	});
	frm.$wrapper.find(".form-layout").first().before($el);
}

function watch_reading(frm) {
	// A large file is read in a background job. The realtime event reloads the form when it ends; where
	// realtime is not running, the reading state is asked for every 5 seconds instead.
	clearTimeout(frm.__coi_poll);
	if (frm.is_new()) return;
	const check = () =>
		frappe
			.xcall("nexo_production.nexo_production.doctype.customer_order_import.customer_order_import.reading_state", { name: frm.doc.name })
			.then((r) => {
				const was = frm.__coi_reading;
				frm.__coi_reading = !!r.reading;
				if (r.reading) {
					import_steps(frm);
					// a second read can't start while this one runs (the server refuses it too)
					[__("Analyze File"), __("Read Again"), __("Match Again")].forEach((label) => {
						const $b = frm.custom_buttons && frm.custom_buttons[label];
						$b && $b.prop("disabled", true).attr("title", __("The file is being read."));
					});
					frm.__coi_poll = setTimeout(check, 5000);
				} else if (was) {
					frm.reload_doc().then(() => {
						// The job ended: with rows it worked; without any, it stopped before saving a result.
						if (!(frm.doc.items || []).length) {
							frappe.msgprint({
								title: __("Reading Stopped"),
								indicator: "red",
								message:
									(frm.doc.error_log ? frappe.utils.escape_html(frm.doc.error_log.split("\n")[0]) + "<br><br>" : "") +
									__("The file was not read and nothing was saved. The details are in the {0}. Click Analyze File to try again.", [
										`<a href="/app/error-log">${__("Error Log")}</a>`,
									]),
							});
						} else if (frm.doc.status !== "Failed") {
							open_order_summary(frm);
						}
					});
				}
			});
	if (frm.__coi_reading || frm.__coi_check_once !== frm.doc.name) {
		frm.__coi_check_once = frm.doc.name;
		check();
	}
}
