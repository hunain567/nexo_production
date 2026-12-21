// PLM: the summaries of each tab and the windows behind them. Parts and Fabric is in parts_and_fabric.js.
frappe.provide("nexo_production");
const show_parts_summary = (frm) => nexo_production.show_parts_summary(frm);

// Fabric Required in one table: each fabric with its total, and under it the quantity per garment color;
// the two tables behind it under "Rows", closed at first.
function show_fabric_summary(frm) {
	const total_field = frm.get_field("fabric_total");
	if (!total_field) return;
	const grids = [total_field, frm.get_field("fabric_required")].filter(Boolean);
	let $box = total_field.$wrapper.parent().children(".plm-fabric-summary");
	if (!$box.length) {
		$box = $(`<div class="plm-fabric-summary" style="margin-bottom:15px">
			<div class="pfs-table"></div>
			<div style="margin-top:10px"><a class="pfs-rows nx-toggle" role="button" tabindex="0"></a></div>
		</div>`).insertBefore(total_field.$wrapper);
		$box.on("click keydown", ".pfs-rows", (e) => {
			if (e.type === "keydown" && e.key !== "Enter") return;
			e.preventDefault();
			frm.fabric_rows_open = { doc: frm.doc.name, open: total_field.$wrapper.css("display") === "none" };
			show_fabric_summary(frm);
		});
	}
	const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
	const num = (v) => format_number(v, null, 3);
	const totals = frm.doc.fabric_total || [];
	const by_fabric = {};
	(frm.doc.fabric_required || []).forEach((r) => (by_fabric[r.fabric] = by_fabric[r.fabric] || []).push(r));
	const td = "padding:6px 10px;border:1px solid var(--border-color);vertical-align:middle";
	const th = `${td};background:var(--subtle-fg);font-weight:600;text-align:left;white-space:nowrap`;
	const fabrics = [...totals.map((t) => t.fabric), ...Object.keys(by_fabric)].filter((f, i, a) => f && a.indexOf(f) === i);
	let html;
	if (fabrics.length) {
		html = `<div style="overflow-x:auto"><table style="width:100%;border-collapse:collapse">
			<thead><tr><th style="${th}">${__("Fabric")}</th><th style="${th};text-align:right">${__("Total Required")}</th>
				${available_th(frm, th)}<th style="${th}">${__("Garment Color")}</th><th style="${th}">${__("Part Color")}</th>
				<th style="${th};text-align:right">${__("Required Qty")}</th></tr></thead><tbody>
			${fabrics
				.map((fabric, n) => {
					const total = totals.find((t) => t.fabric === fabric) || {};
					const list = by_fabric[fabric] && by_fabric[fabric].length ? by_fabric[fabric] : [{}];
					const span = `rowspan="${list.length}"`;
					const name = total.fabric_name || list[0].fabric_name || fabric;
					const uom = esc(total.uom || list[0].uom || "");
					return list
						.map((r, i) => {
							// a line where the next fabric starts
							const cell = td + (n && !i ? ";border-top:2px solid var(--gray-400)" : "");
							const shared = i
								? ""
								: `<td style="${cell}" ${span}><b>${esc(name)}</b><div class="text-muted small">${esc(fabric)}</div></td>
								<td style="${cell};text-align:right" ${span}><b>${num(total.required_qty)}</b> ${uom}</td>
								${nexo_production.available_cell(frm, fabric, cell, span) || ""}`;
							return `<tr>${shared}<td style="${cell}">${esc(r.garment_color || "")}</td><td style="${cell}">${esc(r.part_color || "")}</td>
								<td style="${cell};text-align:right">${r.fabric ? `${num(r.required_qty)} ${esc(r.uom || "")}` : ""}</td></tr>`;
						})
						.join("");
				})
				.join("")}</tbody></table></div>`;
	} else {
		html = `<div class="text-muted">${__("Fabric required shows here once the parts, consumption and quantities are entered.")}</div>`;
	}
	$box.find(".pfs-table").html(html);
	const chosen = frm.fabric_rows_open && frm.fabric_rows_open.doc === frm.doc.name && frm.fabric_rows_open.open;
	grids.forEach((f) => f.$wrapper.toggle(Boolean(chosen)));
	$box.find(".pfs-rows").html(`${__("Rows")} (${(frm.doc.fabric_required || []).length}) ${frappe.utils.icon(chosen ? "up-line" : "down", "sm")}`);
}

