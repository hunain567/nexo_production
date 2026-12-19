frappe.ui.form.on("PLM", {
	customer_order: (frm) => reload_quantities(frm),
	style: (frm) => reload_quantities(frm),
	route(frm) {
		frm.call("load_route_operations").then(() => frm.refresh_field("operations"));
	},
	extra_percent(frm) {
		const factor = 1 + (frm.doc.extra_percent || 0) / 100;
		(frm.doc.quantities || []).forEach((row) => {
			row.planned_qty = Math.floor(row.order_qty * factor + 0.5);
		});
		frm.refresh_field("quantities");
		frm.set_value(
			"total_planned_qty",
			(frm.doc.quantities || []).reduce((s, r) => s + r.planned_qty, 0)
		);
		render_qty_matrix(frm);
	},
	image: (frm) => plm_image_preview(frm),
	refresh(frm) {
		compact_plm_header(frm);
		// the left sidebar starts closed so the PLM gets the full width; the toggle next to the title opens it
		if (!frm.sidebar_closed_once && !(frappe.utils.is_xs() || frappe.utils.is_sm())) {
			frm.sidebar_closed_once = true;
			frm.page.wrapper.find(".layout-side-section").hide();
			frm.page.update_sidebar_icon();
		}
		render_qty_matrix(frm);
		frm.set_df_property("markers", "cannot_add_rows", true);
		frm.set_df_property("marker_colors", "cannot_add_rows", true);
		const grid = frm.fields_dict.markers.grid;
		if (!grid.load_markers_button) {
			grid.load_markers_button = grid.add_custom_button(__("Load Markers"), () =>
				frm.call("load_markers").then(() => frm.refresh_fields())
			);
		}
		render_sku_summary(frm);
		render_bom_list(frm);
		if (!frm.is_new()) frm.add_custom_button(__("Print"), () => print_plm_sheet(frm));
		// Style menu: Get Style Data first, then the Save as options
		if (frm.doc.docstatus === 0 && frm.doc.style) {
			frm.add_custom_button(__("Get Style Data"), () => get_style_data(frm), __("Style"));
		}
		if (!frm.is_new()) {
			// everything this PLM makes, in the order it is made
			const create = __("Create");
			frm.add_custom_button(__("SKUs"), () => run_plm_job(frm, "create_skus"), create);
			if ((frm.doc.skus || []).length) {
				frm.add_custom_button(__("BOMs"), () => run_plm_job(frm, "create_boms"), create);
			}
			frm.add_custom_button(
				__("Cutting Plan"),
				() => void new nexo_production.CuttingPlanDialog({ customer_order: frm.doc.customer_order, plm: frm.doc.name }),
				create
			);
			if ((frm.doc.parts || []).length || (frm.doc.accessories || []).length) {
				frm.add_custom_button(__("Purchase Order"), () => new nexo_production.PurchaseDialog(frm), create);
			}
			save_as_buttons(frm);
			check_order_revision(frm);
			if (frm.doc.customer_order) {
				frm.page.add_menu_item(__("Open Customer Order"), () =>
					frappe.set_route("Form", "Customer Order", frm.doc.customer_order)
				);
			}
		}
	},
});

// The PLM Order Sheet, straight to the print window.
function print_plm_sheet(frm) {
	if (frm.is_dirty()) return void frappe.msgprint(__("Save first."));
	const args = new URLSearchParams({
		doctype: frm.doctype,
		name: frm.doc.name,
		format: "PLM Order Sheet",
		no_letterhead: 1,
		trigger_print: 1,
	});
	window.open(`/printview?${args}`, "_blank");
}

// What was entered here, kept for the next order.
function save_as_buttons(frm) {
	if (!(frm.doc.parts || []).length) return;
	const group = __("Style");
	if (frappe.model.can_write("Style")) frm.add_custom_button(__("Save as Style Data"), () => save_to_style(frm), group);
	if (((frm.doc.accessories || []).length || (frm.doc.packing_items || []).length) && frappe.model.can_create("Customer Accessories")) {
		frm.add_custom_button(__("Save as Customer Accessories"), () => save_customer_accessories(frm), group);
	}
}

function save_to_style(frm) {
	if (frm.is_dirty()) return void frappe.msgprint(__("Save the PLM first."));
	const style = frappe.utils.escape_html(frm.doc.style);
	frappe.confirm(__("Replace the parts, consumption, accessories, packing and route of style {0} with those of this PLM? The next order of the style starts with them.", [style]), () => {
		frappe
			.call({ method: "nexo_production.nexo_production.doctype.plm.style_loader.save_to_style", args: { plm: frm.doc.name }, freeze: true })
			.then(() => frappe.show_alert({ message: __("Saved in style {0}.", [style]), indicator: "green" }));
	});
}

