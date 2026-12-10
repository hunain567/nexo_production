frappe.ui.form.on("Customer Order", {
	after_save(frm) {
		frm.revising = false;
		frm.refresh();
	},
	setup(frm) {
		const active = { filters: { disabled: 0 } };
		frm.set_query("size", "items", () => active);
		frm.set_query("team", "items", () => active);
		frm.set_query("style", "items", () => active);
	},
	refresh(frm) {
		show_production(frm);
		add_items_button(frm);
		show_size_detail(frm, true);
		const open = ["Confirmed", "In Production"].includes(frm.doc.status);
		// A confirmed order's Style Detail is changed only through Revise Order, with a reason.
		const locked = open && !frm.revising;
		frm.set_df_property("items", "read_only", locked ? 1 : 0);
		frm.set_df_property("revision_reason", "read_only", locked ? 1 : 0);
		frm.set_df_property("revision_reason", "reqd", open && frm.revising ? 1 : 0);
		if (open && !frm.revising && !frm.is_dirty()) {
			frm.add_custom_button(__("Revise Order"), () => {
				frm.revising = true;
				frm.refresh();
				frm.scroll_to_field("revision_reason");
				frappe.show_alert(
					__("Change sizes and quantities, enter the reason and save. PLMs, SKUs and BOMs of the changed styles update on save.")
				);
			});
		}

		if (open && !frm.is_dirty()) {
			const run = (method) =>
				frm.call({ method, doc: frm.doc, freeze: true }).then(() => frm.reload_doc());
			if (!frm.doc.sales_order) {
				frm.add_custom_button(__("Sales Order"), () => run("create_sales_order"), __("Create"));
			} else if (!frm.doc.production_plan) {
				frm.add_custom_button(__("Production Plan"), () => run("create_production_plan"), __("Create"));
			} else if (!frm.doc.work_orders) {
				frm.add_custom_button(__("Work Orders"), () => run("create_work_orders"), __("Create"));
			}
			if (frm.doc.work_orders) {
				frm.add_custom_button(__("Work Orders"), () =>
					frappe.set_route("List", "Work Order", { customer_order: frm.doc.name })
				, __("View"));
			}
		}
		const pending = (frm.doc.styles || []).filter((r) => !r.plm).map((r) => r.style);
		if (frm.is_dirty() || !open || !pending.length) return;

		frm.add_custom_button(__("Create PLM"), () => {
			const make = (style) => frappe.new_doc("PLM", { customer_order: frm.doc.name, style });
			if (pending.length === 1) return make(pending[0]);
			frappe.prompt(
				{ fieldname: "style", fieldtype: "Select", label: __("Style"), options: pending, reqd: 1 },
				(v) => make(v.style),
				__("Create PLM"),
				__("Create")
			);
		});
	},
});

frappe.ui.form.on("Customer Order Item", {
	qty: (frm) => update_total(frm),
	items_remove: (frm) => update_total(frm),
	style: (frm) => show_size_detail(frm),
	color: (frm) => show_size_detail(frm),
	colorway: (frm) => show_size_detail(frm),
	team: (frm) => show_size_detail(frm),
	size: (frm) => show_size_detail(frm),
});

function update_total(frm) {
	frm.set_value("order_qty", (frm.doc.items || []).reduce((s, r) => s + (r.qty || 0), 0));
	show_size_detail(frm);
}

// Connections tab: production status of the whole order and, per style, how far each operation is and
// where the pieces are right now (waiting at which operation, finished, not cut yet).
const COP_COLORS = ["#2a78d6", "#eb6834", "#1baf7a", "#8b5cf6", "#e3a008", "#e5487a", "#0ea5b7", "#6b7280"];

function show_production(frm) {
	const field = frm.get_field("production_status");
	if (field) field.$wrapper.html("");
	if (frm.is_new() || ["Draft", "Cancelled"].includes(frm.doc.status)) {
		if (field) field.$wrapper.html(`<div class="text-muted">${__("Production status shows once the order is confirmed.")}</div>`);
		return;
	}
	frappe
		.call({
			method: "nexo_production.nexo_production.doctype.customer_order.customer_order.production_status",
			args: { customer_order: frm.doc.name },
		})
		.then((r) => {
			const d = r.message;
			if (!d || !frm.dashboard) return;
			const t = d.totals;
			frm.dashboard.add_indicator(
				__("Finished {0} of {1} pcs", [cop_fmt(t.finished), cop_fmt(t.ordered)]),
				t.pct >= 100 ? "green" : t.finished ? "blue" : "orange"
			);
			frm.dashboard.add_indicator(__("Cut {0} pcs", [cop_fmt(t.cut)]), t.cut >= t.ordered ? "green" : "blue");
			const field = frm.get_field("production_status");
			if (!field) return;
			field.$wrapper.html(production_html(frm, d));
			bind_production(frm, field.$wrapper);
		});
}