// Accessories picked one after another, each with its consumption, in one window.
nexo_production.AccessoriesDialog = class AccessoriesDialog {
	constructor(frm) {
		this.frm = frm;
		const keep = ["name", "idx", "doctype", "parent", "parentfield", "parenttype", "__islocal", "__unsaved", "required_qty"];
		this.rows = (frm.doc.accessories || []).map((r) => Object.fromEntries(Object.entries(r).filter(([k]) => !keep.includes(k))));
		this.make();
	}

	make() {
		this.dialog = new frappe.ui.Dialog({
			title: __("Accessories"),
			size: "large",
			static: true,
			no_submit_on_enter: true,
			fields: [
				{
					fieldname: "item", fieldtype: "Link", options: "Item", label: __("Item"),
					description: __("Select one or more items"),
					get_query: () => ({ filters: { disabled: 0, name: ["not in", this.rows.map((r) => r.item)] } }),
				},
				{ fieldtype: "Column Break" },
				{ fieldname: "consumption", fieldtype: "Float", label: __("Consumption per Piece"), default: 1, description: __("For the items picked next") },
				{ fieldtype: "Section Break", hide_border: 1 },
				{ fieldname: "rows_html", fieldtype: "HTML" },
			],
			primary_action_label: __("Update"),
			primary_action: () => this.apply(),
		});
		this.dialog.$wrapper.addClass("plm-parts-dialog");
		$(`<style>
			.plm-parts-dialog table { width: 100%; border-collapse: collapse; }
			.plm-parts-dialog th, .plm-parts-dialog td { border: 1px solid var(--border-color); padding: 4px 6px; vertical-align: middle; }
			.plm-parts-dialog th { background: var(--subtle-fg); font-weight: 600; font-size: 12px; white-space: nowrap; }
			.plm-parts-dialog td.c { text-align: center; }
			.plm-parts-dialog input.pd-in { width: 100%; border: 0; background: var(--control-bg); border-radius: 4px; padding: 3px 6px; text-align: right; }
			.plm-parts-dialog .pd-x { border: 0; background: none; color: var(--text-muted); }
		</style>`).appendTo(this.dialog.$body);
		this.dialog.get_close_btn().show();
		const field = this.dialog.get_field("item");
		field.parse_validate_and_set_in_model = (value) => {
			const text = cstr(value).trim();
			field.$input.val("");
			if (!text) return Promise.resolve();
			return frappe.db.get_value("Item", text, ["name", "item_name", "stock_uom"]).then((r) => {
				const it = r.message || {};
				if (!it.name) return frappe.show_alert({ message: __("Item {0} not found", [frappe.utils.escape_html(text)]), indicator: "orange" });
				if (this.rows.some((x) => x.item === it.name)) return;
				this.rows.push({ item: it.name, item_name: it.item_name, uom: it.stock_uom, consumption: flt(this.dialog.get_value("consumption")) || 1 });
				this.draw();
			});
		};
		field.$input.on("focus", () => (field.$input.cache = {}));
		field.$input.on("awesomplete-selectcomplete", () => {
			field.$input.val("");
			field.$input.cache = {};
			setTimeout(() => field.$input.is(":focus") && field.$input.trigger("input"), 300);
		});
		this.dialog.$body.on("change", ".pd-cons", (e) => (this.rows[cint(e.currentTarget.dataset.i)].consumption = flt(e.currentTarget.value)));
		this.dialog.$body.on("change", "select[data-f]", (e) => (this.rows[cint(e.currentTarget.dataset.i)][e.currentTarget.dataset.f] = e.currentTarget.value));
		this.dialog.$body.on("click", ".pd-remove", (e) => {
			this.rows.splice(cint(e.currentTarget.dataset.i), 1);
			this.draw();
		});
		// one more line of the same item, for another size or team
		this.dialog.$body.on("click", ".pd-copy", (e) => {
			const i = cint(e.currentTarget.dataset.i);
			this.rows.splice(i + 1, 0, { ...this.rows[i], size: "", team: "" });
			this.draw();
		});
		// sizes and teams of this order, and the garments a set can have
		const q = this.frm.doc.quantities || [];
		this.choices = {
			size: [...new Set(q.map((r) => r.size).filter(Boolean))],
			team: [...new Set(q.map((r) => r.team).filter(Boolean))],
			article: [],
		};
		this.dialog.show();
		frappe.db
			.get_list("Dress Category", { filters: { disabled: 0 }, pluck: "name", limit: 0 })
			.then((names) => (this.choices.article = names || []))
			.finally(() => this.draw());
	}

	draw() {
		const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
		const $w = this.dialog.fields_dict.rows_html.$wrapper;
		if (!this.rows.length) return $w.html(`<div class="text-muted">${__("Select the accessories above: labels, hang tags, tag locks...")}</div>`);
		const choices = this.choices || { size: [], team: [], article: [] };
		// a column only when there is something to choose; empty means all sizes / all teams
		const cols = [
			["article", __("Component"), ""],
			["size", __("Size"), __("All Sizes")],
			["team", __("Team"), __("All Teams")],
		].filter(([f]) => choices[f].length || this.rows.some((r) => r[f]));
		const select = (r, i, f, blank) => {
			const list = [...new Set([...(r[f] ? [r[f]] : []), ...choices[f]])];
			return `<select class="form-control form-control-sm" data-f="${f}" data-i="${i}"><option value="">${esc(blank)}</option>${list
				.map((v) => `<option value="${esc(v)}" ${v === r[f] ? "selected" : ""}>${esc(v)}</option>`)
				.join("")}</select>`;
		};
		$w.html(`<table><thead><tr><th>${__("Item")}</th>${cols.map(([, label]) => `<th style="width:14%">${label}</th>`).join("")}
			<th style="width:13%" class="c">${__("Consumption")}</th><th style="width:8%">${__("UOM")}</th><th style="width:7%"></th></tr></thead>
			<tbody>${this.rows
				.map(
					(r, i) => `<tr><td><b>${esc(r.item_name || r.item)}</b>${r.item_name && r.item_name !== r.item ? `<div class="text-muted small">${esc(r.item)}</div>` : ""}</td>
					${cols.map(([f, , blank]) => `<td>${select(r, i, f, blank)}</td>`).join("")}
					<td><input class="pd-in pd-cons" data-i="${i}" inputmode="decimal" value="${flt(r.consumption)}"></td>
					<td>${esc(r.uom || "")}</td>
					<td class="c" style="white-space:nowrap"><button type="button" class="pd-x pd-copy" data-i="${i}" title="${__("Another line of this item, for another size or team")}">+</button>
						<button type="button" class="pd-x pd-remove" data-i="${i}" title="${__("Remove")}">&times;</button></td></tr>`
				)
				.join("")}</tbody></table>
			${cols.some(([f]) => f !== "article") ? `<div class="text-muted small" style="margin-top:4px">${__("An item for some sizes or teams only: click + for one more line of it, and choose the size or team on each line.")}</div>` : ""}`);
	}

	apply() {
		const missing = this.rows.filter((r) => !flt(r.consumption)).map((r) => r.item_name || r.item);
		if (missing.length) return frappe.msgprint(__("Enter the consumption of {0}.", [frappe.utils.escape_html(missing.join(", "))]));
		const frm = this.frm;
		frm.clear_table("accessories");
		this.rows.forEach((r) => frm.add_child("accessories", r));
		frm.refresh_field("accessories");
		frm.dirty();
		show_accessory_summary(frm);
		recalc_plm(frm);
		this.dialog.hide();
		frappe.show_alert({ message: __("Accessories updated. Save the PLM."), indicator: "green" });
	}
};

// Accessories in one table, each item once with its rows (sizes or teams) under it; the table behind it
// under "Rows", closed at first unless a row is still to be filled in.
function show_accessory_summary(frm) {
	const field = frm.get_field("accessories");
	if (!field) return;
	let $box = field.$wrapper.parent().children(".plm-accessory-summary");
	if (!$box.length) {
		$box = $(`<div class="plm-accessory-summary" style="margin-bottom:15px">
			<div class="pas-table"></div>
			<div style="margin-top:10px;display:flex;gap:12px;align-items:center">
				<button type="button" class="btn btn-primary btn-xs pas-edit">${__("Accessories")}</button>
				<a class="pas-rows nx-toggle" role="button" tabindex="0"></a>
			</div>
		</div>`).insertBefore(field.$wrapper);
		$box.on("click", ".pas-edit", () => new nexo_production.AccessoriesDialog(frm));
		$box.on("click keydown", ".pas-rows", (e) => {
			if (e.type === "keydown" && e.key !== "Enter") return;
			e.preventDefault();
			frm.accessory_rows_open = { doc: frm.doc.name, open: field.$wrapper.css("display") === "none" };
			show_accessory_summary(frm);
		});
	}
	const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
	const rows = frm.doc.accessories || [];
	const by_item = {};
	rows.forEach((r) => (by_item[r.item || ""] = by_item[r.item || ""] || []).push(r));
	const td = "padding:6px 10px;border:1px solid var(--border-color);vertical-align:middle";
	const th = `${td};background:var(--subtle-fg);font-weight:600;text-align:left;white-space:nowrap`;
	// Component, Size and Team only when some row has one
	const cols = ["article", "size", "team"].filter((f) => rows.some((r) => r[f]));
	const label = { article: __("Component"), size: __("Size"), team: __("Team") };
	let html;
	if (rows.length) {
		html = `<div style="overflow-x:auto"><table style="width:100%;border-collapse:collapse">
			<thead><tr><th style="${th}">${__("Item")}</th>${cols.map((f) => `<th style="${th}">${label[f]}</th>`).join("")}
				<th style="${th};text-align:right">${__("Consumption")}</th><th style="${th};text-align:right">${__("Required Qty")}</th>${available_th(frm, th)}</tr></thead><tbody>
			${Object.keys(by_item)
				.map((item, n) => {
					const list = by_item[item];
					const span = `rowspan="${list.length}"`;
					return list
						.map((r, i) => {
							// a line where the next item starts
							const cell = td + (n && !i ? ";border-top:2px solid var(--gray-400)" : "");
							const uom = esc(r.uom || "");
							const head = i
								? ""
								: `<td style="${cell}" ${span}><b>${esc(r.item_name || item)}</b>${r.item_name && r.item_name !== item ? `<div class="text-muted small">${esc(item)}</div>` : ""}</td>`;
							return `<tr>${head}${cols.map((f) => `<td style="${cell}">${esc(r[f] || "")}</td>`).join("")}
								<td style="${cell};text-align:right">${format_number(r.consumption, null, 3)} ${uom}</td>
								<td style="${cell};text-align:right"><b>${format_number(r.required_qty, null, 0)}</b> ${uom}</td>
								${i ? "" : nexo_production.available_cell(frm, item, cell, span) || ""}</tr>`;
						})
						.join("");
				})
				.join("")}</tbody></table></div>`;
	} else {
		html = `<div class="text-muted">${__("No accessories yet. Click Accessories to add them.")}</div>`;
	}
	$box.find(".pas-table").html(html);
	// open while there are none yet or a row is still to be filled in
	const filling = !rows.length || rows.some((r) => !r.item || !r.uom || !flt(r.consumption));
	const chosen = frm.accessory_rows_open && frm.accessory_rows_open.doc === frm.doc.name && frm.accessory_rows_open.open;
	const open = Boolean(filling || chosen);
	field.$wrapper.toggle(open);
	$box.find(".pas-rows").html(`${__("Rows")} (${rows.length}) ${frappe.utils.icon(open ? "up-line" : "down", "sm")}`);
}