function save_customer_accessories(frm) {
	if (frm.is_dirty()) return void frappe.msgprint(__("Save the PLM first."));
	const options = (table) => {
		const seen = {};
		(frm.doc[table] || []).forEach((r) => r.item && (seen[r.item] = r.item_name || r.item));
		return Object.keys(seen).map((item) => ({ value: item, label: frappe.utils.escape_html(seen[item]) }));
	};
	const d = new frappe.ui.Dialog({
		title: __("Customer Accessories"),
		fields: [
			{ fieldtype: "HTML", options: `<p class="text-muted">${__("Select what {0} wants on every style, like labels, hang tags and polybags.", [frappe.utils.escape_html(frm.doc.customer)])}</p>` },
			{ fieldname: "accessories", fieldtype: "MultiCheck", label: __("Accessories"), columns: 2, options: options("accessories") },
			{ fieldname: "packing_items", fieldtype: "MultiCheck", label: __("Packing Items"), columns: 2, options: options("packing_items") },
		].filter((f) => f.fieldtype !== "MultiCheck" || f.options.length),
		primary_action_label: __("Save"),
		primary_action(values) {
			const accessories = values.accessories || [], packing_items = values.packing_items || [];
			if (!accessories.length && !packing_items.length) return frappe.msgprint(__("Select at least one item."));
			d.hide();
			frappe
				.call({
					method: "nexo_production.nexo_production.doctype.plm.style_loader.save_customer_accessories",
					args: { plm: frm.doc.name, accessories, packing_items },
					freeze: true,
				})
				.then((r) => frappe.show_alert({ message: __("Saved for {0}. New PLMs of this customer start with them.", [frappe.utils.escape_html(r.message)]), indicator: "green" }));
		},
	});
	d.show();
}

function reload_quantities(frm) {
	if (frm.doc.customer_order && frm.doc.style && frm.is_new()) {
		frm.call("load_quantities").then(() => {
			frm.refresh_fields();
			render_qty_matrix(frm);
		});
	}
}

// Color x Size table: each cell shows order qty, with planned qty below it when there is an extra %.
function render_qty_matrix(frm) {
	const rows = frm.doc.quantities || [];
	const wrapper = frm.get_field("qty_matrix").$wrapper;
	if (!rows.length) {
		wrapper.html("");
		return;
	}

	const sizes = [...new Set(rows.map((r) => r.size))];
	const colors = [...new Set(rows.map((r) => [r.color, r.colorway || "", r.team || ""].join("|")))];
	const cell = {};
	const add = (key, r) => {
		cell[key] = cell[key] || { order: 0, planned: 0 };
		cell[key].order += r.order_qty || 0;
		cell[key].planned += r.planned_qty || 0;
	};
	rows.forEach((r) => {
		const c = [r.color, r.colorway || "", r.team || ""].join("|");
		add(c + "::" + r.size, r);
		add(c + "::total", r);
		add("total::" + r.size, r);
		add("total::total", r);
	});

	// planned qty only when there is an extra %
	const with_planned = flt(frm.doc.extra_percent) > 0 || rows.some((r) => (r.planned_qty || 0) !== (r.order_qty || 0));
	const show = (key, bold) => {
		const v = cell[key];
		if (!v) return `<td class="text-right text-muted">-</td>`;
		const style = bold ? "font-weight:600" : "";
		const planned = with_planned ? `<div class="text-muted small">${v.planned}</div>` : "";
		return `<td class="text-right" style="${style}">${v.order}${planned}</td>`;
	};

	let html = `<div class="text-muted small" style="margin-bottom:6px">${with_planned ? __("Order qty, with planned qty below") : __("Order qty")}</div>
		<div style="overflow-x:auto"><table class="table table-bordered table-sm" style="margin:0">
		<thead><tr><th>${__("Color")}</th><th>${__("Colorway")}</th><th>${__("Team")}</th>`;
	sizes.forEach((s) => (html += `<th class="text-right">${frappe.utils.escape_html(s)}</th>`));
	html += `<th class="text-right">${__("Total")}</th></tr></thead><tbody>`;
	colors.forEach((c) => {
		const [color, colorway, team] = c.split("|").map(frappe.utils.escape_html);
		html += `<tr><td><b>${color}</b></td><td>${colorway}</td><td>${team}</td>`;
		sizes.forEach((s) => (html += show(c + "::" + s)));
		html += show(c + "::total", true) + "</tr>";
	});
	html += `<tr style="background:var(--subtle-fg)"><td colspan="3"><b>${__("Total")}</b></td>`;
	sizes.forEach((s) => (html += show("total::" + s, true)));
	html += show("total::total", true) + "</tr></tbody></table></div>";
	wrapper.html(html);
}