// done: the day the last of it was booked; still running: the day it started
function cop_date(o) {
	const day = (d) => moment(d).format("DD MMM");
	if (o.pct >= 100 && o.last_on) return `<div class="dt">${__("Done {0}", [day(o.last_on)])}</div>`;
	if (o.first_on) return `<div class="dt">${__("Started {0}", [day(o.first_on)])}</div>`;
	return "";
}

const cop_fmt = (n) => format_number(n || 0, null, n % 1 ? 1 : 0);
const cop_esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));

function production_html(frm, d) {
	const t = d.totals;
	const kpi = (label, value, color, unit) => `
		<div class="cop-kpi"><div class="cop-kpi-l">${label}</div>
		<div class="cop-kpi-v" style="color:${color}">${cop_fmt(value)} <span>${unit || "pcs"}</span></div></div>`;
	const styles = d.styles.map((s) => style_html(s)).join("");
	return `<div class="co-production">
		<div style="font-size:15px;font-weight:600;margin-bottom:12px">${__("Production Status")}</div>
		<style>
			.co-production { padding: 4px 0 8px; width: 100%; }
			.cop-kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; }
			.cop-kpi-l { font-size: 11px; font-weight: 600; letter-spacing: .4px; text-transform: uppercase; color: var(--text-muted); }
			.cop-kpi-v { font-size: 22px; font-weight: 700; } .cop-kpi-v span { font-size: 12px; font-weight: 400; color: var(--text-muted); }
			.cop-bar { height: 10px; border-radius: 6px; background: var(--gray-200, #e5e7eb); overflow: hidden; margin: 10px 0 4px; display: flex; gap: 2px; }
			.cop-bar > div { height: 100%; }
			.cop-note { font-size: 12px; color: var(--text-muted); }
			.cop-style { border: 1px solid var(--border-color); border-radius: 10px; padding: 12px 14px; margin-top: 14px; }
			.cop-head { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
			.cop-head .name { font-weight: 700; font-size: 15px; } .cop-head .sub { color: var(--text-muted); font-size: 12px; }
			.cop-head .pct { margin-left: auto; font-weight: 700; }
			.cop-pipe { display: flex; gap: 6px; overflow-x: auto; padding: 10px 0 4px; }
			.cop-op { flex: 1 0 104px; min-width: 104px; border-radius: 8px; padding: 7px 9px; background: var(--subtle-fg, rgba(0,0,0,.03)); border: 1px solid var(--border-color); }
			.cop-op .n { font-size: 12px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
			.cop-op .q { font-size: 12px; color: var(--text-muted); margin: 2px 0 5px; }
			.cop-op .q b { color: var(--text-color); font-size: 13px; }
			.cop-op .mini { height: 4px; border-radius: 3px; background: var(--gray-200, #e5e7eb); overflow: hidden; }
			.cop-op .mini > div { height: 100%; border-radius: 3px; }
			.cop-op.done { border-color: #16a34a; } .cop-op.out { border-style: dashed; }
			.cop-op .tag { font-size: 10px; color: var(--text-muted); }
			.cop-op .dt { font-size: 11px; color: var(--text-muted); margin-top: 4px; white-space: nowrap; }
			.cop-now { margin-top: 8px; } .cop-now .cop-bar { height: 14px; margin: 4px 0 6px; }
			.cop-legend { display: flex; flex-wrap: wrap; gap: 6px 14px; font-size: 12px; }
			.cop-legend a, .cop-legend span.i { color: var(--text-color); cursor: pointer; white-space: nowrap; }
			.cop-legend i { display: inline-block; width: 9px; height: 9px; border-radius: 2px; margin-right: 5px; }
			@media (max-width: 640px) { .cop-kpis { grid-template-columns: repeat(2, 1fr); } }
		</style>
		<div class="cop-kpis">
			${kpi(__("Ordered"), t.ordered, "var(--text-color)")}
			${kpi(__("Cut"), t.cut, "#2a78d6")}
			${kpi(__("In Process"), t.in_process, "#d97706")}
			${kpi(__("Finished"), t.finished, "#16a34a")}
		</div>
		<div class="cop-bar" title="${t.pct}%">
			<div style="width:${t.ordered ? (t.finished * 100) / t.ordered : 0}%; background:#16a34a"></div>
			<div style="width:${t.ordered ? (t.in_process * 100) / t.ordered : 0}%; background:#f59e0b"></div>
		</div>
		<div class="cop-note">${__("{0}% finished", [t.pct])} · ${__("{0} pcs not cut yet", [cop_fmt(Math.max(t.ordered - t.cut, 0))])} · ${__("{0} style(s)", [d.styles.length])}</div>
		${styles || `<div class="cop-note" style="margin-top:12px">${__("No styles yet.")}</div>`}
	</div>`;
}

