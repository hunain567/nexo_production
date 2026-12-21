frappe.ui.form.on("Customer Order", {
	after_save(frm) {
		frm.revising = false;
		if (frm.from_order_status) {
			// started from Order Status > Add Customer Order: back to the list, where it now shows
			frm.from_order_status = false;
			frappe.nexo_order_status_new = frm.doc.name;
			// after the form has finished moving to the saved order's address
			setTimeout(() => frappe.set_route("order-status"), 300);
			return;
		}
		frm.refresh();
	},
	setup(frm) {
		const active = { filters: { disabled: 0 } };
		frm.set_query("size", "items", () => active);
		frm.set_query("team", "items", () => active);
		frm.set_query("style", "items", () => active);
		frm.set_query("designer", () => ({
			query: "nexo_production.nexo_production.doctype.customer_order.customer_order.designer_query",
		}));
	},
	refresh(frm) {
		show_production(frm);
		// A minimal screen: only the order header and Style Detail. The sections below it (Styles, Totals,
		// Sales and Production, Order Details, More) stay in the document but are not shown; Revision shows
		// only while an order is being revised, as its reason is needed then.
		["section_styles", "section_totals", "section_sales", "section_dates", "section_more"].forEach((f) =>
			frm.toggle_display(f, false)
		);
		frm.toggle_display("section_revision", Boolean(frm.revising));
		compact_header(frm);
		// the left sidebar starts closed so the order gets the full width; the toggle next to the title opens it
		if (!frm.sidebar_closed_once && !(frappe.utils.is_xs() || frappe.utils.is_sm())) {
			frm.sidebar_closed_once = true;
			frm.page.wrapper.find(".layout-side-section").hide();
			frm.page.update_sidebar_icon();
		}
		if (!frm.is_new()) frm.add_custom_button(__("Print"), () => print_order_sheet(frm));
		add_items_button(frm);
		frm.style_info = {};
		show_size_detail(frm, true);
		if (frappe.nexo_order_style && frm.is_new()) {
			// came from Create > Customer Order in a Style
			open_add_items(frm, "", frappe.nexo_order_style);
			delete frappe.nexo_order_style;
		}
		if (frappe.nexo_order_from_status && frm.is_new()) {
			// came from Order Status > Add Customer Order with the header filled in: the styles next
			delete frappe.nexo_order_from_status;
			frm.from_order_status = true;
			open_add_items(frm);
		}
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
			} else {
				show_production_setup(frm);
			}
			if (frm.doc.work_orders) {
				frm.add_custom_button(__("Work Orders"), () =>
					frappe.set_route("List", "Work Order", { customer_order: frm.doc.name })
				, __("View"));
			}
		}
		if (open && !frm.is_dirty() && (frm.doc.styles || []).some((r) => r.plm) && frappe.model.can_create("Cutting Plan")) {
			frm.add_custom_button(__("Cutting Plan"), () => void new nexo_production.CuttingPlanDialog({ customer_order: frm.doc.name }), __("Create"));
		}
		const pending = (frm.doc.styles || []).filter((r) => !r.plm).map((r) => r.style);
		if (frm.is_dirty() || !open || !pending.length) return;

		frm.add_custom_button(__("Create PLM"), () => create_plms(frm));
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

// The order header in one tight block: PO Number, Customer, Order Date, Ship Date on one line and Status,
// Designer on the next, instead of two tall columns. Only the layout changes; the fields stay as they are.
function compact_header(frm) {
	if (!document.getElementById("co-compact-header")) {
		$(`<style id="co-compact-header">
			/* all on one line: PO, Customer, Order Date, Ship Date, Category, Status, Designer, Machine, Urgent */
			.co-compact .section-body { display: grid; grid-template-columns: minmax(0, 1.4fr) minmax(0, 1.4fr) repeat(6, minmax(0, 1fr)) auto;
				column-gap: 14px; padding: 0 15px; }
			/* a label stays on one line so every box sits on the same line */
			.co-compact .control-label { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
			.co-compact .section-body > .form-column, .co-compact .section-body > .form-column > form { display: contents; }
			.co-compact .frappe-control { margin-bottom: 10px; }
			.co-compact .help-box { display: none; }
			.co-compact [data-fieldname="customer_po_number"] { order: 1; } .co-compact [data-fieldname="customer"] { order: 2; }
			.co-compact [data-fieldname="order_date"] { order: 3; } .co-compact [data-fieldname="ship_date"] { order: 4; }
			.co-compact [data-fieldname="order_category"] { order: 5; } .co-compact [data-fieldname="status"] { order: 6; }
			.co-compact [data-fieldname="designer"] { order: 7; } .co-compact [data-fieldname="machine"] { order: 8; }
			/* Urgent's label sits on the labels' line, its box on the boxes' line, like the fields beside it */
			.co-compact [data-fieldname="urgent"] { order: 9; white-space: nowrap; }
			.co-compact [data-fieldname="urgent"] .checkbox { margin: 0; }
			.co-compact [data-fieldname="urgent"] label { display: flex; flex-direction: column; align-items: center; gap: 0; margin: 0; padding: 0; }
			.co-compact [data-fieldname="urgent"] .label-area { order: -1; font-size: var(--text-sm, 13px); color: var(--text-muted);
				line-height: 1.5; margin: 0 0 10px 0; padding: 0; }
			.co-compact [data-fieldname="urgent"] .input-area, .co-compact [data-fieldname="urgent"] .disp-area { display: flex !important;
				align-items: center; height: var(--input-height, 32px); }
			.co-compact [data-fieldname="urgent"] .disp-area[style*="none"] { display: none !important; }
			.co-compact [data-fieldname="urgent"] input { margin: 0 !important; }
			@media (max-width: 1199px) { .co-compact .section-body { grid-template-columns: repeat(5, minmax(0, 1fr)); column-gap: 24px; } }
			@media (max-width: 767px) { .co-compact .section-body { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
		</style>`).appendTo("head");
	}
	// the customer's name is already shown with the Customer link
	frm.toggle_display("customer_name", false);
	frm.set_df_property("order_category", "reqd", 1);
	frm.fields_dict.customer_po_number.$wrapper.closest(".form-section").addClass("co-compact");
}

// One click makes the PLM of every style that has none yet.
function create_plms(frm) {
	frm.call({ method: "create_plms", doc: frm.doc, freeze: true, freeze_message: __("Creating PLMs...") }).then((r) => {
		const { made, skipped } = r.message;
		// a single style opens on its PLM, or on a new one to fill by hand
		if (made.length + skipped.length === 1) {
			if (made.length) frappe.set_route("Form", "PLM", made[0].plm);
			else {
				frappe.new_doc("PLM", { customer_order: frm.doc.name, style: skipped[0].style });
				frappe.show_alert({ message: frappe.utils.escape_html(skipped[0].reason), indicator: "orange" }, 10);
			}
			return;
		}
		const esc = frappe.utils.escape_html;
		const row = (style, text) => `<tr><td><b>${esc(style)}</b></td><td>${text}</td></tr>`;
		const link = (doctype, name) => `<a href="/app/${doctype}/${encodeURIComponent(name)}">${esc(name)}</a>`;
		frappe.msgprint({
			title: __("{0} PLMs created, {1} not created", [made.length, skipped.length]),
			indicator: skipped.length ? "orange" : "green",
			message: `<table class="table table-bordered table-sm" style="margin:0"><tbody>
				${made.map((m) => row(m.style, link("plm", m.plm) + (m.no_parts ? ` <span class="text-muted">· ${__("Parts to be added")}</span>` : ""))).join("")}
				${skipped.map((m) => row(m.style, `<span class="text-danger">${esc(m.reason)}</span> · <a href="/app/style/${encodeURIComponent(m.style)}" target="_blank" rel="noopener">${__("Open Style")}</a>`)).join("")}
			</tbody></table>`,
		});
		frm.reload_doc();
	});
}

function update_total(frm) {
	frm.set_value("order_qty", (frm.doc.items || []).reduce((s, r) => s + (r.qty || 0), 0));
	show_size_detail(frm);
}

// Connections tab: production status of the whole order and, per style, how far each operation is and
// where the pieces are right now (waiting at which operation, finished, not cut yet).
const COP_COLORS = ["#2a78d6", "#eb6834", "#1baf7a", "#8b5cf6", "#e3a008", "#e5487a", "#0ea5b7", "#6b7280"];

function show_production(frm) {
	const field = frm.get_field("production_status");
	// the production status comes first in Connections, the links to other documents under it
	const section = field && field.$wrapper.closest(".form-section");
	if (section && section.length && frm.dashboard && frm.dashboard.parent) frm.dashboard.parent.insertAfter(section);
	// Stats and Connections start closed each time an order is opened; a click opens them
	if (frm.dashboard && frm.closed_for !== frm.doc.name) {
		frm.closed_for = frm.doc.name;
		[frm.dashboard.stats_area, frm.dashboard.links_area].forEach((area) => {
			if (!area || !area.body) return;
			// not area.collapse(): it would remember "closed" for every other form too
			area.body.addClass("hide");
			area.head && area.head.addClass("collapsed");
			area.set_icon && area.set_icon(true);
		});
	}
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

// Add Style: pick the customer, one of its styles, the colors and sizes, and enter all the quantities in one grid.
// Each quantity becomes a Style Detail row. Edit in the size table opens the same window for a style of the order.
function can_edit_items(frm) {
	return !["Shipped", "Cancelled"].includes(frm.doc.status) && frm.has_perm("write");
}

// The Customer Order Sheet, ready to print, in a new tab.
function print_order_sheet(frm) {
	if (frm.is_dirty()) return void frappe.msgprint(__("Save first."));
	const args = new URLSearchParams({
		doctype: frm.doctype,
		name: frm.doc.name,
		format: "Customer Order Sheet",
		no_letterhead: 1,
		trigger_print: 1,
	});
	window.open(`/printview?${args}`, "_blank");
}

function add_items_button(frm) {
	if (!can_edit_items(frm)) return;
	const label = __("Add Style");
	frm.add_custom_button(label, () => open_add_items(frm));
	if (!(frm.doc.items || []).some((r) => r.style)) frm.change_custom_button_type(label, null, "primary");
	frm.get_field("items").grid.add_custom_button(label, () => open_add_items(frm));
}

function open_add_items(frm, style, new_style) {
	frappe.db
		.get_list("Size", { fields: ["name", "sort_order", "disabled"], order_by: "sort_order asc, name asc", limit: 0 })
		.then((sizes) => {
			frm.size_order = frm.size_order || {};
			sizes.forEach((z) => (frm.size_order[z.name] = z.sort_order || 0));
			new AddItemsDialog(frm, sizes.filter((s) => !s.disabled).map((s) => s.name), style, new_style);
		});
}

// Photo, name and category of the styles, fetched once and kept on the form.
function load_style_info(frm, styles) {
	frm.style_info = frm.style_info || {};
	const info = frm.style_info;
	const missing = styles.filter((s) => s && !info[s]);
	if (!missing.length) return Promise.resolve(false);
	missing.forEach((s) => (info[s] = {}));
	return frappe.db
		.get_list("Style", { filters: { name: ["in", missing] }, fields: ["name", "style_name", "dress_category", "gender", "image", "description"], limit: 0 })
		.then((rows) => {
			rows.forEach((r) => Object.assign(info[r.name], r));
			return true;
		});
}

function style_photo(frm, style, px) {
	const { image } = (frm.style_info || {})[style] || {};
	if (!image) return "";
	const url = frappe.utils.escape_html(image);
	return `<a href="${url}" target="_blank" rel="noopener" title="${__("Open photo")}"><img src="${url}" alt="" style="width:${px}px;height:${px}px;object-fit:contain;background:#fff;border:1px solid var(--border-color);border-radius:6px"></a>`;
}

function remove_style(frm, style, done) {
	const rows = (frm.doc.items || []).filter((r) => r.style === style);
	frappe.confirm(__("Remove style {0} and its {1} rows from this order?", [frappe.utils.escape_html(style), rows.length]), () => {
		rows.forEach((r) => frappe.model.clear_doc(r.doctype, r.name));
		items_changed(frm, 0, 0, rows.length);
		if (done) done();
	});
}

// After the window changed Style Detail: a confirmed order goes into Revise Order.
function items_changed(frm, added, updated, removed) {
	const revise = ["Confirmed", "In Production"].includes(frm.doc.status);
	frm.dirty();
	if (revise && !frm.revising) {
		frm.revising = true;
		frm.refresh();
	}
	frm.refresh_field("items");
	update_total(frm);
	show_size_detail(frm, true);
	let message = __("{0} rows added, {1} updated, {2} removed.", [added, updated, removed]);
	if (revise) message += " " + __("Enter the Revision Reason and save.");
	frappe.show_alert({ message, indicator: "green" });
}

// The color code of a color name the browser knows: "Pink", or the last known word, as "Red" in "Cardinal Red".
function color_hex(name) {
	const words = cstr(name).trim().toLowerCase().split(/\s+/).filter(Boolean);
	const tries = [words.join(""), ...words.slice().reverse()];
	const ctx = document.createElement("canvas").getContext("2d");
	for (const word of tries) {
		ctx.fillStyle = "#010203";
		ctx.fillStyle = word;
		if (ctx.fillStyle !== "#010203") return ctx.fillStyle.startsWith("#") ? ctx.fillStyle : "";
	}
	return "";
}

// The text of a Text Editor value, its paragraphs on lines of their own.
function plain_text(html) {
	const text = cstr(html).replace(/<\/p>|<br\s*\/?>/gi, "\n");
	return $("<div>").html(text).text().replace(/\n{2,}/g, "\n").trim();
}

// The sizes shown at first in Add Style: S, M, L, XL and 2XL (or XXL where 2XL is not made).
function default_sizes(all_sizes) {
	const has = new Set(all_sizes);
	return ["S", "M", "L", "XL", has.has("2XL") ? "2XL" : "XXL"].filter((s) => has.has(s));
}

class AddItemsDialog {
	constructor(frm, all_sizes, edit_style, new_style) {
		this.frm = frm;
		this.docname = frm.doc.name;
		this.edit_style = edit_style || "";
		this.start_style = new_style || "";
		// a size switched off later can still be in this order
		const used = (frm.doc.items || []).map((r) => r.size).filter(Boolean);
		// smallest first (the Size's Sort Order)
		const rank = frm.size_order || {};
		this.all_sizes = [...new Set([...all_sizes, ...used])].sort((a, b) => (rank[a] || 0) - (rank[b] || 0) || a.localeCompare(b));
		this.sizes = new Set();
		// the common sizes show at first; Show All Sizes shows the rest, Add Size makes a new one
		this.type_sizes = default_sizes(this.all_sizes);
		this.last_type = "";
		this.show_all = false;
		// one line per color, colorway and team; qty by size, and the order's own rows by size
		this.lines = [];
		// teams of the style: every color gets a line for each team
		this.teams = [];
		// a "Create a new ..." window is open for this field
		this.making = {};
		// {team: colorway} of the chosen style, so a team brings its colorway
		this.team_colorway = {};
		this.make();
	}

	make() {
		const edit = this.edit_style;
		// with a PLM made for it, the style stays; its colors, sizes and quantities can change
		const has_plm = (this.frm.doc.styles || []).some((r) => r.style === edit && r.plm);
		this.dialog = new frappe.ui.Dialog({
			title: edit ? __("Edit Style {0}", [edit]) : __("Add Style"),
			size: "extra-large",
			static: true,
			no_submit_on_enter: true,
			fields: [
				{
					fieldname: "customer", fieldtype: "Link", label: __("Customer"), options: "Customer", reqd: 1, only_select: 1,
					default: this.frm.doc.customer,
					// an order with styles in it stays with its customer
					read_only: this.frm.doc.customer && (this.frm.doc.items || []).some((r) => r.style) ? 1 : 0,
					onchange: () => this.customer_changed(),
				},
				{ fieldtype: "Column Break" },
				{
					fieldname: "customer_po_number", fieldtype: "Data", label: __("Customer PO Number"), reqd: 1,
					default: this.frm.doc.customer_po_number,
					onchange: () => this.set_po_number(),
				},
				{ fieldtype: "Column Break" },
				{
					fieldname: "order_category", fieldtype: "Select", label: __("Order Category"), options: ["", "Club", "Bulk"],
					reqd: 1, default: this.frm.doc.order_category,
					onchange: () => {
						const value = this.dialog.get_value("order_category");
						if (value && value !== this.frm.doc.order_category) this.frm.set_value("order_category", value);
					},
				},
				{ fieldtype: "Column Break" },
				{
					fieldname: "designer", fieldtype: "Link", label: __("Designer"), options: "User",
					default: this.frm.doc.designer,
					get_query: () => ({ query: "nexo_production.nexo_production.doctype.customer_order.customer_order.designer_query" }),
					onchange: () => this.set_header("designer"),
				},
				{ fieldtype: "Column Break" },
				{
					fieldname: "machine", fieldtype: "Select", label: __("Machine"),
					// the same list as the order's Machine field
					options: (frappe.meta.get_docfield("Customer Order", "machine") || {}).options || "",
					default: this.frm.doc.machine,
					onchange: () => this.set_header("machine"),
				},
				{ fieldtype: "Column Break" },
				{
					fieldname: "style", fieldtype: "Link", label: __("Style"), options: "Style", reqd: 1,
					read_only: edit && has_plm ? 1 : 0,
					depends_on: "eval:doc.customer",
					get_query: () => ({ filters: { disabled: 0, customer: this.frm.doc.customer || "" } }),
					get_route_options_for_new_doc: () => ({ customer: this.frm.doc.customer }),
					onchange: () => this.style_changed(),
				},
				{
					// the Style's own Description: saved on the Style with Add to Order, Add and Next Style or Update
					fieldname: "style_description", fieldtype: "Small Text", label: __("Description"),
					depends_on: "eval:doc.style",
					read_only: frappe.model.can_write("Style") ? 0 : 1,
					onchange: () => this.keep_description(),
				},
				{ fieldname: "style_preview", fieldtype: "HTML" },
				{ fieldtype: "Column Break" },
				{
					fieldname: "color", fieldtype: "Link", label: __("Color"), options: "Color",
					description: __("Select one or more colors"),
					// colors already chosen are not offered again
					get_query: () => ({ filters: { name: ["not in", this.lines.map((l) => l.color)] } }),
				},
				{ fieldname: "color_list", fieldtype: "HTML" },
				{ fieldtype: "Column Break" },
				{
					fieldname: "team", fieldtype: "Link", label: __("Team"), options: "Team",
					description: __("Optional. Every color gets a line for each team."),
					get_query: () => ({ filters: { disabled: 0, name: ["not in", this.teams] } }),
				},
				{ fieldname: "team_list", fieldtype: "HTML" },
				{
					fieldname: "colorway", fieldtype: "Data", label: __("Colorway"),
					description: __("Optional. Entered once, it goes on every line of this style."),
					onchange: () => this.colorway_changed(),
				},
				{ fieldtype: "Section Break", label: __("Size") },
				{
					// not shown: the common sizes come first and Show All Sizes shows the rest
					fieldname: "size_type", fieldtype: "Link", label: __("Size Type"), options: "Size Type", only_select: 1,
					hidden: 1,
					get_query: () => ({ filters: { disabled: 0, customer: ["in", [this.frm.doc.customer || "", ""]] } }),
					onchange: () => this.size_type_changed(),
				},
				{ fieldname: "size_list", fieldtype: "HTML" },
				{ fieldtype: "Section Break", label: __("Qty") },
				{ fieldname: "qty_grid", fieldtype: "HTML" },
			],
			primary_action_label: edit ? __("Update") : __("Add to Order"),
			primary_action: () => this.apply(() => this.dialog.hide()),
			secondary_action_label: edit ? __("Remove Style") : __("Add and Next Style"),
			secondary_action: () =>
				edit
					? remove_style(this.frm, edit, () => this.dialog.hide())
					: this.apply(() => this.next_style()),
		});
		this.dialog.$wrapper.addClass("add-items-dialog").on("hidden.bs.modal", () => {
			$(document).off("hidden.bs.modal.add_items");
			this.dialog.$wrapper.remove();
		});
		// a message or prompt closed on top of this window stops it from scrolling
		$(document).on("hidden.bs.modal.add_items", () => $("body").addClass("modal-open"));
		$(`<style>
			.add-items-dialog .ai-chip { display: inline-flex; align-items: center; gap: 6px; margin: 0 6px 6px 0; padding: 2px 4px 2px 10px; border: 1px solid var(--border-color); border-radius: 12px; background: var(--subtle-fg); font-size: 13px; }
			.add-items-dialog .ai-chip button, .add-items-dialog .ai-act button { border: 0; background: none; padding: 0 4px; line-height: 1; color: var(--text-muted); }
			/* sizes as buttons of one size on one line, a ticked one filled; Add Size is the last of them */
			.add-items-dialog .ai-links { margin-bottom: 10px; display: flex; gap: 6px; flex-wrap: wrap; }
			.add-items-dialog .ai-sizes { display: flex; flex-wrap: wrap; gap: 8px; max-height: 200px; overflow-y: auto; padding: 2px; }
			.add-items-dialog .ai-sizes label, .add-items-dialog .ai-sizes .ai-add-size { position: relative; display: inline-flex;
				align-items: center; justify-content: center; min-width: 52px; height: 32px; margin: 0; padding: 0 12px;
				border: 1px solid var(--border-color); border-radius: var(--border-radius, 6px); background: var(--fg-color);
				font-size: 13px; font-weight: 500; color: var(--text-color); cursor: pointer; user-select: none; white-space: nowrap; }
			.add-items-dialog .ai-sizes label:hover { border-color: var(--primary); }
			.add-items-dialog .ai-sizes input { position: absolute; opacity: 0; width: 0; height: 0; margin: 0; pointer-events: none; }
			.add-items-dialog .ai-sizes label:has(input:checked) { background: var(--primary); border-color: var(--primary); color: #fff; }
			.add-items-dialog .ai-sizes label:has(input:focus-visible) { outline: 2px solid var(--primary); outline-offset: 2px; }
			.add-items-dialog .ai-sizes .ai-add-size { border-style: dashed; color: var(--text-muted); font-weight: 400; gap: 4px; }
			.add-items-dialog .ai-sizes .ai-add-size:hover { border-color: var(--primary); color: var(--primary); }
			.add-items-dialog .ai-scroll { overflow-x: auto; }
			.add-items-dialog .ai-grid { border-collapse: collapse; }
			.add-items-dialog .ai-grid th, .add-items-dialog .ai-grid td { border: 1px solid var(--border-color); padding: 4px 6px; text-align: right; white-space: nowrap; font-size: 13px; }
			.add-items-dialog .ai-grid th { background: var(--subtle-fg); font-weight: 500; }
			.add-items-dialog .ai-grid .ai-name { position: sticky; left: 0; text-align: left; min-width: 130px; background: var(--fg-color); z-index: 1; }
			.add-items-dialog .ai-grid td.ai-cell { padding: 0; }
			.add-items-dialog .ai-grid input { width: 64px; height: 32px; border: 0; padding: 0 6px; text-align: right; background: transparent; color: var(--text-color); }
			.add-items-dialog .ai-grid input:focus { outline: 2px solid var(--primary); outline-offset: -2px; }
			.add-items-dialog .ai-grid .ai-total { font-weight: 600; }
			.add-items-dialog .ai-grid .ai-left { text-align: left; }
			/* Two panes: the order's fields, sizes and quantities on the left; the style and its big photo
			   on the right. */
			.add-items-dialog .ai-split { display: flex; gap: 20px; align-items: flex-start; }
			.add-items-dialog .ai-left { flex: 1 1 auto; min-width: 0; }
			/* the Style and the photo's buttons on the left of the pane, the photo on its right: the pane is no
			   taller than the two lines of fields */
			.add-items-dialog .ai-right { flex: 0 0 380px; display: grid; grid-template-columns: minmax(0, 1fr) 130px;
				column-gap: 12px; align-items: start; padding: 0 0 10px 20px; border-left: 1px solid var(--border-color); }
			.add-items-dialog .ai-right .frappe-control { margin-bottom: 8px; }
			.add-items-dialog .ai-right [data-fieldname="style"] { grid-column: 1; grid-row: 1; }
			.add-items-dialog .ai-right [data-fieldname="style_description"] { grid-column: 1; grid-row: 2; }
			/* two lines, its name inside the box, so the pane stays as short as the fields beside it */
			.add-items-dialog .ai-right [data-fieldname="style_description"] .control-label { display: none; }
			.add-items-dialog .ai-right [data-fieldname="style_description"] textarea { height: 52px !important; min-height: 52px; resize: vertical; }
			/* no photo yet (no style chosen): the Style takes the whole pane */
			.add-items-dialog .ai-right:not(:has(.ai-photo)) [data-fieldname="style"] { grid-column: 1 / -1; }
			.add-items-dialog .ai-right [data-fieldname="style_preview"], .add-items-dialog .ai-right .ai-style-box { display: contents; }
			.add-items-dialog .ai-right .ai-style-box > a, .add-items-dialog .ai-right .ai-style-box > .ai-no-photo { grid-column: 2; grid-row: 1 / span 3; }
			.add-items-dialog .ai-right .ai-style-actions { grid-column: 1; grid-row: 3; flex-direction: row; flex-wrap: nowrap; }
			.add-items-dialog .ai-right .ai-style-actions .btn { flex: 1 1 0; white-space: nowrap; }
			/* the window stays inside the screen: its buttons always show, only its body scrolls when long */
			.add-items-dialog .modal-dialog { margin-top: 12px; margin-bottom: 12px; }
			.add-items-dialog .modal-content { max-height: calc(100vh - 24px); display: flex; flex-direction: column; }
			.add-items-dialog .modal-header, .add-items-dialog .modal-footer { flex: 0 0 auto; }
			/* a slim title bar and button bar, so the body gets the room */
			.add-items-dialog .modal-header { padding-top: 8px; padding-bottom: 8px; min-height: 0; }
			.add-items-dialog .modal-footer { padding-top: 8px; padding-bottom: 8px; }
			.add-items-dialog .modal-body { flex: 1 1 auto; min-height: 0; overflow-y: auto; }
			/* photo and its buttons side by side, so the pane is no taller than the fields beside it */
			.add-items-dialog .ai-style-box { display: flex; gap: 10px; align-items: flex-start; }
			.add-items-dialog .ai-style-box > a, .add-items-dialog .ai-style-box > .ai-no-photo { flex: 1 1 auto; min-width: 0; }
			.add-items-dialog .ai-photo { display: block; width: 100%; height: 150px; object-fit: contain; background: #fff;
				border: 1px solid var(--border-color); border-radius: var(--border-radius-md, 8px); }
			.add-items-dialog .ai-no-photo { display: flex; align-items: center; justify-content: center; color: var(--text-muted); background: var(--subtle-fg); }
			.add-items-dialog .ai-style-actions { display: flex; flex-direction: column; gap: 6px; flex: 0 0 auto; }
			/* left pane: Customer, PO, Category, Designer on the first line; Machine, Color, Team, Colorway
			   on the second; the picked colors and teams under their own fields */
			.ai-compact .section-body { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); column-gap: 14px; align-items: start; }
			.ai-compact .section-body > .form-column, .ai-compact .section-body > .form-column > form { display: contents; }
			.ai-compact .frappe-control { margin-bottom: 8px; }
			.ai-compact .help-box { display: none; }
			.ai-compact [data-fieldname="customer"] { grid-column: 1; grid-row: 1; }
			.ai-compact [data-fieldname="customer_po_number"] { grid-column: 2; grid-row: 1; }
			.ai-compact [data-fieldname="order_category"] { grid-column: 3; grid-row: 1; }
			.ai-compact [data-fieldname="designer"] { grid-column: 4; grid-row: 1; }
			.ai-compact [data-fieldname="machine"] { grid-column: 1; grid-row: 2; }
			.ai-compact [data-fieldname="color"] { grid-column: 2; grid-row: 2; }
			.ai-compact [data-fieldname="team"] { grid-column: 3; grid-row: 2; }
			.ai-compact [data-fieldname="colorway"] { grid-column: 4; grid-row: 2; }
			.ai-compact [data-fieldname="color_list"] { grid-column: 2; grid-row: 3; }
			.ai-compact [data-fieldname="team_list"] { grid-column: 3; grid-row: 3; }
			.ai-compact [data-fieldname="color_list"]:empty, .ai-compact [data-fieldname="team_list"]:empty { display: none; }
			@media (max-width: 767px) {
				.add-items-dialog .ai-split { flex-direction: column; }
				.add-items-dialog .ai-right { order: -1; flex-basis: auto; width: 100%; position: static; padding: 0; border-left: 0; }
				.ai-compact .section-body { grid-template-columns: 1fr; }
				.ai-compact .section-body > * { grid-column: 1 !important; grid-row: auto !important; }
			}
		</style>`).appendTo(this.dialog.$body);
		this.dialog.get_field("customer").$wrapper.closest(".form-section").addClass("ai-compact");
		this.split_layout();
		this.dialog.fields_dict.style_description.$input.attr("placeholder", __("Description"));
		this.bind();
		// a click outside doesn't close the window and lose the entry; the close button does
		this.dialog.get_close_btn().show();
		this.dialog.show();
		this.pick_one_after_another("color", "Color", (color) => this.add_color(color), (name) => this.new_color(name));
		this.pick_one_after_another("team", "Team", (team) => this.add_team(team), (name) => this.new_team(name));
		// Create a new Style in the list of styles opens the short window, not the full form
		this.dialog.get_field("style").new_doc = () => this.new_style(this.dialog.get_field("style").get_input_value());
		this.draw_style();
		if (this.start_style) this.dialog.set_value("style", this.start_style);
		if (edit) {
			this.last_style = edit;
			this.load_rows(edit);
			this.dialog.set_value("style", edit).then(() => {
				this.draw();
				this.draw_style();
			});
		}
		this.draw();
	}

	get style() {
		return this.dialog.get_value("style") || "";
	}

	wrapper(fieldname) {
		return this.dialog.get_field(fieldname).$wrapper;
	}

	style_rows(style) {
		return (this.frm.doc.items || []).filter((r) => style && r.style === style);
	}

	// The order's fields with the Style and its photo beside them; Size and Qty below, the full width,
	// so the quantities table has room for every size without scrolling sideways.
	split_layout() {
		const $first = this.wrapper("customer").closest(".form-section");
		if (!$first.length) return;
		const $split = $(`<div class="ai-split"><div class="ai-left"></div><div class="ai-right"></div></div>`);
		$split.insertBefore($first);
		$first.appendTo($split.find(".ai-left"));
		$split.find(".ai-right").append(this.wrapper("style"), this.wrapper("style_description"), this.wrapper("style_preview"));
	}

	// The Description typed here is only kept in the window until the style is added to the order.
	keep_description() {
		if (!this.style) return;
		this.typed_description = this.typed_description || {};
		this.typed_description[this.style] = this.dialog.get_value("style_description") || "";
	}

	// With Add to Order, Add and Next Style or Update: the Description goes on the Style, for every order of it.
	save_description() {
		const style = this.style;
		const info = (this.frm.style_info || {})[style];
		if (!style || !info || !info.name || !frappe.model.can_write("Style")) return;
		const text = (this.dialog.get_value("style_description") || "").trim();
		delete (this.typed_description || {})[style];
		if (text === plain_text(info.description)) return;
		info.description = text;
		frappe.db.set_value("Style", style, "description", text).then(() =>
			frappe.show_alert({ message: __("Description saved on Style {0}.", [frappe.utils.escape_html(style)]), indicator: "green" })
		);
	}

	// The style's photo, with what can be done about them without leaving the window.
	draw_style() {
		const style = this.style;
		const esc = frappe.utils.escape_html;
		const button = (action, label) => `<button type="button" class="btn btn-default btn-xs" data-style-action="${action}">${label}</button>`;
		const show = () => {
			if (style !== this.style) return;
			const d = (this.frm.style_info || {})[style] || {};
			const actions = [
				style && frappe.model.can_write("Style") ? button("photo", d.image ? __("Change Photo") : __("Add Photo")) : "",
				style ? `<a class="btn btn-default btn-xs" target="_blank" rel="noopener" href="/app/style/${encodeURIComponent(style)}">${__("Open Style")}</a>` : "",
				!style && !this.edit_style && this.frm.doc.customer && frappe.model.can_create("Style") ? button("new", __("New Style")) : "",
			].join(" ");
			// a big photo; a grey box saying so once the style is known to have none
			const url = d.image ? esc(d.image) : "";
			const photo = url
				? `<a href="${url}" target="_blank" rel="noopener" title="${__("Open photo")}"><img class="ai-photo" src="${url}" alt=""></a>`
				: style && d.name ? `<div class="ai-photo ai-no-photo">${__("No photo")}</div>` : "";
			this.wrapper("style_preview").html(
				photo || actions ? `<div class="ai-style-box">${photo}${actions ? `<div class="ai-style-actions">${actions}</div>` : ""}</div>` : ""
			);
			// the input only: setting the value would save it back to the Style
			// what was typed for this style and not added yet, else the Style's own
			const typed = (this.typed_description || {})[style];
			this.dialog.fields_dict.style_description.set_input(typed !== undefined ? typed : d.name ? plain_text(d.description) : "");
		};
		show();
		if (style) load_style_info(this.frm, [style]).then((fetched) => fetched && show());
	}

	add_photo() {
		const style = this.style;
		new frappe.ui.FileUploader({
			doctype: "Style",
			docname: style,
			fieldname: "image",
			allow_multiple: false,
			restrictions: { allowed_file_types: ["image/*"] },
			on_success: (file) => this.save_photo(style, file.file_url),
		});
	}

	save_photo(style, url) {
		return frappe.db.set_value("Style", style, "image", url).then(() => {
			delete this.frm.style_info[style];
			this.draw_style();
			load_style_info(this.frm, [style]).then(() => show_size_detail(this.frm));
		});
	}

	new_style(style_code) {
		const customer = this.frm.doc.customer;
		const dialog = new frappe.ui.Dialog({
			title: __("New Style"),
			static: true,
			no_submit_on_enter: true,
			fields: [
				{ fieldname: "style_code", fieldtype: "Data", label: __("Style Code"), reqd: 1, default: style_code || "" },
				{
					fieldname: "image", fieldtype: "Attach Image", label: __("Photo"),
					onchange: () => show_photo(),
				},
				{ fieldname: "photo_preview", fieldtype: "HTML" },
			],
			primary_action_label: __("Create"),
			primary_action: (values) =>
				frappe
					.call({
						method: "nexo_production.nexo_production.doctype.style.style.create_style",
						args: { ...values, customer },
						freeze: true,
					})
					.then((r) => {
						dialog.hide();
						this.dialog.get_field("style").$input.cache = {};
						this.dialog.set_value("style", r.message);
						frappe.show_alert({ message: __("Style {0} made.", [frappe.utils.escape_html(r.message)]), indicator: "green" });
					}),
		});
		// the attached photo is shown at once
		const show_photo = () => {
			const url = dialog.get_value("image");
			dialog.fields_dict.photo_preview.$wrapper.html(
				url ? `<img src="${encodeURI(url)}" style="max-width:100%;max-height:220px;border:1px solid var(--border-color);border-radius:var(--border-radius);margin-top:4px">` : ""
			);
		};
		dialog.get_close_btn().show();
		dialog.show();
	}

	// The customer goes into the order; the style and Size Type of another customer are cleared.
	customer_changed() {
		const customer = this.dialog.get_value("customer") || "";
		if (customer === (this.frm.doc.customer || "")) return;
		this.frm.set_value("customer", customer);
		this.draw_style();
		// the lists already fetched are of the other customer
		const fields = ["style", "size_type"].map((f) => this.dialog.get_field(f));
		fields.forEach((f) => f.$input && (f.$input.cache = {}));
		this.dialog.set_value("style", "").then(() => {
			const $style = fields[0].$input;
			if ($style && $style.is(":focus")) $style.trigger("input");
		});
		this.dialog.set_value("size_type", "");
	}

	// Designer and Machine belong to the whole order: what is chosen here goes into the order.
	set_header(fieldname) {
		const value = this.dialog.get_value(fieldname) || "";
		if (value !== (this.frm.doc[fieldname] || "")) this.frm.set_value(fieldname, value);
	}

	set_po_number() {
		const po = (this.dialog.get_value("customer_po_number") || "").trim();
		if (po && po !== (this.frm.doc.customer_po_number || "")) this.frm.set_value("customer_po_number", po);
	}

	// The Standard Colorway of the style: each team's colorway fills in by itself.
	load_team_colorways(style) {
		this.team_colorway = {};
		if (!style) return;
		frappe
			.call({
				method: "nexo_production.nexo_production.doctype.customer_order.customer_order.team_colorways",
				args: { style },
			})
			.then((r) => {
				if (style !== this.style) return;
				this.team_colorway = r.message || {};
				let changed = false;
				if ((this.dialog.get_value("colorway") || "").trim()) return;
				this.lines.forEach((l) => {
					if (l.team && !l.colorway && this.team_colorway[l.team]) {
						l.colorway = this.team_colorway[l.team];
						changed = true;
					}
				});
				if (changed) this.draw_grid();
			});
	}

	style_changed() {
		const style = this.style;
		this.draw_style();
		if (style !== this.colorways_of) {
			this.colorways_of = style;
			this.load_team_colorways(style);
		}
		if (style === this.last_style) return;
		if (this.edit_style) {
			// another style for the same lines
			if (style && style !== this.edit_style && this.style_rows(style).length) {
				frappe.msgprint(__("Style {0} is already in this order.", [frappe.utils.escape_html(style)]));
				this.last_style = this.edit_style;
				this.dialog.set_value("style", this.edit_style).then(() => this.draw());
			} else {
				this.last_style = style;
			}
		} else {
			this.last_style = style;
			if (this.style_rows(style).length) {
				this.load_rows(style);
			} else {
				// a new style keeps the selection; quantities that came from another style are left out
				this.lines.forEach((l) => {
					if (Object.keys(l.rows).length) Object.assign(l, { qty: {}, rows: {} });
				});
			}
		}
		this.draw();
	}

	// What the order already has of this style.
	load_rows(style) {
		this.lines = [];
		this.sizes = new Set();
		this.style_rows(style).forEach((r) => {
			const colorway = (r.colorway || "").trim();
			const team = r.team || "";
			const same = (l) => l.color === r.color && l.colorway === colorway && l.team === team && !l.rows[r.size];
			const line = this.lines.find(same) || this.add_line(r.color, team, colorway);
			line.rows[r.size] = r;
			line.qty[r.size] = cint(r.qty);
			if (r.size) this.sizes.add(r.size);
		});
		this.teams = [...new Set(this.lines.map((l) => l.team).filter(Boolean))];
		const colorways = [...new Set(this.lines.map((l) => l.colorway))];
		this.dialog.fields_dict.colorway.set_input(colorways.length === 1 ? colorways[0] : "");
	}

	// Only the sizes of the type are shown. A ticked size of another type stays while it has a quantity.
	size_type_changed() {
		const type = this.dialog.get_value("size_type") || "";
		if (type === this.last_type) return;
		this.last_type = type;
		const show = (sizes) => {
			if (type !== this.last_type) return;
			this.show_all = false;
			this.type_sizes = sizes.filter((s) => this.all_sizes.includes(s));
			this.sizes = new Set([...this.sizes].filter((s) => this.type_sizes.includes(s) || this.lines.some((l) => cint(l.qty[s]))));
			this.draw();
		};
		if (!type) show([]);
		else frappe.db.get_doc("Size Type", type).then((doc) => show(doc.sizes.map((r) => r.size)));
	}

	// Sizes of the Size Type and the ticked ones; all of them only when asked for.
	shown_sizes() {
		if (this.show_all) return this.all_sizes;
		// the common sizes and every ticked one (a style being edited brings its own), smallest first
		const keep = new Set([...this.type_sizes, ...this.sizes]);
		return this.all_sizes.filter((s) => keep.has(s));
	}

	// One size after another: the window stays open until it is closed with ×.
	add_size() {
		const type = this.last_type;
		const added = [];
		const dialog = new frappe.ui.Dialog({
			title: __("Add Size"),
			fields: [
				{
					fieldname: "size", fieldtype: "Data", label: __("Size"), reqd: 1,
					description: type ? __("Added to Size Type {0} too", [frappe.utils.escape_html(type)]) : "",
				},
				{ fieldname: "added", fieldtype: "HTML" },
			],
			primary_action_label: __("Add"),
			primary_action: ({ size }) =>
				frappe
					.call({
						method: "nexo_production.nexo_production.doctype.size_type.size_type.add_size",
						args: { size: size.trim(), size_type: type },
						freeze: true,
					})
					.then((r) => {
						const name = r.message;
						if (!this.all_sizes.includes(name)) this.all_sizes.push(name);
						if (type && type === this.last_type && !this.type_sizes.includes(name)) this.type_sizes.push(name);
						this.sizes.add(name);
						this.draw();
						if (!added.includes(name)) added.push(name);
						ready_for_next(dialog, "size", added);
					}),
		});
		dialog.show();
		dialog.get_field("size").$input.focus();
	}

	// the picked color moves from the field into the lines
	// A color picked from the list is added at once and the list opens again for the next one.
	// The field itself stays empty: the chosen colors are the chips under it.
	// A color or team picked from the list is added at once and the list opens again for the next one.
	// The field itself stays empty: the chosen ones are the chips under it.
	pick_one_after_another(fieldname, doctype, add, new_doc) {
		const field = this.dialog.get_field(fieldname);
		field.parse_validate_and_set_in_model = (value) => {
			const text = cstr(value).trim();
			field.$input.val("");
			if (!text) return Promise.resolve();
			// a name typed and left without picking it from the list counts only if it exists
			return frappe.db.get_value(doctype, text, "name").then((r) => {
				const name = (r.message || {}).name;
				if (!name) {
					// no warning when the name was typed to make it with "Create a new ..."
					setTimeout(() => {
						if (!this.making[fieldname]) {
							frappe.show_alert({ message: __("{0} {1} not found", [__(doctype), frappe.utils.escape_html(text)]), indicator: "orange" });
						}
					}, 400);
					return;
				}
				add(name);
				this.draw();
			});
		};
		// "Create a new ..." in the list opens a short window with the typed name in it
		field.new_doc = () => new_doc(field.get_input_value());
		// one taken out again is offered again
		field.$input.on("focus", () => (field.$input.cache = {}));
		// the list puts the picked name in the box after it is picked: empty it and show the list again
		field.$input.on("awesomplete-selectcomplete", () => {
			field.$input.val("");
			field.$input.cache = {};
			setTimeout(() => field.$input.is(":focus") && field.$input.trigger("input"), 300);
		});
	}

	// A team brings its own colorway; without teams, a color already in the order keeps its colorway.
	colorway_for(color, team) {
		const typed = (this.dialog.get_value("colorway") || "").trim();
		if (typed) return typed;
		if (team) return this.team_colorway[team] || "";
		return (this.lines.find((l) => l.color === color && !l.team) || {}).colorway || "";
	}

	add_color(color) {
		(this.teams.length ? this.teams : [""]).forEach((team) => {
			if (!this.lines.some((l) => l.color === color && l.team === team)) this.add_line(color, team, this.colorway_for(color, team));
		});
	}

	add_team(team) {
		if (this.teams.includes(team)) return;
		if (!this.teams.length) {
			// the colors entered so far become the colors of this team, with their quantities
			this.lines.forEach((l) => {
				if (l.team) return;
				l.team = team;
				l.colorway = l.colorway || this.colorway_for(l.color, team);
			});
		} else {
			const colors = [];
			this.lines.forEach((l) => !colors.some((c) => c.color === l.color) && colors.push(l));
			colors.forEach((c) => {
				if (!this.lines.some((l) => l.color === c.color && l.team === team)) this.add_line(c.color, team, this.colorway_for(c.color, team));
			});
		}
		this.teams.push(team);
	}

	remove_team(team) {
		this.teams = this.teams.filter((t) => t !== team);
		if (this.teams.length) {
			this.lines = this.lines.filter((l) => l.team !== team);
		} else {
			// the last team out: the colors stay, without a team
			this.lines.forEach((l) => l.team === team && (l.team = ""));
		}
	}

	// One team after another: the window stays open until it is closed with ×.
	new_team(name) {
		name = cstr(name).trim();
		const added = [];
		this.making.team = true;
		const dialog = new frappe.ui.Dialog({
			title: __("New Team"),
			on_hide: () => (this.making.team = false),
			fields: [
				{ fieldname: "team_name", fieldtype: "Data", label: __("Team Name"), reqd: 1, default: name },
				{ fieldname: "added", fieldtype: "HTML" },
			],
			primary_action_label: __("Save"),
			primary_action: (values) =>
				frappe
					.call({ method: "frappe.client.insert", args: { doc: { doctype: "Team", team_name: values.team_name.trim() } }, freeze: true })
					.then((r) => {
						this.add_team(r.message.name);
						this.draw();
						const field = this.dialog.get_field("team");
						field.$input.val("");
						field.$input.cache = {};
						added.push(r.message.name);
						ready_for_next(dialog, "team_name", added);
					}),
		});
		dialog.show();
		dialog.get_field("team_name").$input.focus();
	}

	// One color after another: the window stays open until it is closed with ×.
	new_color(name) {
		name = cstr(name).trim();
		const added = [];
		this.making.color = true;
		const dialog = new frappe.ui.Dialog({
			title: __("New Color"),
			on_hide: () => (this.making.color = false),
			fields: [
				{ fieldname: "color_name", fieldtype: "Data", label: __("Color Name"), reqd: 1, default: name },
				{ fieldname: "added", fieldtype: "HTML" },
			],
			primary_action_label: __("Save"),
			primary_action: (values) =>
				frappe
					.call({
						method: "frappe.client.insert",
						args: { doc: { doctype: "Color", __newname: values.color_name.trim(), color: color_hex(values.color_name) || "#9e9e9e" } },
						freeze: true,
					})
					.then((r) => {
						const color = r.message.name;
						this.add_color(color);
						this.draw();
						const field = this.dialog.get_field("color");
						field.$input.val("");
						field.$input.cache = {};
						added.push(color);
						ready_for_next(dialog, "color_name", added);
					}),
		});
		dialog.show();
		dialog.get_field("color_name").$input.focus();
	}

	// The Colorway box: what is typed there is the colorway of every line.
	colorway_changed() {
		const typed = (this.dialog.get_value("colorway") || "").trim();
		if (typed) this.lines.forEach((l) => (l.colorway = typed));
		else this.lines.forEach((l) => (l.colorway = l.team ? this.team_colorway[l.team] || "" : ""));
		this.draw_grid();
	}

	add_line(color, team, colorway) {
		const line = { color, team: team || "", colorway: colorway || this.team_colorway[team] || "", qty: {}, rows: {} };
		this.lines.push(line);
		return line;
	}

	draw() {
		const esc = frappe.utils.escape_html;
		// the picked colors and teams show as rows of the Qty table, not as chips up here
		this.wrapper("color_list").html("");
		this.wrapper("team_list").html("");
		const shown = this.shown_sizes();
		const link = (action, label) => `<button type="button" class="btn btn-default btn-xs" data-sizes="${action}">${label}</button>`;
		this.wrapper("size_list").html(
			`<div class="ai-links">${shown.length ? link("all", __("Select All")) + link("none", __("Clear")) : ""}${this.show_all ? link("few", __("Show Fewer Sizes")) : link("show", __("Show All Sizes"))}</div>
			<div class="ai-sizes">${shown
				.map((s) => `<label><input type="checkbox" data-size="${encodeURIComponent(s)}" ${this.sizes.has(s) ? "checked" : ""}>${esc(s)}</label>`)
				.join("")}${frappe.model.can_create("Size") ? `<button type="button" class="ai-add-size">+ ${__("Add Size")}</button>` : ""}</div>`
		);
		this.draw_grid();
	}

	draw_grid() {
		const esc = frappe.utils.escape_html;
		const $grid = this.wrapper("qty_grid");
		const lines = this.lines;
		this.grid_sizes = this.shown_sizes().filter((s) => this.sizes.has(s));
		if (!lines.length) {
			const teams = this.teams.length ? __("Team: {0}.", [this.teams.map(esc).join(", ")]) + " " : "";
			$grid.html(`<div class="text-muted">${teams}${__("Select a Color: it comes here as a row to enter its quantities.")}</div>`);
			return;
		}
		const sized = this.grid_sizes.length > 0;
		const label = (l, s) => esc([l.color, l.colorway, l.team, s].filter(Boolean).join(" "));
		const teams = lines.some((l) => l.team);
		const colorways = lines.some((l) => l.colorway);
		$grid.html(`
			<div class="ai-scroll"><table class="ai-grid">
				<thead><tr><th class="ai-name">${__("Color")}</th>${colorways ? `<th class="ai-left">${__("Colorway")}</th>` : ""}
					${teams ? `<th class="ai-left">${__("Team")}</th>` : ""}
					${sized ? this.grid_sizes.map((s) => `<th>${esc(s)}</th>`).join("") + `<th>${__("Total")}</th>` : `<th class="ai-left text-muted">${__("Select the sizes above")}</th>`}<th></th></tr></thead>
				<tbody>${lines
					.map((l, y) => `<tr><td class="ai-name">${esc(l.color)}</td>
						${colorways ? `<td class="ai-left">${esc(l.colorway || "")}</td>` : ""}
						${teams ? `<td class="ai-left">${esc(l.team || "")}</td>` : ""}
						${sized ? this.grid_sizes
							.map((s, x) => `<td class="ai-cell"><input class="ai-qty" type="text" inputmode="numeric" autocomplete="off" data-y="${y}" data-x="${x}" value="${this.qty(y, x) || ""}" aria-label="${label(l, s)}"></td>`)
							.join("") + `<td class="ai-total" data-row-total="${y}"></td>` : "<td></td>"}
						<td class="ai-act"><button type="button" class="ai-remove-line" data-y="${y}" title="${__("Remove")}">&times;</button></td></tr>`)
					.join("")}</tbody>
				${sized ? `<tfoot><tr><td class="ai-name ai-total">${__("Total")}</td>${colorways ? "<td></td>" : ""}${teams ? "<td></td>" : ""}
					${this.grid_sizes.map((s, x) => `<td class="ai-total" data-col-total="${x}"></td>`).join("")}<td class="ai-total" data-grand-total></td><td></td></tr></tfoot>` : ""}
			</table></div>`);
		if (sized) this.show_totals();
	}

	qty(y, x) {
		return cint(this.lines[y].qty[this.grid_sizes[x]]);
	}

	input(y, x) {
		return this.wrapper("qty_grid").find(`.ai-qty[data-y="${y}"][data-x="${x}"]`);
	}

	set_qty(y, x, value) {
		if (!this.lines[y] || x >= this.grid_sizes.length) return;
		const qty = this.clean(value);
		this.lines[y].qty[this.grid_sizes[x]] = qty;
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
		this.lines.forEach((l, y) => {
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
			const value = decodeURIComponent($(e.currentTarget).attr("data-value"));
			if ($(e.currentTarget).attr("data-kind") === "team") this.remove_team(value);
			else this.lines = this.lines.filter((l) => l.color !== value);
			this.draw();
		});
		$body.on("click", ".ai-remove-line", (e) => {
			const [line] = this.lines.splice(cell(e.currentTarget)[0], 1);
			if (line && line.team && !this.lines.some((l) => l.team === line.team)) this.teams = this.teams.filter((t) => t !== line.team);
			this.draw();
		});
		$body.on("change", ".ai-sizes input", (e) => {
			const size = decodeURIComponent($(e.currentTarget).attr("data-size"));
			e.currentTarget.checked ? this.sizes.add(size) : this.sizes.delete(size);
			this.draw_grid();
		});
		$body.on("click", "[data-sizes]", (e) => {
			const action = $(e.currentTarget).attr("data-sizes");
			if (action === "show") this.show_all = true;
			else if (action === "few") this.show_all = false;
			else this.sizes = new Set(action === "all" ? this.shown_sizes() : []);
			this.draw();
		});
		$body.on("click", "[data-style-action]", (e) =>
			$(e.currentTarget).attr("data-style-action") === "new" ? this.new_style() : this.add_photo()
		);
		$body.on("click", ".ai-add-size", () => this.add_size());
		$body.on("input", ".ai-qty", (e) => {
			const [y, x] = cell(e.currentTarget);
			const digits = e.currentTarget.value.replace(/\D/g, "");
			if (digits !== e.currentTarget.value) e.currentTarget.value = digits;
			this.lines[y].qty[this.grid_sizes[x]] = digits;
			this.show_totals();
		});
		$body.on("focus", ".ai-qty", (e) => e.currentTarget.select());
		$body.on("keydown", ".ai-qty", (e) => {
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
			const last = e.key === "Enter" && y === this.lines.length - 1;
			(last ? this.input(0, x + 1) : this.input(y + step, x)).trigger("focus");
		});
		$body.on("paste", ".ai-qty", (e) => {
			const text = e.originalEvent.clipboardData.getData("text").replace(/\r/g, "").replace(/\n+$/, "");
			// a picture is for the photo of the style
			if (!text) return;
			e.preventDefault();
			const [y, x] = cell(e.currentTarget);
			text.split("\n").forEach((line, dy) =>
				line.split("\t").forEach((value, dx) => this.set_qty(y + dy, x + dx, value))
			);
			this.show_totals();
		});
	}

	// Bring the style's rows in Style Detail in line with the grid.
	apply(done) {
		const frm = this.frm;
		const style = this.style;
		if (frm.doc.name !== this.docname) {
			frappe.msgprint(__("Another Customer Order is open now. Close this window and click Add Style again."));
			return;
		}
		if (!style) {
			frappe.msgprint(__("Select the Style."));
			return;
		}
		if (!(this.dialog.get_value("customer_po_number") || "").trim()) {
			frappe.msgprint(__("Enter the Customer PO Number."));
			return;
		}
		if (!this.dialog.get_value("order_category")) {
			frappe.msgprint(__("Select the Order Category: Club or Bulk."));
			return;
		}
		this.set_po_number();
		const old_rows = this.style_rows(this.edit_style || style);
		const add = [], update = [], keep = new Set();
		for (const l of this.lines) {
			const sizes = (this.grid_sizes || []).filter((s) => cint(l.qty[s]));
			sizes.forEach((size) => {
				const values = { style, colorway: l.colorway, team: l.team, color: l.color, size, qty: cint(l.qty[size]) };
				const row = l.rows[size];
				if (!row || !old_rows.includes(row)) return add.push(values);
				keep.add(row);
				if (Object.keys(values).some((f) => (row[f] || "") !== (values[f] || ""))) update.push([row, values]);
			});
		}
		if (!add.length && !keep.size) {
			if (old_rows.length) remove_style(frm, this.edit_style || style, done);
			else frappe.msgprint(__("Select Color and Size, and enter at least one quantity."));
			return;
		}
		const remove = old_rows.filter((r) => !keep.has(r));
		if (add.length || update.length || remove.length) {
			// the empty first row of a new order
			const blank = (frm.doc.items || []).filter((r) => !r.style && !r.color && !r.size && !r.qty);
			[...blank, ...remove].forEach((r) => frappe.model.clear_doc(r.doctype, r.name));
			update.forEach(([row, values]) => Object.assign(row, values));
			add.forEach((values) => frm.add_child("items", values));
			items_changed(frm, add.length, update.length, remove.length);
		}
		this.save_description();
		done();
	}

	// Size Type, sizes, colors and teams stay selected for the next style.
	next_style() {
		// colors with their colorways, and teams, stay for the next style; quantities start empty
		const colors = [];
		this.lines.forEach((l) => !colors.some((c) => c.color === l.color) && colors.push({ color: l.color, colorway: l.colorway }));
		this.lines = [];
		colors.forEach((c) =>
			(this.teams.length ? this.teams : [""]).forEach((team) => this.add_line(c.color, team, team ? this.colorway_for(c.color, team) : c.colorway))
		);
		this.last_style = "";
		this.dialog.set_value("style", "").then(() => this.draw());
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
		$detail.on("click", "button[data-style]", (e) => {
			const style = decodeURIComponent($(e.currentTarget).attr("data-style"));
			$(e.currentTarget).attr("data-action") === "edit" ? open_add_items(frm, style) : remove_style(frm, style);
		});
	}
	const rows = (frm.doc.items || []).filter((r) => r.style && r.color && r.size && r.qty > 0);
	$detail.toggle(rows.length > 0);
	$detail.find(".co-matrix").html(rows.length ? size_detail_html(frm, rows, frm.size_order || {}, can_edit_items(frm)) : "");
	if (set_rows || !rows.length) open_rows(frm);
	load_style_info(frm, [...new Set(rows.map((r) => r.style))]).then((fetched) => fetched && show_size_detail(frm));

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

function size_detail_html(frm, rows, size_order, can_edit) {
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

	const buttons = (style) =>
		can_edit
			? `<div style="margin-top:6px;white-space:nowrap">
				<button type="button" class="btn btn-default btn-xs" data-action="edit" data-style="${encodeURIComponent(style)}">${frappe.utils.icon("edit", "xs")} ${__("Edit")}</button>
				<button type="button" class="btn btn-default btn-xs" data-action="remove" data-style="${encodeURIComponent(style)}" title="${__("Remove")}">${frappe.utils.icon("delete", "xs")}</button>
			</div>`
			: "";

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
					return `<tr>${i ? "" : `<td rowspan="${keys.length}"><div style="display:flex;gap:12px;align-items:flex-start">${style_photo(frm, style, 96)}<div><b>${esc(style)}</b>${buttons(style)}</div></div></td>`}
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

// After one is added: the box empties for the next one, and what was added so far is listed under it.
function ready_for_next(dialog, fieldname, added) {
	const field = dialog.get_field(fieldname);
	field.set_value("");
	dialog.fields_dict.added.html(
		`<div class="text-muted small" style="margin-top:-4px">${__("Added")}: ${added
			.map((v) => `<span class="indicator-pill green" style="margin:2px 4px 2px 0">${frappe.utils.escape_html(v)}</span>`)
			.join("")}</div>`
	);
	setTimeout(() => field.$input.focus(), 100);
}

// After the Sales Order is submitted, its Production Plan and Work Orders are made in the background.
// The form says where that stands, and lets a manager run it again if a step stopped.
function show_production_setup(frm) {
	frappe.call({
		method: "nexo_production.production.production_setup_state",
		args: { customer_order: frm.doc.name },
	}).then(({ message: m }) => {
		if (!m || frm.doc.name !== frm.docname) return;
		if (m.reload) return frm.reload_doc();
		clearTimeout(frm.setup_timer);
		const so = frm.doc.sales_order;
		const open_so = () => frappe.set_route("Form", "Sales Order", so);
		frm.add_custom_button(__("Sales Order"), open_so, __("View"));
		if (m.state === "waiting") {
			frm.dashboard.set_headline(
				__("Sales Order {0} is a draft. Open it, check the rates and submit it: the Production Plan and Work Orders are then made by themselves.", [
					`<a href="/app/sales-order/${encodeURIComponent(so)}" style="text-decoration: underline; font-weight: 600;">${frappe.utils.escape_html(so)}</a>`,
				]),
				"blue"
			);
			frm.add_custom_button(__("Open Sales Order"), open_so).addClass("btn-primary");
		} else if (m.state === "running") {
			frm.dashboard.set_headline(__("Making the Production Plan and Work Orders. This takes a minute."), "orange");
			// look again until it is done
			frm.setup_timer = setTimeout(() => frm.reload_doc(), 8000);
		} else if (m.state === "failed") {
			// no reason: the Sales Order was submitted before production setup ran by itself
			frm.dashboard.set_headline(
				m.reason
					? __("Production setup stopped: {0}", [frappe.utils.escape_html(m.reason)])
					: __("The Production Plan and Work Orders are not made yet."),
				m.reason ? "red" : "blue"
			);
			frm.add_custom_button(m.reason ? __("Retry Production Setup") : __("Set Up Production"), () => {
				frappe.call({
					method: "nexo_production.production.retry_production_setup",
					args: { customer_order: frm.doc.name },
					freeze: true,
				}).then(() => frm.reload_doc());
			});
		}
	});
}