// Operation | Type | No of SKU, in route order.
function render_sku_summary(frm) {
	const wrapper = frm.get_field("sku_summary").$wrapper;
	const rows = frm.doc.skus || [];
	if (!rows.length) {
		wrapper.html(`<div class="text-muted small">${__("Click Create > SKUs when the PLM is complete.")}</div>`);
		return;
	}
	const count = {};
	const type = {};
	rows.forEach((r) => {
		count[r.operation] = (count[r.operation] || 0) + 1;
		type[r.operation] = r.operation_type || "";
	});
	let html = `<table class="table table-bordered table-sm" style="margin:0;max-width:480px">
		<thead><tr><th>${__("Operation")}</th><th>${__("Type")}</th><th class="text-right">${__("No of SKU")}</th></tr></thead><tbody>`;
	Object.keys(count).forEach((op) => {
		html += `<tr><td>${frappe.utils.escape_html(op)}</td><td>${frappe.utils.escape_html(type[op])}</td><td class="text-right">${count[op]}</td></tr>`;
	});
	html += `<tr><td colspan="2"><b>${__("Total")}</b></td><td class="text-right"><b>${rows.length}</b></td></tr></tbody></table>`;
	wrapper.html(html);
}

// BOM tab: per operation how many SKUs have a BOM, then every SKU with its BOM.
function render_bom_list(frm) {
	const wrapper = frm.get_field("bom_list").$wrapper;
	const rows = frm.doc.skus || [];
	if (!rows.length) {
		wrapper.html(`<div class="text-muted small">${__("Click Create > SKUs, then Create > BOMs.")}</div>`);
		return;
	}
	const esc = frappe.utils.escape_html;
	const ops = {};
	rows.forEach((r) => {
		ops[r.operation] = ops[r.operation] || { skus: 0, boms: 0 };
		ops[r.operation].skus += 1;
		if (r.bom) ops[r.operation].boms += 1;
	});
	const made = rows.filter((r) => r.bom).length;
	let html = `<table class="table table-bordered table-sm" style="max-width:520px">
		<thead><tr><th>${__("Operation")}</th><th class="text-right">${__("SKUs")}</th><th class="text-right">${__("BOMs")}</th></tr></thead><tbody>`;
	Object.keys(ops).forEach((op) => {
		const o = ops[op];
		const color = o.boms === o.skus ? "" : "color:var(--red-600)";
		html += `<tr><td>${esc(op)}</td><td class="text-right">${o.skus}</td><td class="text-right" style="${color}">${o.boms}</td></tr>`;
	});
	html += `<tr><td><b>${__("Total")}</b></td><td class="text-right"><b>${rows.length}</b></td><td class="text-right"><b>${made}</b></td></tr></tbody></table>`;

	html += `<div style="overflow-x:auto"><table class="table table-bordered table-sm" style="margin:0">
		<thead><tr><th>#</th><th>${__("Operation")}</th><th>${__("SKU")}</th><th>${__("Item Name")}</th>
		<th class="text-right">${__("Qty")}</th><th>${__("UOM")}</th><th>${__("BOM")}</th></tr></thead><tbody>`;
	rows.forEach((r, i) => {
		const bom = r.bom
			? `<a href="/app/bom/${encodeURIComponent(r.bom)}">${esc(r.bom)}</a>`
			: `<span style="color:var(--red-600)">${__("Not made")}</span>`;
		html += `<tr><td>${i + 1}</td><td>${esc(r.operation)}</td><td>${esc(r.item)}</td><td>${esc(r.item_name || "")}</td>
			<td class="text-right">${format_number(r.qty, null, 2)}</td><td>${esc(r.uom || "")}</td><td>${bom}</td></tr>`;
	});
	html += "</tbody></table></div>";
	wrapper.html(html);
}