function style_html(s) {
	const garment = s.operations.filter((o) => o.stage !== "fabric");
	const pipe = s.operations
		.map((o) => {
			const color = o.pct >= 100 ? "#16a34a" : o.done ? "#2a78d6" : "transparent";
			// fabric steps (kg) show a status, not a percentage
			const fabric_status = o.pct >= 100 ? __("Done") : o.done || o.pct ? __("In Progress") : __("Pending");
			const amount = o.stage === "fabric"
				? `<b style="color:${o.pct >= 100 ? "#16a34a" : o.done || o.pct ? "#2a78d6" : "var(--text-muted)"}">${fabric_status}</b>`
				: `<b>${cop_fmt(o.done)}</b> / ${cop_fmt(o.of)}`;
			return `<div class="cop-op ${o.pct >= 100 ? "done" : ""} ${o.type === "Outsourced" ? "out" : ""}" title="${cop_esc(o.operation)}${o.stage === "fabric" && o.of ? ` · ${cop_fmt(o.done)}/${cop_fmt(o.of)} ${cop_esc(o.uom)}` : ""}">
				<div class="n">${o.pct >= 100 ? "✔ " : ""}${cop_esc(o.operation)}</div>
				<div class="q">${amount}</div>
				<div class="mini"><div style="width:${o.pct}%; background:${color}"></div></div>
				${cop_date(o)}
				${o.type === "Outsourced" ? `<div class="tag">${__("Outsourced")}</div>` : ""}
			</div>`;
		})
		.join("");

	// where the pieces are now: not cut, waiting at each operation (done with the one before), finished
	const parts = [{ label: __("Not cut"), qty: s.not_cut, color: "#9ca3af" }];
	garment.forEach((o, i) => {
		if (o.waiting) parts.push({ label: __("At {0}", [o.operation]), qty: o.waiting, color: COP_COLORS[i % COP_COLORS.length], op: o.operation });
	});
	parts.push({ label: __("Finished"), qty: s.finished, color: "#16a34a" });
	const total = parts.reduce((a, p) => a + p.qty, 0) || 1;
	const bar = parts.filter((p) => p.qty > 0)
		.map((p) => `<div style="width:${(p.qty * 100) / total}%; background:${p.color}" title="${cop_esc(p.label)}: ${cop_fmt(p.qty)}"></div>`)
		.join("");
	const legend = parts.filter((p) => p.qty > 0)
		.map((p) => `<span class="i" ${p.op ? `data-op="${cop_esc(p.op)}"` : ""} data-style="${cop_esc(s.style)}"><i style="background:${p.color}"></i>${cop_esc(p.label)} <b>${cop_fmt(p.qty)}</b></span>`)
		.join("");

	return `<div class="cop-style">
		<div class="cop-head">
			<a class="name" href="${s.plm ? `/app/plm/${encodeURIComponent(s.plm)}` : `/app/style/${encodeURIComponent(s.style)}`}">${cop_esc(s.style)}</a>
			<span class="sub">${cop_esc(s.style_name || "")} · ${cop_fmt(s.qty)} pcs</span>
			<span class="pct" style="color:${s.pct >= 100 ? "#16a34a" : "var(--text-color)"}">${s.pct}%</span>
		</div>
		${pipe ? `<div class="cop-pipe">${pipe}</div>` : `<div class="cop-note">${__("No PLM operations yet.")}</div>`}
		<div class="cop-now">
			<div class="cop-note">${__("Where it is now")}</div>
			<div class="cop-bar">${bar}</div>
			<div class="cop-legend">${legend}</div>
		</div>
	</div>`;
}