const PACK_TYPES = ["Poly", "Carton", "Hanger", "Tag", "Sticker", "Tissue", "Other"];

// the type a packing item most likely is, from its name
function pack_type(name) {
	const n = cstr(name).toUpperCase();
	if (/POLY|BAG/.test(n)) return "Poly";
	if (/CARTON|BOX/.test(n)) return "Carton";
	if (/HANGER/.test(n)) return "Hanger";
	if (/STICKER/.test(n)) return "Sticker";
	if (/TISSUE/.test(n)) return "Tissue";
	if (/TAG/.test(n)) return "Tag";
	return "Other";
}

// Packing items picked one after another, each with its type, size and pieces per pack, in one window.
nexo_production.PackingDialog = class PackingDialog {
	constructor(frm) {
		this.frm = frm;
		const skip = ["name", "idx", "doctype", "parent", "parentfield", "parenttype", "__islocal", "__unsaved", "required_qty"];
		this.rows = (frm.doc.packing_items || []).map((r) => Object.fromEntries(Object.entries(r).filter(([k]) => !skip.includes(k))));
		this.sizes = [...new Set((frm.doc.quantities || []).map((r) => r.size).filter(Boolean))];
		this.make();
	}

	make() {
		this.dialog = new frappe.ui.Dialog({
			title: __("Packing Items"),
			size: "large",
			static: true,
			no_submit_on_enter: true,
			fields: [
				{
					fieldname: "item", fieldtype: "Link", options: "Item", label: __("Item"),
					description: __("Select one or more items: poly bag, carton..."),
					get_query: () => ({ filters: { disabled: 0, name: ["not in", this.rows.map((r) => r.item)] } }),
				},
				{ fieldtype: "Section Break", hide_border: 1 },
				{ fieldname: "rows_html", fieldtype: "HTML" },
			],
			primary_action_label: __("Update"),
			primary_action: () => this.apply(),
		});
		this.dialog.$wrapper.addClass("plm-parts-dialog");
		$(`<style>
			.plm-parts-dialog table { width: 100%; border-collapse: collapse; }
			.plm-parts-dialog th, .plm-parts-dialog td { border: 1px solid var(--border-color); padding: 4px 6px; vertical-align: middle; }
			.plm-parts-dialog th { background: var(--subtle-fg); font-weight: 600; font-size: 12px; white-space: nowrap; }
			.plm-parts-dialog td.c { text-align: center; }
			.plm-parts-dialog input.pd-in { width: 100%; border: 0; background: var(--control-bg); border-radius: 4px; padding: 3px 6px; text-align: right; }
			.plm-parts-dialog .pd-x { border: 0; background: none; color: var(--text-muted); }
		</style>`).appendTo(this.dialog.$body);
		this.dialog.get_close_btn().show();
		const field = this.dialog.get_field("item");
		field.parse_validate_and_set_in_model = (value) => {
			const text = cstr(value).trim();
			field.$input.val("");
			if (!text) return Promise.resolve();
			return frappe.db.get_value("Item", text, ["name", "item_name", "stock_uom"]).then((r) => {
				const it = r.message || {};
				if (!it.name) return frappe.show_alert({ message: __("Item {0} not found", [frappe.utils.escape_html(text)]), indicator: "orange" });
				if (this.rows.some((x) => x.item === it.name)) return;
				this.rows.push({ item: it.name, item_name: it.item_name, uom: it.stock_uom, item_type: pack_type(it.item_name || it.name), pieces_per_pack: 1 });
				this.draw();
			});
		};
		field.$input.on("focus", () => (field.$input.cache = {}));
		field.$input.on("awesomplete-selectcomplete", () => {
			field.$input.val("");
			field.$input.cache = {};
			setTimeout(() => field.$input.is(":focus") && field.$input.trigger("input"), 300);
		});
		const $b = this.dialog.$body;
		$b.on("change", ".pd-pack", (e) => (this.rows[cint(e.currentTarget.dataset.i)].pieces_per_pack = cint(e.currentTarget.value)));
		$b.on("change", "select[data-f]", (e) => (this.rows[cint(e.currentTarget.dataset.i)][e.currentTarget.dataset.f] = e.currentTarget.value));
		$b.on("click", ".pd-remove", (e) => {
			this.rows.splice(cint(e.currentTarget.dataset.i), 1);
			this.draw();
		});
		// one more line of the same item, for another size
		$b.on("click", ".pd-copy", (e) => {
			const i = cint(e.currentTarget.dataset.i);
			this.rows.splice(i + 1, 0, { ...this.rows[i], size: "" });
			this.draw();
		});
		this.dialog.show();
		this.draw();
	}

	draw() {
		const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
		const $w = this.dialog.fields_dict.rows_html.$wrapper;
		if (!this.rows.length) return $w.html(`<div class="text-muted">${__("Select the packing items above.")}</div>`);
		const with_size = this.sizes.length || this.rows.some((r) => r.size);
		const select = (r, i, f, list, blank) =>
			`<select class="form-control form-control-sm" data-f="${f}" data-i="${i}">${blank === null ? "" : `<option value="">${esc(blank)}</option>`}${[
				...new Set([...(r[f] ? [r[f]] : []), ...list]),
			]
				.map((v) => `<option value="${esc(v)}" ${v === r[f] ? "selected" : ""}>${esc(__(v))}</option>`)
				.join("")}</select>`;
		$w.html(`<table><thead><tr><th>${__("Item")}</th><th style="width:14%">${__("Type")}</th>${with_size ? `<th style="width:14%">${__("Size")}</th>` : ""}
			<th style="width:14%" class="c">${__("Pieces per Pack")}</th><th style="width:8%">${__("UOM")}</th><th style="width:7%"></th></tr></thead>
			<tbody>${this.rows
				.map(
					(r, i) => `<tr><td><b>${esc(r.item_name || r.item)}</b>${r.item_name && r.item_name !== r.item ? `<div class="text-muted small">${esc(r.item)}</div>` : ""}</td>
					<td>${select(r, i, "item_type", PACK_TYPES, null)}</td>
					${with_size ? `<td>${select(r, i, "size", this.sizes, __("All Sizes"))}</td>` : ""}
					<td><input class="pd-in pd-pack" data-i="${i}" inputmode="numeric" value="${cint(r.pieces_per_pack)}"></td>
					<td>${esc(r.uom || "")}</td>
					<td class="c" style="white-space:nowrap">${with_size ? `<button type="button" class="pd-x pd-copy" data-i="${i}" title="${__("Another line of this item, for another size")}">+</button>` : ""}
						<button type="button" class="pd-x pd-remove" data-i="${i}" title="${__("Remove")}">&times;</button></td></tr>`
				)
				.join("")}</tbody></table>
			<div class="text-muted small" style="margin-top:4px">${__("Pieces per Pack: garments in one poly bag, or in one carton.")}</div>`);
	}

	apply() {
		const missing = this.rows.filter((r) => cint(r.pieces_per_pack) <= 0).map((r) => r.item_name || r.item);
		if (missing.length) return frappe.msgprint(__("Enter the pieces per pack of {0}.", [frappe.utils.escape_html(missing.join(", "))]));
		const frm = this.frm;
		frm.clear_table("packing_items");
		this.rows.forEach((r) => frm.add_child("packing_items", r));
		frm.refresh_field("packing_items");
		frm.dirty();
		show_packing_summary(frm);
		recalc_plm(frm);
		this.dialog.hide();
		frappe.show_alert({ message: __("Packing items updated. Save the PLM."), indicator: "green" });
	}
};

