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
	refresh(frm) {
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
		if (!frm.is_new()) {
			frm.add_custom_button(__("Create SKUs"), () =>
				frm.call({ method: "create_skus", doc: frm.doc, freeze: true }).then(() => frm.reload_doc())
			);
			if ((frm.doc.skus || []).length) {
				frm.add_custom_button(__("Create BOMs"), () =>
					frm.call({ method: "create_boms", doc: frm.doc, freeze: true }).then(() => frm.reload_doc())
				);
			}
			check_order_revision(frm);
			frm.add_custom_button(__("Customer Order"), () =>
				frappe.set_route("Form", "Customer Order", frm.doc.customer_order)
			);
		}
	},
});

function reload_quantities(frm) {
	if (frm.doc.customer_order && frm.doc.style && frm.is_new()) {
		frm.call("load_quantities").then(() => {
			frm.refresh_fields();
			render_qty_matrix(frm);
		});
	}
}

// Color x Size table: each cell shows order qty, with planned qty below it.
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

	const show = (key, bold) => {
		const v = cell[key];
		if (!v) return `<td class="text-right text-muted">-</td>`;
		const style = bold ? "font-weight:600" : "";
		return `<td class="text-right" style="${style}">${v.order}<div class="text-muted small">${v.planned}</div></td>`;
	};

	let html = `<div class="text-muted small" style="margin-bottom:6px">${__("Order qty, with planned qty below")}</div>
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
		wrapper.html(`<div class="text-muted small">${__("Click Create SKUs when the PLM is complete.")}</div>`);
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
		wrapper.html(`<div class="text-muted small">${__("Click Create SKUs, then Create BOMs.")}</div>`);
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