function bind_production(frm, $wrapper) {
	$wrapper.find(".cop-legend .i").on("click", function () {
		const filters = { customer_order: frm.doc.name, style: $(this).attr("data-style") };
		const op = $(this).attr("data-op");
		if (op) Object.assign(filters, { next_operation: op, status: ["not in", ["Completed", "Cancelled"]] });
		frappe.set_route("List", "Bundle", filters);
	});
}

// Add Items: pick a style, its colors, teams and sizes, and enter all the quantities in one grid.
// Each quantity becomes a Style Detail row; rows already in the order show up filled in and are updated.
function add_items_button(frm) {
	if (["Shipped", "Cancelled"].includes(frm.doc.status) || !frm.has_perm("write")) return;
	const label = __("Add Items");
	frm.add_custom_button(label, () => open_add_items(frm));
	if (!(frm.doc.items || []).some((r) => r.style)) frm.change_custom_button_type(label, null, "primary");
	frm.get_field("items").grid.add_custom_button(label, () => open_add_items(frm));
}

function open_add_items(frm) {
	frappe.db
		.get_list("Size", { filters: { disabled: 0 }, fields: ["name"], order_by: "sort_order asc, name asc", limit: 0 })
		.then((sizes) => new AddItemsDialog(frm, sizes.map((s) => s.name)));
}

class AddItemsDialog {
	constructor(frm, all_sizes) {
		this.frm = frm;
		this.docname = frm.doc.name;
		// a size switched off later can still be in this order
		const used = (frm.doc.items || []).map((r) => r.size).filter(Boolean);
		this.all_sizes = [...new Set([...all_sizes, ...used])];
		this.colors = [];
		this.teams = [];
		this.sizes = new Set();
		this.typed = {};
		this.make();
	}

	make() {
		this.dialog = new frappe.ui.Dialog({
			title: __("Add Items"),
			size: "extra-large",
			static: true,
			no_submit_on_enter: true,
			fields: [
				{
					fieldname: "style", fieldtype: "Link", label: __("Style"), options: "Style", reqd: 1,
					get_query: () => ({ filters: { disabled: 0 } }),
					onchange: () => this.style_changed(),
				},
				{ fieldtype: "Column Break" },
				{ fieldname: "colorway", fieldtype: "Data", label: __("Colorway"), onchange: () => this.colorway_changed() },
				{ fieldtype: "Section Break" },
				{
					fieldname: "color", fieldtype: "Link", label: __("Color"), options: "Color",
					description: __("Select one or more colors"),
					onchange: () => this.pick("color", this.colors),
				},
				{ fieldname: "color_list", fieldtype: "HTML" },
				{ fieldtype: "Column Break" },
				{
					fieldname: "team", fieldtype: "Link", label: __("Team"), options: "Team",
					description: __("Optional"),
					get_query: () => ({ filters: { disabled: 0 } }),
					onchange: () => this.pick("team", this.teams),
				},
				{ fieldname: "team_list", fieldtype: "HTML" },
				{ fieldtype: "Section Break", label: __("Size") },
				{ fieldname: "size_list", fieldtype: "HTML" },
				{ fieldtype: "Section Break", label: __("Qty") },
				{ fieldname: "qty_grid", fieldtype: "HTML" },
			],
			primary_action_label: __("Add to Order"),
			primary_action: () => this.apply() && this.dialog.hide(),
			secondary_action_label: __("Add and Next Style"),
			secondary_action: () => this.apply() && this.next_style(),
		});
		this.dialog.$wrapper.addClass("add-items-dialog").on("hidden.bs.modal", () => this.dialog.$wrapper.remove());
		$(`<style>
			.add-items-dialog .ai-chip { display: inline-flex; align-items: center; gap: 6px; margin: 0 6px 6px 0; padding: 2px 4px 2px 10px; border: 1px solid var(--border-color); border-radius: 12px; background: var(--subtle-fg); font-size: 13px; }
			.add-items-dialog .ai-chip button { border: 0; background: none; padding: 0 4px; line-height: 1; color: var(--text-muted); }
			.add-items-dialog .ai-sizes { display: grid; grid-template-columns: repeat(auto-fill, minmax(90px, 1fr)); gap: 4px 12px; max-height: 190px; overflow-y: auto; }
			.add-items-dialog .ai-sizes label { display: flex; align-items: center; margin: 0; padding: 3px 0; cursor: pointer; }
			.add-items-dialog .ai-links { margin-bottom: 8px; font-size: 12px; }
			.add-items-dialog .ai-links a { margin-right: 12px; }
			.add-items-dialog .ai-scroll { overflow-x: auto; }
			.add-items-dialog .ai-grid { border-collapse: collapse; }
			.add-items-dialog .ai-grid th, .add-items-dialog .ai-grid td { border: 1px solid var(--border-color); padding: 4px 6px; text-align: right; white-space: nowrap; font-size: 13px; }
			.add-items-dialog .ai-grid th { background: var(--subtle-fg); font-weight: 500; }
			.add-items-dialog .ai-grid .ai-name { position: sticky; left: 0; text-align: left; min-width: 150px; background: var(--fg-color); z-index: 1; }
			.add-items-dialog .ai-grid td.ai-cell { padding: 0; }
			.add-items-dialog .ai-grid input { width: 64px; height: 32px; border: 0; padding: 0 6px; text-align: right; background: transparent; color: var(--text-color); }
			.add-items-dialog .ai-grid input:focus { outline: 2px solid var(--primary); outline-offset: -2px; }
			.add-items-dialog .ai-grid .ai-total { font-weight: 600; }
		</style>`).appendTo(this.dialog.$body);
		this.bind();
		this.draw();
		// a click outside doesn't close the window and lose the entry; the close button does
		this.dialog.get_close_btn().show();
		this.dialog.show();
	}