// Red note and a Sync button when the Customer Order was revised after this PLM was last synced.
function check_order_revision(frm) {
	frappe.db.get_value("Customer Order", frm.doc.customer_order, "revision").then((r) => {
		const revision = (r.message && r.message.revision) || 0;
		if (revision <= (frm.doc.order_revision || 0)) return;
		frm.dashboard.set_headline_alert(
			__("Customer Order is at Revision {0}; this PLM follows Revision {1}. Click Sync from Order.", [
				revision,
				frm.doc.order_revision || 0,
			]),
			"red"
		);
		frm.add_custom_button(__("Sync from Order"), () =>
			frm.call({ method: "sync_from_order", doc: frm.doc, freeze: true }).then((res) => {
				frappe.msgprint(res.message);
				frm.reload_doc();
			})
		);
	});
}


// Get Style Data: copy route, parts, markers, marker colors, accessories and packing from the Style.

function get_style_data(frm) {
	frappe
		.call({
			method: "nexo_production.nexo_production.doctype.plm.style_loader.get_style_data",
			args: { style: frm.doc.style },
			freeze: true,
			freeze_message: __("Loading Style data..."),
		})
		.then((r) => {
			const data = r.message || {};
			["parts", "markers", "marker_colors", "accessories", "packing_items"].forEach((table) => {
				frm.clear_table(table);
				(data[table] || []).forEach((row) => frm.add_child(table, row));
				frm.refresh_field(table);
			});
			if (data.route) {
				frm.set_value("route", data.route);
			}
			frappe.show_alert({ message: __("Style data loaded"), indicator: "green" });
		});
}


// Edit Colors: one grid of team x marker, so each team's part colors are set in one place.
frappe.ui.form.on("PLM", {
	refresh(frm) {
		const field = frm.fields_dict.marker_colors;
		if (field && field.grid && !field.grid.edit_colors_button) {
			field.grid.edit_colors_button = field.grid.add_custom_button(__("Edit Colors"), () =>
				edit_marker_colors(frm)
			);
		}
	},
});

function edit_marker_colors(frm) {
	const rows = frm.doc.marker_colors || [];
	if (!rows.length) {
		frappe.msgprint(__("Add Parts and click Load Markers first."));
		return;
	}
	const esc = frappe.utils.escape_html;
	const markers = [...new Set(rows.map((r) => r.marker))];
	const fabric = {};
	const cell = {};
	const combos = [];
	rows.forEach((r) => {
		fabric[r.marker] = r.fabric;
		const key = r.garment_color + "|" + (r.team || "");
		if (!combos.some((c) => c.key === key)) combos.push({ key, row: r });
		cell[key + "|" + r.marker] = r;
	});

	frappe.db.get_list("Color", { fields: ["name"], limit: 1000 }).then((list) => {
		const valid = new Set(list.map((c) => c.name));
		let html = `<datalist id="plm-colors">${list.map((c) => `<option value="${esc(c.name)}">`).join("")}</datalist>
			<div style="overflow:auto;max-height:62vh"><table class="table table-bordered table-sm" style="margin:0">
			<thead style="position:sticky;top:0;background:var(--bg-color);z-index:1"><tr>
			<th>${__("Garment Color")}</th><th>${__("Team")}</th><th>${__("Colorway")}</th>`;
		markers.forEach((m, i) => {
			html += `<th style="min-width:180px">${esc(m)}<div class="text-muted small">${esc(fabric[m] || "")}</div>
				<div style="display:flex;gap:4px;margin-top:4px">
				<input class="form-control input-xs mc-all" data-i="${i}" list="plm-colors" placeholder="${__("All teams")}">
				<button class="btn btn-xs btn-default mc-apply" data-i="${i}">${__("Apply")}</button></div></th>`;
		});
		html += "</tr></thead><tbody>";
		combos.forEach((c) => {
			html += `<tr><td>${esc(c.row.garment_color)}</td><td><b>${esc(c.row.team || "")}</b></td>
				<td>${esc(c.row.colorway || "")}</td>`;
			markers.forEach((m, i) => {
				const r = cell[c.key + "|" + m];
				html += `<td>${
					r
						? `<input class="form-control input-sm mc-cell" list="plm-colors" data-i="${i}" data-row="${esc(r.name)}" value="${esc(r.fabric_color || "")}">`
						: ""
				}</td>`;
			});
			html += "</tr>";
		});
		html += "</tbody></table></div>";

		const d = new frappe.ui.Dialog({
			title: __("Edit Colors"),
			size: "extra-large",
			fields: [{ fieldtype: "HTML", fieldname: "body", options: html }],
			primary_action_label: __("Update"),
			primary_action() {
				const bad = new Set();
				const changes = [];
				d.$wrapper.find(".mc-cell").each((_i, el) => {
					const value = (el.value || "").trim();
					if (!valid.has(value)) {
						bad.add(value || __("blank"));
						return;
					}
					const row = rows.find((r) => r.name === el.dataset.row);
					if (row && row.fabric_color !== value) changes.push([row, value]);
				});
				if (bad.size) {
					frappe.msgprint(__("Color not found: {0}. Create it in Color first.", [[...bad].join(", ")]));
					return;
				}
				d.hide();
				if (!changes.length) return;
				Promise.all(changes.map(([r, v]) => frappe.model.set_value(r.doctype, r.name, "fabric_color", v))).then(
					() => frm.save()
				);
			},
		});
		d.show();
		d.$wrapper.find(".modal-dialog").css({ "max-width": "1300px", width: "95%" });
		d.$wrapper.find(".mc-apply").on("click", function () {
			const i = this.dataset.i;
			const value = d.$wrapper.find(`.mc-all[data-i="${i}"]`).val();
			if (value) d.$wrapper.find(`.mc-cell[data-i="${i}"]`).val(value);
		});
	});
}