// Packing in one table, the table behind it under "Rows", closed at first unless a row is still to be filled in.
function show_packing_summary(frm) {
	const field = frm.get_field("packing_items");
	if (!field) return;
	let $box = field.$wrapper.parent().children(".plm-packing-summary");
	if (!$box.length) {
		$box = $(`<div class="plm-packing-summary" style="margin-bottom:15px">
			<div class="pks-table"></div>
			<div style="margin-top:10px;display:flex;gap:12px;align-items:center">
				<button type="button" class="btn btn-primary btn-xs pks-edit">${__("Packing Items")}</button>
				<a class="pks-rows nx-toggle" role="button" tabindex="0"></a>
			</div>
		</div>`).insertBefore(field.$wrapper);
		$box.on("click", ".pks-edit", () => new nexo_production.PackingDialog(frm));
		$box.on("click keydown", ".pks-rows", (e) => {
			if (e.type === "keydown" && e.key !== "Enter") return;
			e.preventDefault();
			frm.packing_rows_open = { doc: frm.doc.name, open: field.$wrapper.css("display") === "none" };
			show_packing_summary(frm);
		});
	}
	const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
	const rows = frm.doc.packing_items || [];
	const by_item = {};
	rows.forEach((r) => (by_item[r.item || ""] = by_item[r.item || ""] || []).push(r));
	const with_size = rows.some((r) => r.size);
	const td = "padding:6px 10px;border:1px solid var(--border-color);vertical-align:middle";
	const th = `${td};background:var(--subtle-fg);font-weight:600;text-align:left;white-space:nowrap`;
	let html;
	if (rows.length) {
		html = `<div style="overflow-x:auto"><table style="width:100%;border-collapse:collapse">
			<thead><tr><th style="${th}">${__("Item")}</th><th style="${th}">${__("Type")}</th>${with_size ? `<th style="${th}">${__("Size")}</th>` : ""}
				<th style="${th};text-align:right">${__("Pieces per Pack")}</th><th style="${th};text-align:right">${__("Required Qty")}</th>${available_th(frm, th)}</tr></thead><tbody>
			${Object.keys(by_item)
				.map((item, n) => {
					const list = by_item[item];
					const span = `rowspan="${list.length}"`;
					return list
						.map((r, i) => {
							const cell = td + (n && !i ? ";border-top:2px solid var(--gray-400)" : "");
							const head = i
								? ""
								: `<td style="${cell}" ${span}><b>${esc(r.item_name || item)}</b>${r.item_name && r.item_name !== item ? `<div class="text-muted small">${esc(item)}</div>` : ""}</td>
								<td style="${cell}" ${span}>${esc(__(r.item_type || ""))}</td>`;
							return `<tr>${head}${with_size ? `<td style="${cell}">${esc(r.size || __("All Sizes"))}</td>` : ""}
								<td style="${cell};text-align:right">${cint(r.pieces_per_pack)}</td>
								<td style="${cell};text-align:right"><b>${format_number(r.required_qty, null, 0)}</b> ${esc(r.uom || "")}</td>
								${i ? "" : nexo_production.available_cell(frm, item, cell, span) || ""}</tr>`;
						})
						.join("");
				})
				.join("")}</tbody></table></div>`;
	} else {
		html = `<div class="text-muted">${__("No packing items yet. Click Packing Items to add them.")}</div>`;
	}
	$box.find(".pks-table").html(html);
	const filling = !rows.length || rows.some((r) => !r.item || cint(r.pieces_per_pack) <= 0);
	const chosen = frm.packing_rows_open && frm.packing_rows_open.doc === frm.doc.name && frm.packing_rows_open.open;
	const open = Boolean(filling || chosen);
	field.$wrapper.toggle(open);
	$box.find(".pks-rows").html(`${__("Rows")} (${rows.length}) ${frappe.utils.icon(open ? "up-line" : "down", "sm")}`);
}

// Calculations in one table: fabric, accessories and packing, each with its quantity, a rate to type in and
// the amount, then the totals and the cost per piece. The tables behind it are under "Rows", closed at first.
const COST_TABLES = [
	["fabric_calculation", "Fabric", "fabric", "qty_with_yield"],
	["accessory_calculation", "Accessories", "item", "qty"],
	["packing_calculation", "Packing", "item", "qty"],
];