	get style() {
		return this.dialog.get_value("style") || "";
	}

	get colorway() {
		return (this.dialog.get_value("colorway") || "").trim();
	}

	wrapper(fieldname) {
		return this.dialog.get_field(fieldname).$wrapper;
	}

	// rows of this style and colorway already in the order
	order_rows() {
		return (this.frm.doc.items || []).filter(
			(r) => this.style && r.style === this.style && (r.colorway || "").trim() === this.colorway
		);
	}

	style_changed() {
		if (this.style === this.last_style) return;
		this.last_style = this.style;
		this.typed = {};
		this.load_rows(true);
	}

	colorway_changed() {
		if (this.colorway === this.last_colorway) return;
		this.last_colorway = this.colorway;
		this.load_rows();
	}

	// Show what the order already has. For a new style the selection made for the last one is kept.
	load_rows(replace) {
		const rows = this.order_rows();
		if (rows.length) {
			const values = (field, selected) => [
				...new Set([...(replace ? [] : selected), ...rows.map((r) => r[field]).filter(Boolean)]),
			];
			this.colors = values("color", this.colors);
			this.teams = values("team", this.teams);
			this.sizes = new Set(values("size", [...this.sizes]));
		}
		this.draw();
	}

	// the picked color or team moves from the field to the list below it
	pick(fieldname, list) {
		const value = this.dialog.get_value(fieldname);
		if (!value) return;
		if (!list.includes(value)) list.push(value);
		this.dialog.set_value(fieldname, "");
		this.draw();
	}

	draw() {
		const esc = frappe.utils.escape_html;
		const chips = (field, list) =>
			this.wrapper(`${field}_list`).html(
				list.map((v, i) => `<span class="ai-chip">${esc(v)}<button type="button" data-field="${field}" data-i="${i}" title="${__("Remove")}">&times;</button></span>`).join("")
			);
		chips("color", this.colors);
		chips("team", this.teams);
		this.wrapper("size_list").html(
			`<div class="ai-links"><a data-sizes="all">${__("Select All")}</a><a data-sizes="none">${__("Clear")}</a></div>
			<div class="ai-sizes">${this.all_sizes
				.map((s, i) => `<label><input type="checkbox" data-i="${i}" ${this.sizes.has(s) ? "checked" : ""}>${esc(s)}</label>`)
				.join("")}</div>`
		);
		this.draw_grid();
	}