// Part Wise Consumption is filled on save; rows are not added by hand.
frappe.ui.form.on("PLM", {
	refresh(frm) {
		frm.set_df_property("part_colors", "cannot_add_rows", true);
		frm.set_df_property("part_colors", "cannot_delete_rows", true);
	},
});


// Artwork tab: Add Artwork by selection, and a Team x Part grid with the images.

frappe.ui.form.on("PLM", {
	refresh(frm) {
		render_artwork(frm);
		const field = frm.fields_dict.artworks;
		if (field && field.grid && !field.grid.add_artwork_button) {
			field.grid.add_artwork_button = field.grid.add_custom_button(__("Add Artwork"), () => add_artwork_dialog(frm));
		}
	},
	artworks_remove(frm) {
		render_artwork(frm);
	},
});

frappe.ui.form.on("PLM Artwork", {
	artwork(frm) {
		setTimeout(() => render_artwork(frm), 500);
	},
});

function add_artwork_dialog(frm) {
	if (frm.doc.docstatus !== 0) return;
	const parts = (frm.doc.parts || []).map((p) => p.part_name).filter(Boolean);
	const teams = [...new Set((frm.doc.quantities || []).map((q) => q.team).filter(Boolean))];
	let d;
	const fields = [
		{ fieldtype: "Link", fieldname: "artwork_type", label: __("Artwork Type"), options: "Artwork Type", reqd: 1, get_query: () => ({ filters: { disabled: 0 } }) },
		{
			fieldtype: "Link",
			fieldname: "artwork",
			label: __("Same Artwork for All Teams"),
			options: "Artwork",
			description: __("Leave empty to take each team's own artwork of this type."),
			get_query: () => {
				const filters = { disabled: 0 };
				if (d.get_value("artwork_type")) filters.artwork_type = d.get_value("artwork_type");
				return { filters };
			},
		},
		{ fieldtype: "Section Break", label: __("Parts") },
		{
			fieldtype: "MultiCheck",
			fieldname: "parts",
			columns: 3,
			description: __("Leave all unticked for the whole garment, e.g. a hologram or label."),
			options: parts.map((p) => ({ label: p, value: p })),
		},
	];
	if (teams.length) {
		fields.push(
			{ fieldtype: "Section Break", label: __("Teams") },
			{ fieldtype: "MultiCheck", fieldname: "teams", columns: 3, options: teams.map((t) => ({ label: t, value: t, checked: 1 })) }
		);
	}
	fields.push(
		{ fieldtype: "Section Break" },
		{ fieldtype: "Data", fieldname: "placement", label: __("Placement"), description: __("Optional, e.g. CF Chest") }
	);
	d = new frappe.ui.Dialog({
		title: __("Add Artwork"),
		fields,
		primary_action_label: __("Add"),
		primary_action(values) {
			if (teams.length && !(values.teams || []).length) {
				frappe.msgprint(__("Tick at least one team."));
				return;
			}
			frm.call("add_artwork", {
				artwork_type: values.artwork_type,
				artwork: values.artwork || null,
				parts: values.parts || [],
				teams: values.teams || [],
				placement: values.placement || null,
			}).then(() => {
				d.hide();
				frm.refresh_fields();
				frm.dirty();
				render_artwork(frm);
			});
		},
	});
	d.show();
}