function show_costing_summary(frm) {
	const first = frm.get_field("fabric_calculation");
	if (!first) return;
	const grids = COST_TABLES.map(([f]) => frm.get_field(f)).filter(Boolean);
	let $box = first.$wrapper.parent().children(".plm-cost-summary");
	if (!$box.length) {
		$box = $(`<div class="plm-cost-summary" style="margin-bottom:15px">
			<div class="pcs-table"></div>
			<div style="margin-top:10px"><a class="pcs-rows nx-toggle" role="button" tabindex="0"></a></div>
		</div>`).insertBefore(first.$wrapper);
		$box.on("click keydown", ".pcs-rows", (e) => {
			if (e.type === "keydown" && e.key !== "Enter") return;
			e.preventDefault();
			frm.cost_rows_open = { doc: frm.doc.name, open: first.$wrapper.css("display") === "none" };
			show_costing_summary(frm);
		});
		// a rate typed here goes into its row; the amounts and totals follow at once, the server confirms on save
		$box.on("change", ".pcs-rate", (e) => {
			const el = e.currentTarget;
			frappe.model.set_value(el.dataset.dt, el.dataset.name, "rate", flt(el.value)).then(() => cost_totals(frm, $box));
		});
	}
	const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
	const cur = (v) => format_currency(v, frm.doc.currency);
	const td = "padding:6px 10px;border:1px solid var(--border-color);vertical-align:middle";
	const th = `${td};background:var(--subtle-fg);font-weight:600;text-align:left;white-space:nowrap`;
	const any = COST_TABLES.some(([f]) => (frm.doc[f] || []).length);
	let html;
	if (any) {
		html = `<div style="overflow-x:auto"><table style="width:100%;border-collapse:collapse">
			<thead><tr><th style="${th}">${__("Item")}</th><th style="${th};text-align:right">${__("Qty")}</th>
				<th style="${th};width:13%;text-align:right">${__("Rate")}</th><th style="${th};text-align:right">${__("Amount")}</th></tr></thead><tbody>
			${COST_TABLES.map(([field, label, item_field, qty_field]) => {
				const rows = frm.doc[field] || [];
				if (!rows.length) return "";
				return `<tr><td colspan="4" style="${td};background:var(--subtle-accent);font-weight:600;border-top:2px solid var(--gray-400)">${__(label)}</td></tr>
					${rows
						.map((r) => {
							const code = r[item_field];
							const name = r.fabric_name || r.item_name || code;
							const uom = esc(r.uom || "");
							// fabric: the yield taken into the quantity
							const yield_note = field === "fabric_calculation" && flt(r.yield_percent) && flt(r.yield_percent) < 100
								? `<div class="text-muted small">${format_number(r.required_qty, null, 3)} / ${flt(r.yield_percent)}%</div>` : "";
							const note = [name !== code ? esc(code) : "", r.item_type ? esc(__(r.item_type)) : ""].filter(Boolean).join(" · ");
							return `<tr><td style="${td}"><b>${esc(name)}</b>${note ? `<div class="text-muted small">${note}</div>` : ""}</td>
								<td style="${td};text-align:right;white-space:nowrap">${format_number(r[qty_field], null, Number.isInteger(flt(r[qty_field])) ? 0 : 3)} ${uom}${yield_note}</td>
								<td style="${td}"><input class="pcs-rate form-control form-control-sm" style="text-align:right" inputmode="decimal"
									data-dt="${r.doctype}" data-name="${r.name}" data-qty="${flt(r[qty_field])}" value="${flt(r.rate) || ""}" placeholder="0"
									${frm.is_new() || frm.doc.docstatus ? "disabled" : ""}></td>
								<td style="${td};text-align:right;white-space:nowrap" data-amount="${r.name}">${cur(r.amount)}</td></tr>`;
						})
						.join("")}
					<tr><td colspan="3" style="${td};text-align:right">${__("{0} Cost", [__(label)])}</td>
						<td style="${td};text-align:right;font-weight:600" data-subtotal="${field}">${cur(0)}</td></tr>`;
			}).join("")}
			<tr style="background:var(--subtle-fg)"><td colspan="3" style="${td};text-align:right;font-weight:600;border-top:2px solid var(--gray-400)">${__("Total Material Cost")}</td>
				<td style="${td};text-align:right;font-weight:700;white-space:nowrap;border-top:2px solid var(--gray-400)" data-total="1"></td></tr>
			<tr style="background:var(--subtle-fg)"><td colspan="3" style="${td};text-align:right;font-weight:600">${__("Material Cost / Piece")}
				<span class="text-muted small">(${__("on {0} pcs ordered", [cint(frm.doc.total_order_qty)])})</span></td>
				<td style="${td};text-align:right;font-weight:700" data-per-piece="1"></td></tr>
			</tbody></table></div>
			<div class="text-muted small" style="margin-top:4px">${__("Type the rates here; they are kept when the quantities change. Save the PLM after.")}</div>`;
	} else {
		html = `<div class="text-muted">${__("The calculation shows here once the parts, accessories and packing are entered and the PLM is saved.")}</div>`;
	}
	$box.find(".pcs-table").html(html);
	if (any) cost_totals(frm, $box);
	const chosen = frm.cost_rows_open && frm.cost_rows_open.doc === frm.doc.name && frm.cost_rows_open.open;
	grids.forEach((f) => f.$wrapper.toggle(Boolean(chosen)));
	if (frm.get_field("section_cost")) frm.toggle_display("section_cost", Boolean(chosen));
	const count = COST_TABLES.reduce((n, [f]) => n + (frm.doc[f] || []).length, 0);
	$box.find(".pcs-rows").html(`${__("Rows")} (${count}) ${frappe.utils.icon(chosen ? "up-line" : "down", "sm")}`);
}

function cost_totals(frm, $box) {
	const cur = (v) => format_currency(v, frm.doc.currency);
	let total = 0;
	COST_TABLES.forEach(([field, , , qty_field]) => {
		let sub = 0;
		(frm.doc[field] || []).forEach((r) => {
			const amount = flt(r[qty_field]) * flt(r.rate);
			sub += amount;
			$box.find(`[data-amount="${r.name}"]`).text(cur(amount));
		});
		$box.find(`[data-subtotal="${field}"]`).text(cur(sub));
		total += sub;
	});
	$box.find("[data-total]").text(cur(total));
	$box.find("[data-per-piece]").text(cur(frm.doc.total_order_qty ? total / frm.doc.total_order_qty : 0));
}

// Artwork in one window: a line per logo, label or hologram with its part, process, placement and picture.
// A picture pasted or uploaded here is saved as an Artwork of its own, ready for the next order.
// the quick buttons; every other Artwork Type is under Add More
const ART_QUICK = ["Chest Logo", "Sleeve Logo", "Back Logo", "Hologram", "Label", "Hang Tag"];
const ART_PROCESSES = ["Embroidery", "Applique Embroidery", "Heat Transfer", "Printing", "Sticker", "Sewn Label", "Other"];