	draw_grid() {
		const esc = frappe.utils.escape_html;
		const $grid = this.wrapper("qty_grid");
		this.grid_sizes = this.all_sizes.filter((s) => this.sizes.has(s));
		this.existing = {};
		const no_team = new Set();
		this.order_rows().forEach((r) => {
			this.existing[this.key(r.color, r.team, r.size)] = r;
			if (!r.team) no_team.add(r.color);
		});
		this.grid_rows = [];
		this.colors.forEach((color) => {
			if (!this.teams.length || no_team.has(color)) this.grid_rows.push({ color, team: "" });
			this.teams.forEach((team) => this.grid_rows.push({ color, team }));
		});
		if (!this.style || !this.grid_rows.length || !this.grid_sizes.length) {
			this.grid_rows = [];
			$grid.html(`<div class="text-muted">${__("Select Style, Color and Size to enter the quantities.")}</div>`);
			return;
		}
		$grid.html(`
			${this.grid_rows.length > 1 ? `<div class="ai-links"><a class="ai-copy">${__("Copy first row to all rows")}</a></div>` : ""}
			<div class="ai-scroll"><table class="ai-grid">
				<thead><tr><th class="ai-name">${__("Color")}${this.teams.length ? " / " + __("Team") : ""}</th>
					${this.grid_sizes.map((s) => `<th>${esc(s)}</th>`).join("")}<th>${__("Total")}</th></tr></thead>
				<tbody>${this.grid_rows
					.map((r, y) => `<tr><td class="ai-name">${esc([r.color, r.team].filter(Boolean).join(" / "))}</td>
						${this.grid_sizes
							.map((s, x) => `<td class="ai-cell"><input type="text" inputmode="numeric" autocomplete="off" data-y="${y}" data-x="${x}" value="${this.qty(y, x) || ""}" aria-label="${esc([r.color, r.team, s].filter(Boolean).join(" "))}"></td>`)
							.join("")}<td class="ai-total" data-row-total="${y}"></td></tr>`)
					.join("")}</tbody>
				<tfoot><tr><td class="ai-name ai-total">${__("Total")}</td>
					${this.grid_sizes.map((s, x) => `<td class="ai-total" data-col-total="${x}"></td>`).join("")}<td class="ai-total" data-grand-total></td></tr></tfoot>
			</table></div>
			<div class="text-muted small" style="margin-top:8px">${__("Quantities can be pasted from Excel. Clear a quantity to remove its row from the order.")}</div>`);
		this.show_totals();
	}

	key(color, team, size) {
		return JSON.stringify([color, team || "", size]);
	}

	cell_key(y, x) {
		const r = this.grid_rows[y];
		return this.key(r.color, r.team, this.grid_sizes[x]);
	}

	qty(y, x) {
		const key = this.cell_key(y, x);
		return cint(key in this.typed ? this.typed[key] : this.existing[key] && this.existing[key].qty);
	}

	input(y, x) {
		return this.wrapper("qty_grid").find(`input[data-y="${y}"][data-x="${x}"]`);
	}

	set_qty(y, x, value) {
		if (!this.grid_rows[y] || x >= this.grid_sizes.length) return;
		const qty = this.clean(value);
		this.typed[this.cell_key(y, x)] = qty;
		this.input(y, x).val(qty);
	}

	// "1,200" and "1200.00" from Excel are 1200; anything else that is not a number is left empty
	clean(value) {
		const text = String(value == null ? "" : value).trim().replace(/,/g, "").replace(/\.0*$/, "");
		return /^\d+$/.test(text) ? String(cint(text) || "") : "";
	}

	show_totals() {
		const $grid = this.wrapper("qty_grid");
		const cols = this.grid_sizes.map(() => 0);
		let grand = 0;
		this.grid_rows.forEach((r, y) => {
			let total = 0;
			this.grid_sizes.forEach((s, x) => {
				const qty = this.qty(y, x);
				total += qty;
				cols[x] += qty;
			});
			grand += total;
			$grid.find(`[data-row-total="${y}"]`).text(total || "");
		});
		cols.forEach((total, x) => $grid.find(`[data-col-total="${x}"]`).text(total || ""));
		$grid.find("[data-grand-total]").text(grand || "");
	}