function render_artwork(frm) {
	const field = frm.fields_dict.artwork_matrix;
	if (!field) return;
	const esc = frappe.utils.escape_html;
	const rows = frm.doc.artworks || [];
	if (!rows.length) {
		field.$wrapper.html(
			`<div class="text-muted small">${__("Click Artwork below to place logos, holograms or labels.")}</div>`
		);
		return;
	}
	const col = (r) => (r.part || "") + "|" + (r.artwork_type || "");
	const cols = [];
	const cell = {};
	rows.forEach((r) => {
		if (!cols.includes(col(r))) cols.push(col(r));
		cell[(r.team || "") + "#" + col(r)] = r;
	});
	const teams = [...new Set(rows.map((r) => r.team || ""))];

	let html = `<div style="overflow-x:auto;margin-bottom:12px"><table class="table table-bordered table-sm" style="margin:0">
		<thead><tr><th>${__("Team")}</th>`;
	cols.forEach((c) => {
		const [part, type] = c.split("|");
		html += `<th class="text-center">${esc(type)}<div class="small text-muted">${esc(part || __("Garment"))}</div></th>`;
	});
	html += "</tr></thead><tbody>";
	teams.forEach((team) => {
		html += `<tr><td style="vertical-align:middle"><b>${esc(team || __("All Teams"))}</b></td>`;
		cols.forEach((c) => {
			const r = cell[team + "#" + c];
			if (!r) {
				html += `<td class="text-center text-muted" style="vertical-align:middle">-</td>`;
			} else if (r.artwork) {
				const img = r.image ? `<img src="${esc(r.image)}" style="max-height:60px;max-width:130px;display:block;margin:0 auto 4px">` : "";
				html += `<td class="text-center plm-art-cell" data-row="${esc(r.name)}" style="cursor:pointer" title="${__("Click to change or remove")}">${img}<div class="small">${esc(r.artwork_process || "")}${
					r.placement ? " · " + esc(r.placement) : ""
				}</div></td>`;
			} else {
				html += `<td class="text-center" style="vertical-align:middle;color:var(--red-600)">${__("Not found")}<br>
					<button class="btn btn-xs btn-default plm-new-art" data-team="${esc(team)}" data-type="${esc(r.artwork_type || "")}">${__(
					"Add"
				)}</button></td>`;
			}
		});
		html += "</tr>";
	});
	html += "</tbody></table></div>";
	field.$wrapper.html(html);
	field.$wrapper.find(".plm-art-cell").on("click", function () {
		const row = (frm.doc.artworks || []).find((x) => x.name === this.dataset.row);
		if (row && frm.doc.docstatus === 0) artwork_cell_dialog(frm, row);
	});
	field.$wrapper.find(".plm-new-art").on("click", function () {
		quick_artwork_dialog(frm, this.dataset.team || "", this.dataset.type);
	});
}


// Add a missing artwork from the PLM in a pop-up, without leaving the page.
function quick_artwork_dialog(frm, team, artwork_type) {
	const teams = [...new Set((frm.doc.quantities || []).map((q) => q.team).filter(Boolean))];
	const common = ["Hologram", "Label", "Hang Tag"].includes(artwork_type);
	const fields = [
		{ fieldtype: "Data", fieldname: "artwork_type", label: __("Artwork Type"), default: artwork_type, read_only: 1 },
		{
			fieldtype: "Select",
			fieldname: "artwork_process",
			label: __("Process"),
			options: "\nEmbroidery\nApplique Embroidery\nHeat Transfer\nPrinting\nSticker\nSewn Label\nOther",
		},
		{ fieldtype: "Data", fieldname: "size", label: __("Size"), description: __("e.g. 8 x 4 cm") },
		{ fieldtype: "Column Break" },
		{
			fieldtype: "Attach Image",
			fieldname: "image",
			label: __("Image"),
			reqd: 1,
			description: __("Copy a screenshot or a picture from Excel and press Ctrl + V."),
		},
	];
	if (teams.length) {
		fields.push(
			{ fieldtype: "Section Break", label: __("Use for Teams") },
			{
				fieldtype: "MultiCheck",
				fieldname: "teams",
				columns: 3,
				description: __("One team: the artwork is that team's own. More teams: one common artwork for all of them."),
				options: teams.map((t) => ({ label: t, value: t, checked: common || t === team ? 1 : 0 })),
			}
		);
	}
	const d = new frappe.ui.Dialog({
		title: __("Add Artwork"),
		fields,
		primary_action_label: __("Save"),
		primary_action(values) {
			const chosen = teams.length ? values.teams || [] : [];
			if (teams.length && !chosen.length) {
				frappe.msgprint(__("Tick at least one team."));
				return;
			}
			frappe.db
				.insert({
					doctype: "Artwork",
					team: chosen.length === 1 ? chosen[0] : null,
					artwork_type: values.artwork_type,
					artwork_process: values.artwork_process || null,
					size: values.size || null,
					image: values.image,
				})
				.then((doc) => {
					(frm.doc.artworks || []).forEach((r) => {
						if (r.artwork_type !== doc.artwork_type) return;
						const take = teams.length ? chosen.includes(r.team) : !r.artwork;
						if (!take) return;
						frappe.model.set_value(r.doctype, r.name, "artwork", doc.name);
						frappe.model.set_value(r.doctype, r.name, "image", doc.image);
						frappe.model.set_value(r.doctype, r.name, "artwork_process", doc.artwork_process);
					});
					d.hide();
					render_artwork(frm);
					frappe.show_alert({ message: __("Artwork {0} added", [doc.artwork_name || doc.name]), indicator: "green" });
					frm.save();
				});
		},
	});
	d.show();
	$(document)
		.off("paste.plm_artwork")
		.on("paste.plm_artwork", (e) => plm_paste_into_dialog(e, d));
	d.onhide = () => $(document).off("paste.plm_artwork");
}