nexo_production.ArtworkDialog = class ArtworkDialog {
	constructor(frm) {
		this.frm = frm;
		this.rows = (frm.doc.artworks || []).map((r) => ({
			team: r.team || "", part: r.part || "", artwork_type: r.artwork_type || "", artwork: r.artwork || "",
			artwork_process: r.artwork_process || "", placement: r.placement || "", image: r.image || "",
		}));
		this.parts = (frm.doc.parts || []).map((p) => p.part_name).filter((p, i, a) => p && a.indexOf(p) === i);
		this.teams = [...new Set((frm.doc.quantities || []).map((q) => q.team).filter(Boolean))];
		this.make();
	}

	make() {
		this.dialog = new frappe.ui.Dialog({
			title: __("Artwork"),
			size: "extra-large",
			static: true,
			no_submit_on_enter: true,
			fields: [{ fieldname: "rows_html", fieldtype: "HTML" }],
			primary_action_label: __("Update"),
			primary_action: () => this.apply(),
		});
		this.dialog.$wrapper.addClass("plm-parts-dialog");
		$(`<style>
			.plm-parts-dialog table { width: 100%; border-collapse: collapse; }
			.plm-parts-dialog th, .plm-parts-dialog td { border: 1px solid var(--border-color); padding: 4px 6px; vertical-align: middle; }
			.plm-parts-dialog th { background: var(--subtle-fg); font-weight: 600; font-size: 12px; white-space: nowrap; }
			.plm-parts-dialog td.c { text-align: center; }
			.plm-parts-dialog .pd-x { border: 0; background: none; color: var(--text-muted); }
			.plm-parts-dialog .art-pic { cursor: pointer; min-height: 44px; display: flex; align-items: center; justify-content: center; }
			.plm-parts-dialog .art-pic img { max-height: 50px; max-width: 110px; }
		</style>`).appendTo(this.dialog.$body);
		this.dialog.get_close_btn().show();
		const $b = this.dialog.$body;
		$b.on("change", "[data-f]", (e) => (this.rows[cint(e.currentTarget.dataset.i)][e.currentTarget.dataset.f] = e.currentTarget.value));
		$b.on("click", ".pd-remove", (e) => {
			this.rows.splice(cint(e.currentTarget.dataset.i), 1);
			this.draw();
		});
		// one more line like this one, e.g. the same logo on another part or for another team
		$b.on("click", ".pd-copy", (e) => {
			const i = cint(e.currentTarget.dataset.i);
			this.rows.splice(i + 1, 0, { ...this.rows[i], part: "", team: "" });
			this.draw();
		});
		$b.on("click", ".art-add", (e) => this.add_line(e.currentTarget.dataset.type));
		$b.on("click", ".art-pic", (e) => this.pick_picture(cint(e.currentTarget.dataset.i)));
		$b.on("click", ".art-more", () => this.add_more());
		$b.on("click", ".art-all", () => {
			this.show_all = !this.show_all;
			this.draw();
		});
		this.types = [];
		this.dialog.show();
		this.load_types().then(() => this.draw());
	}

	load_types() {
		return frappe.db
			.get_list("Artwork Type", { filters: { disabled: 0 }, pluck: "name", limit: 0, order_by: "creation asc" })
			.then((names) => (this.types = names || []));
	}

	// the type buttons: the common ones, or every type after Show All
	buttons() {
		if (this.show_all) return this.types;
		return ART_QUICK.filter((t) => !this.types.length || this.types.includes(t));
	}

	add_line(type) {
		this.rows.push({ team: "", part: "", artwork_type: type, artwork: "", artwork_process: "", placement: "", image: "" });
		this.draw();
	}

	// another type from the list, or a new one typed in, like a new size or color
	add_more() {
		const d = new frappe.ui.Dialog({
			title: __("Add More"),
			fields: [
				{
					fieldname: "artwork_type", fieldtype: "Link", options: "Artwork Type", label: __("Artwork Type"),
					description: __("Pick one, or type a new name and click Create a new Artwork Type"),
					// the types with a button of their own are not offered again
					get_query: () => ({ filters: { disabled: 0, name: ["not in", this.buttons()] } }),
				},
			],
			primary_action_label: __("Add"),
			primary_action: (values) => {
				if (!values.artwork_type) return;
				d.hide();
				this.add_line(values.artwork_type);
			},
		});
		const field = d.get_field("artwork_type");
		// a new type needs only its name
		field.new_doc = () => {
			const name = cstr(field.get_input_value()).trim();
			if (!name) return;
			frappe
				.call({ method: "frappe.client.insert", args: { doc: { doctype: "Artwork Type", artwork_type_name: name } }, freeze: true })
				.then((r) => {
					d.hide();
					this.types.push(r.message.name);
					this.add_line(r.message.name);
					frappe.show_alert({ message: __("Artwork Type {0} made.", [frappe.utils.escape_html(r.message.name)]), indicator: "green" });
				});
		};
		d.get_close_btn().show();
		d.show();
	}

	// Upload or paste (Ctrl + V in the Upload box) the picture of a line
	pick_picture(i) {
		new frappe.ui.FileUploader({
			restrictions: { allowed_file_types: ["image/*"] },
			allow_multiple: false,
			on_success: (file) => {
				const row = this.rows[i];
				row.image = file.file_url;
				// a new picture is a new artwork, made on Update
				row.artwork = "";
				this.draw();
			},
		});
	}

	draw() {
		const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
		const $b = this.dialog.fields_dict.rows_html.$wrapper;
		const select = (r, i, f, list, blank) =>
			`<select class="form-control form-control-sm" data-f="${f}" data-i="${i}">${blank === null ? "" : `<option value="">${esc(blank)}</option>`}${[
				...new Set([...(r[f] ? [r[f]] : []), ...list]),
			]
				.map((v) => `<option value="${esc(v)}" ${v === r[f] ? "selected" : ""}>${esc(__(v))}</option>`)
				.join("")}</select>`;
		const more = this.types.length > this.buttons().length || this.show_all;
		const quick =
			this.buttons()
				.map((t) => `<button type="button" class="btn btn-default btn-xs art-add" data-type="${esc(t)}">+ ${esc(__(t))}</button>`)
				.join(" ") +
			` <button type="button" class="btn btn-xs nx-create art-more" title="${__("Pick another type, or make a new one")}">+ ${__("Add More")}</button>` +
			(more ? ` <button type="button" class="nx-toggle art-all">${this.show_all ? __("Show Less") : __("Show All")} ${frappe.utils.icon(this.show_all ? "up-line" : "down", "sm")}</button>` : "");
		const team_col = this.teams.length || this.rows.some((r) => r.team);
		const table = this.rows.length
			? `<table><thead><tr><th style="width:15%">${__("Artwork Type")}</th><th style="width:15%">${__("Part")}</th>
				${team_col ? `<th style="width:13%">${__("Team")}</th>` : ""}<th style="width:15%">${__("Process")}</th>
				<th>${__("Placement")}</th><th style="width:15%" class="c">${__("Picture")}</th><th style="width:6%"></th></tr></thead>
				<tbody>${this.rows
					.map(
						(r, i) => `<tr>
						<td>${select(r, i, "artwork_type", this.types, null)}</td>
						<td>${select(r, i, "part", this.parts, __("Whole Garment"))}</td>
						${team_col ? `<td>${select(r, i, "team", this.teams, __("All Teams"))}</td>` : ""}
						<td>${select(r, i, "artwork_process", ART_PROCESSES, "")}</td>
						<td><input class="form-control form-control-sm" data-f="placement" data-i="${i}" value="${esc(r.placement)}" placeholder="${__("e.g. CF Chest, 3 cm below collar")}"></td>
						<td class="c"><div class="art-pic" data-i="${i}" title="${__("Click to upload or paste a picture")}">${
							r.image ? `<img src="${esc(r.image)}">` : `<span class="text-muted small">${r.artwork ? esc(r.artwork) : __("Add Picture")}</span>`
						}</div></td>
						<td class="c" style="white-space:nowrap"><button type="button" class="pd-x pd-copy" data-i="${i}" title="${__("One more line like this")}">+</button>
							<button type="button" class="pd-x pd-remove" data-i="${i}" title="${__("Remove")}">&times;</button></td></tr>`
					)
					.join("")}</tbody></table>`
			: `<div class="text-muted" style="margin:8px 0">${__("No artwork yet. Add a line with the buttons above.")}</div>`;
		$b.html(`<div style="margin-bottom:10px;display:flex;gap:6px;flex-wrap:wrap">${quick}</div>${table}
			<div class="text-muted small" style="margin-top:6px">${__(
				"Click Add Picture, then paste a screenshot with Ctrl + V or upload a file. A line without a picture takes the saved artwork of that type, if there is one."
			)}</div>`);
	}

	apply() {
		const frm = this.frm;
		const missing = this.rows.filter((r) => !r.artwork_type);
		if (missing.length) return frappe.msgprint(__("Choose the artwork type of every line."));
		// a new picture becomes an Artwork record first
		const make = this.rows.map((r) => {
			if (!r.image || r.artwork) return Promise.resolve();
			return frappe.db
				.insert({
					doctype: "Artwork",
					artwork_name: [frm.doc.style, r.team, r.artwork_type, r.part].filter(Boolean).join(" "),
					team: r.team || null,
					artwork_type: r.artwork_type,
					artwork_process: r.artwork_process || null,
					image: r.image,
				})
				.then((doc) => (r.artwork = doc.name));
		});
		frappe.dom.freeze(__("Saving artwork..."));
		Promise.all(make)
			.then(() => {
				frm.clear_table("artworks");
				this.rows.forEach((r) =>
					frm.add_child("artworks", {
						team: r.team || null, part: r.part || null, artwork_type: r.artwork_type, artwork: r.artwork || null,
						artwork_process: r.artwork_process || null, placement: r.placement || null, image: r.image || null,
					})
				);
				frm.refresh_field("artworks");
				frm.dirty();
				if (typeof render_artwork === "function") render_artwork(frm);
				show_artwork_bar(frm);
				this.dialog.hide();
				frappe.show_alert({ message: __("Artwork updated. Save the PLM."), indicator: "green" });
			})
			.finally(() => frappe.dom.unfreeze());
	}
};