	bind() {
		const $body = this.dialog.$body;
		const cell = (el) => [cint($(el).attr("data-y")), cint($(el).attr("data-x"))];
		$body.on("click", ".ai-chip button", (e) => {
			const list = $(e.currentTarget).attr("data-field") === "color" ? this.colors : this.teams;
			list.splice(cint($(e.currentTarget).attr("data-i")), 1);
			this.draw();
		});
		$body.on("change", ".ai-sizes input", (e) => {
			const size = this.all_sizes[cint($(e.currentTarget).attr("data-i"))];
			e.currentTarget.checked ? this.sizes.add(size) : this.sizes.delete(size);
			this.draw_grid();
		});
		$body.on("click", "[data-sizes]", (e) => {
			this.sizes = new Set($(e.currentTarget).attr("data-sizes") === "all" ? this.all_sizes : []);
			this.draw();
		});
		$body.on("click", ".ai-copy", () => {
			for (let y = 1; y < this.grid_rows.length; y++) {
				this.grid_sizes.forEach((s, x) => this.set_qty(y, x, this.qty(0, x)));
			}
			this.show_totals();
		});
		$body.on("input", ".ai-grid input", (e) => {
			const [y, x] = cell(e.currentTarget);
			const digits = e.currentTarget.value.replace(/\D/g, "");
			if (digits !== e.currentTarget.value) e.currentTarget.value = digits;
			this.typed[this.cell_key(y, x)] = digits;
			this.show_totals();
		});
		$body.on("focus", ".ai-grid input", (e) => e.currentTarget.select());
		$body.on("keydown", ".ai-grid input", (e) => {
			const step = { Enter: 1, ArrowDown: 1, ArrowUp: -1 }[e.key];
			const side = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
			if (!step && !side) return;
			e.preventDefault();
			e.stopPropagation();
			const [y, x] = cell(e.currentTarget);
			if (side) {
				// past the last size goes to the next row, before the first size to the row above
				const width = this.grid_sizes.length;
				const next = y * width + x + side;
				if (next >= 0) this.input(Math.floor(next / width), next % width).trigger("focus");
				return;
			}
			// Enter on the last row goes to the top of the next size
			const last = e.key === "Enter" && y === this.grid_rows.length - 1;
			(last ? this.input(0, x + 1) : this.input(y + step, x)).trigger("focus");
		});
		$body.on("paste", ".ai-grid input", (e) => {
			e.preventDefault();
			const [y, x] = cell(e.currentTarget);
			const text = e.originalEvent.clipboardData.getData("text").replace(/\r/g, "").replace(/\n+$/, "");
			text.split("\n").forEach((line, dy) =>
				line.split("\t").forEach((value, dx) => this.set_qty(y + dy, x + dx, value))
			);
			this.show_totals();
		});
	}

	// Write the grid into Style Detail. Only rows shown in the grid are touched.
	apply() {
		const frm = this.frm;
		if (frm.doc.name !== this.docname) {
			frappe.msgprint(__("Another Customer Order is open now. Close this window and click Add Items again."));
			return false;
		}
		if (!this.grid_rows.length) {
			frappe.msgprint(__("Select Style, Color and Size, and enter the quantities."));
			return false;
		}
		const add = [], update = [], remove = [];
		this.grid_rows.forEach((r, y) =>
			this.grid_sizes.forEach((size, x) => {
				const qty = this.qty(y, x);
				const row = this.existing[this.cell_key(y, x)];
				if (row && !qty) remove.push(row);
				else if (row && qty !== row.qty) update.push([row, qty]);
				else if (!row && qty) add.push({ style: this.style, colorway: this.colorway, team: r.team, color: r.color, size, qty });
			})
		);
		if (!add.length && !update.length && !remove.length) {
			if (Object.keys(this.existing).length) return true;
			frappe.msgprint(__("Enter at least one quantity."));
			return false;
		}

		const revise = ["Confirmed", "In Production"].includes(frm.doc.status);
		// the empty first row of a new order
		const blank = (frm.doc.items || []).filter((r) => !r.style && !r.color && !r.size && !r.qty);
		[...blank, ...remove].forEach((r) => frappe.model.clear_doc(r.doctype, r.name));
		update.forEach(([row, qty]) => (row.qty = qty));
		add.forEach((values) => frm.add_child("items", values));
		frm.dirty();
		if (revise && !frm.revising) {
			frm.revising = true;
			frm.refresh();
		}
		frm.refresh_field("items");
		update_total(frm);
		show_size_detail(frm, true);
		let message = __("{0} rows added, {1} updated, {2} removed.", [add.length, update.length, remove.length]);
		if (revise) message += " " + __("Enter the Revision Reason and save.");
		frappe.show_alert({ message, indicator: "green" });
		return true;
	}

	// Sizes, colors and teams stay selected for the next style.
	next_style() {
		this.typed = {};
		this.last_style = "";
		this.last_colorway = "";
		this.dialog.set_values({ style: "", colorway: "" });
		this.draw();
		this.dialog.get_field("style").$input.trigger("focus");
	}
}