function plm_paste_into_dialog(e, d) {
	if (e.isDefaultPrevented && e.isDefaultPrevented()) return;
	const data = (e.originalEvent || e).clipboardData;
	const image = data && plm_clipboard_image(data);
	if (!image) return;
	e.preventDefault();
	const ext = (image.type.split("/")[1] || "png").replace("jpeg", "jpg").replace("svg+xml", "svg");
	const name =
		[d.get_value("team") || "All Teams", d.get_value("artwork_type") || "Artwork", Date.now()]
			.join("-")
			.replace(/[^\w-]+/g, "_") +
		"." +
		ext;
	const file = new File([image], name, { type: image.type });
	if (!plm_upload_area()) d.fields_dict.image.on_attach_click();
	plm_drop_into_upload_box(file, 0);
}

function plm_clipboard_image(data) {
	const file = [...(data.files || [])].find((f) => f.type && f.type.startsWith("image/"));
	if (file) return file;
	const item = [...(data.items || [])].find((i) => i.kind === "file" && i.type && i.type.startsWith("image/"));
	if (item) return item.getAsFile();
	const html = data.getData("text/html") || "";
	const match = html.match(/<img[^>]+src=["'](data:image\/[^"']+)["']/i);
	if (!match) return null;
	const [head, body] = match[1].split(",");
	const type = (head.match(/data:([^;]+)/) || [])[1] || "image/png";
	const bytes = head.includes("base64") ? atob(body) : decodeURIComponent(body);
	const array = new Uint8Array(bytes.length);
	for (let i = 0; i < bytes.length; i++) array[i] = bytes.charCodeAt(i);
	return new Blob([array], { type });
}

function plm_upload_area() {
	return $(".modal.show .file-upload-area:visible").get(0);
}

function plm_drop_into_upload_box(file, tries) {
	const area = plm_upload_area();
	if (!area) {
		if (tries < 20) setTimeout(() => plm_drop_into_upload_box(file, tries + 1), 100);
		else frappe.msgprint(__("Open the Upload box and press Ctrl + V again."));
		return;
	}
	const transfer = new DataTransfer();
	transfer.items.add(file);
	area.dispatchEvent(new DragEvent("drop", { dataTransfer: transfer, bubbles: true, cancelable: true }));
}


// Click on an artwork in the grid: change it, or remove it from this team.
function artwork_cell_dialog(frm, row) {
	const esc = frappe.utils.escape_html;
	const preview = row.image
		? `<div class="text-center" style="margin-bottom:10px"><img src="${esc(row.image)}" style="max-height:120px;max-width:100%"></div>`
		: "";
	const d = new frappe.ui.Dialog({
		title: [row.team || __("All Teams"), row.artwork_type, row.part || __("Garment")].join(" · "),
		fields: [
			{ fieldtype: "HTML", fieldname: "preview", options: preview },
			{
				fieldtype: "Link",
				fieldname: "artwork",
				label: __("Change to"),
				options: "Artwork",
				default: row.artwork,
				get_query: () => ({ filters: { artwork_type: row.artwork_type, disabled: 0 } }),
			},
		],
		primary_action_label: __("Update"),
		primary_action(values) {
			d.hide();
			if (!values.artwork || values.artwork === row.artwork) return;
			frappe.model.set_value(row.doctype, row.name, "artwork", values.artwork).then(() => frm.save());
		},
		secondary_action_label: __("Remove from this team"),
		secondary_action() {
			d.hide();
			frappe.model.clear_doc(row.doctype, row.name);
			frm.refresh_field("artworks");
			render_artwork(frm);
			frm.save();
		},
	});
	d.show();
}