// Under the artwork pictures: the button for the window, and the table itself under "Rows", closed at first.
function show_artwork_bar(frm) {
	const field = frm.get_field("artworks");
	if (!field) return;
	let $box = field.$wrapper.parent().children(".plm-artwork-bar");
	if (!$box.length) {
		$box = $(`<div class="plm-artwork-bar" style="margin-bottom:15px;display:flex;gap:12px;align-items:center">
			<button type="button" class="btn btn-primary btn-xs paw-edit">${__("Artwork")}</button>
			<a class="paw-rows nx-toggle" role="button" tabindex="0"></a>
		</div>`).insertBefore(field.$wrapper);
		$box.on("click", ".paw-edit", () => frm.doc.docstatus === 0 && new nexo_production.ArtworkDialog(frm));
		$box.on("click keydown", ".paw-rows", (e) => {
			if (e.type === "keydown" && e.key !== "Enter") return;
			e.preventDefault();
			frm.artwork_rows_open = { doc: frm.doc.name, open: field.$wrapper.css("display") === "none" };
			show_artwork_bar(frm);
		});
	}
	const rows = frm.doc.artworks || [];
	const open = Boolean(frm.artwork_rows_open && frm.artwork_rows_open.doc === frm.doc.name && frm.artwork_rows_open.open);
	field.$wrapper.toggle(open);
	$box.find(".paw-rows").html(`${__("Rows")} (${rows.length}) ${frappe.utils.icon(open ? "up-line" : "down", "sm")}`);
}

// The Available column: shown once the stock of the PLM's materials is loaded.
function available_th(frm, th) {
	return nexo_production.available_cell(frm, "", "") === null ? "" : `<th style="${th}">${__("Available")}</th>`;
}

function watch_material_status(frm) {
	frm.material_status_redraw = () => {
		show_fabric_summary(frm);
		show_accessory_summary(frm);
		show_packing_summary(frm);
	};
	if (!frm.material_status_click) {
		frm.material_status_click = true;
		frm.$wrapper.on("click", ".nx-available", () => new nexo_production.PurchaseDialog(frm));
	}
	nexo_production.load_material_status(frm);
}

// The details of one Finished Item: what it is, the packed SKU it is made from and its BOM, each one click away.
function show_finished_item(row) {
	const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
	const link = (doctype, name) =>
		name ? `<a href="/app/${frappe.router.slug(doctype)}/${encodeURIComponent(name)}" target="_blank">${esc(name)}</a>` : `<span class="text-muted">${__("Not made yet")}</span>`;
	const td = "padding:7px 10px;border-bottom:1px solid var(--border-color)";
	const lines = [
		[__("Item"), link("Item", row.item)],
		[__("Item Name"), esc(row.item_name)],
		[__("Color"), esc(row.color)],
		[__("Team"), esc(row.team || "")],
		[__("Size"), esc(row.size)],
		[__("Qty"), format_number(row.qty, null, 0)],
		[__("Packed SKU"), link("Item", row.source_item)],
		[__("BOM"), link("BOM", row.bom)],
	].filter(([, value]) => value !== "");
	frappe.msgprint({
		title: __("Finished Item"),
		message: `<table style="width:100%;border-collapse:collapse">${lines
			.map(([label, value]) => `<tr><td style="${td};width:140px" class="text-muted">${label}</td><td style="${td}">${value}</td></tr>`)
			.join("")}</table>`,
	});
}