// Style Detail as a table of sizes, one line per style, color, colorway and team, like Size Detail in the PLM.
// The rows themselves are under "Rows", open while they are being filled in or revised.
function show_size_detail(frm, set_rows) {
	const field = frm.get_field("items");
	const $section = field.$wrapper.parent();
	let $detail = $section.children(".co-size-detail");
	if (!$detail.length) {
		$detail = $(`<div class="co-size-detail" style="margin-bottom:15px">
			<div class="co-matrix"></div>
			<a class="co-rows" role="button" tabindex="0" style="display:inline-block;margin-top:12px;font-weight:600"></a>
		</div>`).insertBefore(field.$wrapper);
		$detail.on("click keydown", ".co-rows", (e) => {
			if (e.type === "keydown" && e.key !== "Enter") return;
			e.preventDefault();
			frm.rows_open = { doc: frm.doc.name, open: field.$wrapper.css("display") === "none" };
			open_rows(frm);
		});
	}
	const rows = (frm.doc.items || []).filter((r) => r.style && r.color && r.size && r.qty > 0);
	$detail.toggle(rows.length > 0);
	$detail.find(".co-matrix").html(rows.length ? size_detail_html(rows, frm.size_order || {}) : "");
	if (set_rows || !rows.length) open_rows(frm);

	if (!frm.size_order) {
		frm.size_order = {};
		frappe.db.get_list("Size", { fields: ["name", "sort_order"], limit: 0 }).then((sizes) => {
			sizes.forEach((z) => (frm.size_order[z.name] = z.sort_order || 0));
			show_size_detail(frm);
		});
	}
}

function open_rows(frm) {
	const items = frm.doc.items || [];
	const filling = !items.length || items.some((r) => !r.style || !r.color || !r.size || !(r.qty > 0));
	const chosen = frm.rows_open && frm.rows_open.doc === frm.doc.name ? frm.rows_open.open : frm.revising;
	const open = Boolean(filling || chosen);
	const $wrapper = frm.get_field("items").$wrapper;
	$wrapper.toggle(open);
	$wrapper.siblings(".co-size-detail").find(".co-rows")
		.html(`${__("Rows")} (${items.length}) ${frappe.utils.icon(open ? "up-line" : "down", "sm")}`);
}

function size_detail_html(rows, size_order) {
	const esc = (v) => frappe.utils.escape_html(v || "");
	// sizes with the same Sort Order stay in the order of the rows
	const sizes = [...new Set(rows.map((r) => r.size))].sort((a, b) => (size_order[a] || 0) - (size_order[b] || 0));
	const styles = [...new Set(rows.map((r) => r.style))];
	const total = (list, size) => list.reduce((t, r) => t + (!size || r.size === size ? r.qty : 0), 0);
	const cells = (list, bold) =>
		[...sizes, null]
			.map((size) => {
				const qty = total(list, size);
				const strong = bold || !size ? "font-weight:600" : "";
				return qty ? `<td class="text-right" style="${strong}">${qty}</td>` : `<td class="text-right text-muted">-</td>`;
			})
			.join("");

	const body = styles
		.map((style) => {
			const in_style = rows.filter((r) => r.style === style);
			const lines = {};
			in_style.forEach((r) => {
				const key = JSON.stringify([r.color, (r.colorway || "").trim(), r.team || ""]);
				(lines[key] = lines[key] || []).push(r);
			});
			const keys = Object.keys(lines);
			const html = keys
				.map((key, i) => {
					const [color, colorway, team] = JSON.parse(key);
					return `<tr>${i ? "" : `<td rowspan="${keys.length}"><b>${esc(style)}</b></td>`}
						<td><b>${esc(color)}</b></td><td>${esc(colorway)}</td><td>${esc(team)}</td>${cells(lines[key])}</tr>`;
				})
				.join("");
			// a subtotal only helps when there is more than one style and line
			return styles.length > 1 && keys.length > 1
				? `${html}<tr style="background:var(--subtle-fg)"><td colspan="4">${__("Total")} ${esc(style)}</td>${cells(in_style, true)}</tr>`
				: html;
		})
		.join("");

	return `<div style="overflow-x:auto"><table class="table table-bordered table-sm" style="margin:0">
		<thead><tr><th>${__("Style")}</th><th>${__("Color")}</th><th>${__("Colorway")}</th><th>${__("Team")}</th>
			${sizes.map((z) => `<th class="text-right">${esc(z)}</th>`).join("")}<th class="text-right">${__("Total")}</th></tr></thead>
		<tbody>${body}<tr style="background:var(--subtle-fg)"><td colspan="4"><b>${__("Total")}</b></td>${cells(rows, true)}</tr></tbody>
	</table></div>`;
}