// Create SKUs / Create BOMs run in the background; the page refreshes when the job is done.
function run_plm_job(frm, action) {
	const start = () =>
		frappe
			.call({
				method: "nexo_production.nexo_production.doctype.plm.plm.start_plm_job",
				args: { plm: frm.doc.name, action },
			})
			.then((r) => {
				frm.dashboard.set_headline_alert(__("SKUs and BOMs are being made in the background..."), "blue");
				frappe.show_alert({ message: r.message, indicator: "blue" }, 7);
			});
	if (frm.is_dirty()) frm.save().then(start);
	else start();
}

if (!window.plm_job_listener) {
	window.plm_job_listener = true;
	frappe.realtime.on("plm_job", (data) => {
		frappe.show_alert({ message: data.message, indicator: data.ok ? "green" : "red" }, 10);
		if (!data.ok) frappe.msgprint({ title: __("SKUs and BOMs"), message: data.message, indicator: "red" });
		const frm = window.cur_frm;
		if (frm && frm.doctype === "PLM" && frm.doc.name === data.plm) {
			frm.dashboard.clear_headline();
			frm.reload_doc();
		}
	});
}

// Details tab laid out like the Customer Order header: four columns, with a large preview of the style's
// image on the right. Description and Instructions are not used, so they stay hidden.
function compact_plm_header(frm) {
	if (!document.getElementById("plm-compact-header")) {
		$(`<style id="plm-compact-header">
			.plm-compact .section-body { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); column-gap: 24px; padding: 0 15px; }
			.plm-compact .section-body > .form-column, .plm-compact .section-body > .form-column > form { display: contents; }
			.plm-compact .frappe-control { margin-bottom: 10px; grid-column: span 1; }
			.plm-compact .help-box { display: none; }
			.plm-compact [data-fieldname="customer_order"] { order: 1; } .plm-compact [data-fieldname="customer"] { order: 2; }
			.plm-compact [data-fieldname="customer_po_number"] { order: 3; } .plm-compact [data-fieldname="style"] { order: 4; }
			.plm-compact [data-fieldname="style_name"] { order: 5; } .plm-compact [data-fieldname="merchandiser"] { order: 6; }
			.plm-compact [data-fieldname="deadline"] { order: 7; } .plm-compact [data-fieldname="order_revision"] { order: 8; }
			.plm-compact [data-fieldname="dress_category"] { order: 9; } .plm-compact [data-fieldname="gender"] { order: 10; }
			.plm-compact [data-fieldname="spec_file"] { order: 11; } .plm-compact [data-fieldname="image"] { order: 12; }
			.plm-compact .plm-preview { grid-column: 4; grid-row: 1 / span 4; order: 0; margin-bottom: 10px; }
			.plm-compact .plm-preview a, .plm-compact .plm-preview .plm-noimg { display: flex; align-items: center; justify-content: center;
				height: 100%; min-height: 220px; border: 1px solid var(--border-color); border-radius: 8px; background: var(--fg-color); overflow: hidden; }
			.plm-compact .plm-preview img { max-width: 100%; max-height: 300px; object-fit: contain; }
			.plm-compact .plm-noimg { color: var(--text-muted); font-size: 12px; }
			@media (max-width: 767px) {
				.plm-compact .section-body { grid-template-columns: repeat(2, minmax(0, 1fr)); }
				.plm-compact .plm-preview { grid-column: 1 / span 2; grid-row: auto; }
			}
		</style>`).appendTo("head");
	}
	frm.toggle_display("section_instructions", false);
	const $body = frm.fields_dict.customer_order.$wrapper.closest(".form-section").addClass("plm-compact").find(".section-body").first();
	if (!$body.children(".plm-preview").length) $body.prepend(`<div class="plm-preview"></div>`);
	plm_image_preview(frm);
}

function plm_image_preview(frm) {
	const $preview = frm.fields_dict.customer_order.$wrapper.closest(".form-section").find(".plm-preview");
	const src = frm.doc.image;
	$preview.html(
		src
			? `<a href="${encodeURI(src)}" target="_blank" title="${__("Open full size")}"><img src="${encodeURI(src)}" alt=""></a>`
			: `<div class="plm-noimg">${__("No image")}</div>`
	);
}
