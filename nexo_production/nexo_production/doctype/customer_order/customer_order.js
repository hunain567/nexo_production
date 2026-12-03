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
});

function update_total(frm) {
	frm.set_value("order_qty", (frm.doc.items || []).reduce((s, r) => s + (r.qty || 0), 0));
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