// Finished Items as one table of sizes, one line per color and team, like Size Detail.
function show_finished_summary(frm) {
	const field = frm.get_field("finished_items");
	if (!field) return;
	let $box = field.$wrapper.parent().children(".plm-finished-summary");
	if (!$box.length) {
		$box = $(`<div class="plm-finished-summary" style="margin-bottom:15px">
			<div class="pfi-table"></div>
			<div style="margin-top:10px"><a class="pfi-rows nx-toggle" role="button" tabindex="0"></a></div>
		</div>`).insertBefore(field.$wrapper);
		$box.on("click", ".pfi-cell", (e) => {
			const row = (frm.doc.finished_items || []).find((r) => r.name === e.currentTarget.dataset.row);
			if (row) show_finished_item(row);
		});
		$box.on("click keydown", ".pfi-rows", (e) => {
			if (e.type === "keydown" && e.key !== "Enter") return;
			e.preventDefault();
			frm.finished_rows_open = { doc: frm.doc.name, open: field.$wrapper.css("display") === "none" };
			show_finished_summary(frm);
		});
	}
	const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
	const rows = frm.doc.finished_items || [];
	const td = "padding:6px 10px;border:1px solid var(--border-color);vertical-align:middle";
	const th = `${td};background:var(--subtle-fg);font-weight:600;text-align:left;white-space:nowrap`;
	const num = `${td};text-align:right;white-space:nowrap`;
	let html;
	if (rows.length) {
		// sizes in the order of Size Detail
		const order = [...new Set((frm.doc.quantities || []).map((q) => q.size))];
		const sizes = [...new Set(rows.map((r) => r.size || ""))].sort((a, b) => {
			const x = order.indexOf(a), y = order.indexOf(b);
			return (x < 0 ? 999 : x) - (y < 0 ? 999 : y);
		});
		const teams = rows.some((r) => r.team);
		const lines = [];
		const cell = {};
		rows.forEach((r) => {
			const key = `${r.color || ""}\u0000${r.team || ""}`;
			if (!cell[key]) {
				cell[key] = {};
				lines.push({ key, color: r.color, team: r.team, names: [] });
			}
			// the name without its size ending is the same for every size of a colour and team
			const name = r.item_name || "";
			const tail = r.size ? `-${r.size}` : "";
			const base = tail && name.endsWith(tail) ? name.slice(0, -tail.length) : name;
			const line = lines.find((x) => x.key === key);
			if (base && !line.names.includes(base)) line.names.push(base);
			cell[key][r.size || ""] = r;
		});
		const col = sizes.map(() => 0);
		const no_bom = rows.filter((r) => !r.bom).length;
		const body = lines
			.map((l) => {
				let total = 0;
				const cells = sizes
					.map((s, x) => {
						const r = cell[l.key][s];
						if (!r) return `<td style="${num}"></td>`;
						total += flt(r.qty);
						col[x] += flt(r.qty);
						const flag = r.bom ? "" : `<span class="indicator-pill red" style="margin-left:4px" title="${__("No BOM yet")}">!</span>`;
						return `<td style="${num}"><a class="pfi-cell" data-row="${esc(r.name)}" role="button" title="${esc(r.item)}">${format_number(r.qty, null, 0)}</a>${flag}</td>`;
					})
					.join("");
				return `<tr><td style="${td}">${l.names.map(esc).join("<br>")}</td><td style="${td}"><b>${esc(l.color)}</b></td>${teams ? `<td style="${td}">${esc(l.team || "")}</td>` : ""}
					${cells}<td style="${num}"><b>${format_number(total, null, 0)}</b></td></tr>`;
			})
			.join("");
		const grand = col.reduce((a, b) => a + b, 0);
		html = `<div style="overflow-x:auto"><table style="width:100%;border-collapse:collapse">
			<thead><tr><th style="${th}">${__("Item Name")}</th><th style="${th}">${__("Color")}</th>${teams ? `<th style="${th}">${__("Team")}</th>` : ""}
				${sizes.map((s) => `<th style="${th};text-align:right">${esc(s)}</th>`).join("")}<th style="${th};text-align:right">${__("Total")}</th></tr></thead>
			<tbody>${body}</tbody>
			<tfoot><tr style="background:var(--subtle-fg)"><td style="${td}" colspan="${teams ? 3 : 2}"><b>${__("Total")}</b></td>
				${col.map((v) => `<td style="${num}"><b>${format_number(v, null, 0)}</b></td>`).join("")}<td style="${num}"><b>${format_number(grand, null, 0)}</b></td></tr></tfoot>
		</table></div>
		<div class="small" style="margin-top:6px;${no_bom ? "color:var(--red-600)" : "color:var(--text-muted)"}">
			${no_bom
				? __("{0} of {1} Finished Items have no BOM yet. Click Create > BOMs.", [no_bom, rows.length])
				: __("{0} Finished Items, all with a BOM. Click a quantity to see its Item, Packed SKU and BOM.", [rows.length])}
		</div>`;
	} else {
		html = `<div class="text-muted">${__("No Finished Items yet. Click Create > SKUs.")}</div>`;
	}
	$box.find(".pfi-table").html(html);
	const chosen = frm.finished_rows_open && frm.finished_rows_open.doc === frm.doc.name && frm.finished_rows_open.open;
	field.$wrapper.toggle(Boolean(chosen));
	$box.find(".pfi-rows").toggle(rows.length > 0).html(`${__("Rows")} (${rows.length}) ${frappe.utils.icon(chosen ? "up-line" : "down", "sm")}`);
}

frappe.ui.form.on("PLM", {
	refresh(frm) {
		watch_material_status(frm);
		show_artwork_bar(frm);
		show_parts_summary(frm);
		show_fabric_summary(frm);
		show_accessory_summary(frm);
		show_packing_summary(frm);
		show_costing_summary(frm);
		show_finished_summary(frm);
	},
	after_save(frm) {
		nexo_production.load_material_status(frm);
		show_parts_summary(frm);
		show_fabric_summary(frm);
		show_accessory_summary(frm);
		show_packing_summary(frm);
		show_costing_summary(frm);
	},
});

// Figures that follow from what is typed (planned qty, fabric and accessories required, packing, costs) are worked
// out on the server for the open form, without saving, a moment after the typing stops.
function recalc_plm(frm) {
	// the PLM Part and PLM Marker events below also come from a Style's tables; a Style has nothing to work out
	if (frm.doctype !== "PLM") return;
	clearTimeout(frm.recalc_timer);
	frm.recalc_timer = setTimeout(() => {
		if (frm.recalc_running) return recalc_plm(frm);
		frm.recalc_running = true;
		Promise.resolve(frm.call({ method: "recalculate", doc: frm.doc }))
			.then(() => {
				frm.refresh_fields();
				frm.dirty();
				show_parts_summary(frm);
				show_fabric_summary(frm);
				show_accessory_summary(frm);
				show_packing_summary(frm);
				show_costing_summary(frm);
				nexo_production.load_material_status(frm);
			})
			.finally(() => (frm.recalc_running = false));
	}, 400);
}

frappe.ui.form.on("PLM", {
	extra_percent: (frm) => recalc_plm(frm),
	parts_updated: (frm) => recalc_plm(frm),
});

frappe.ui.form.on("PLM Quantity", {
	order_qty: (frm) => recalc_plm(frm),
	quantities_remove: (frm) => recalc_plm(frm),
});

frappe.ui.form.on("PLM Packing Item", {
	item: (frm) => (show_packing_summary(frm), recalc_plm(frm)),
	pieces_per_pack: (frm) => (show_packing_summary(frm), recalc_plm(frm)),
	size: (frm) => recalc_plm(frm),
	packing_items_remove: (frm) => (show_packing_summary(frm), recalc_plm(frm)),
});

frappe.ui.form.on("PLM Accessory", {
	item: (frm) => (show_accessory_summary(frm), recalc_plm(frm)),
	consumption: (frm) => (show_accessory_summary(frm), recalc_plm(frm)),
	size: (frm) => recalc_plm(frm),
	team: (frm) => recalc_plm(frm),
	accessories_remove: (frm) => (show_accessory_summary(frm), recalc_plm(frm)),
});

frappe.ui.form.on("PLM Part", {
	part_name: (frm) => show_parts_summary(frm),
	fabric: (frm) => show_parts_summary(frm),
	marker: (frm) => show_parts_summary(frm),
	parts_remove: (frm) => show_parts_summary(frm),
	// yields change the fabric to buy
	cutting_yield: (frm) => recalc_plm(frm),
	printing_yield: (frm) => recalc_plm(frm),
	designing_yield: (frm) => recalc_plm(frm),
	heat_transfer_yield: (frm) => recalc_plm(frm),
	handwork_yield: (frm) => recalc_plm(frm),
	printing: (frm) => recalc_plm(frm),
	designing: (frm) => recalc_plm(frm),
	heat_transfer: (frm) => recalc_plm(frm),
	handwork: (frm) => recalc_plm(frm),
});

frappe.ui.form.on("PLM Marker", {
	consumption: (frm) => (show_parts_summary(frm), recalc_plm(frm)),
});

frappe.ui.form.on("PLM Marker Color", {
	fabric_color: (frm) => recalc_plm(frm),
});


