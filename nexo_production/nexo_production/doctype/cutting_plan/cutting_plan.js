frappe.ui.form.on("Cutting Plan", {
	onload(frm) {
		// a new plan is made in the window
		if (frm.is_new()) new nexo_production.CuttingPlanDialog({ customer_order: frm.doc.customer_order, plm: frm.doc.plm });
	},
	refresh(frm) {
		if (frm.is_new()) {
			frm.disable_save();
			frm.add_custom_button(__("Cutting Plan"), () => new nexo_production.CuttingPlanDialog({}));
			return;
		}
		frm.enable_save();
		frm.page.set_indicator(__(frm.doc.status), { Planned: "blue", "In Cutting": "orange", Completed: "green" }[frm.doc.status]);
		show_plan(frm);
		if (frm.perm[0] && frm.perm[0].write) {
			if (!frm.doc.cutting_entry) {
				frm.add_custom_button(__("Edit Sizes"), () =>
					void new nexo_production.CuttingPlanDialog({ customer_order: frm.doc.customer_order, plm: frm.doc.plm, plan: frm })
				);
				if (!frm.doc.material_request) {
					frm.add_custom_button(__("Request Material"), () => {
						frm.call({ method: "request_material", doc: frm.doc, freeze: true }).then(() => frm.reload_doc());
					});
				}
				frm.add_custom_button(__("Create Cutting Entry"), () => {
					frm.call({ method: "create_cutting_entry", doc: frm.doc, freeze: true }).then((r) => frappe.set_route("Form", "Cutting Entry", r.message));
				}).addClass("btn-primary");
			}
		}
		frappe
			.call({ method: "nexo_production.nexo_production.doctype.cutting_plan.cutting_plan.get_stock", args: { cutting_plan: frm.doc.name } })
			.then((r) => {
				frm.plan_info = { ...r.message, name: frm.doc.name };
				show_plan(frm);
			});
	},
});

function show_plan(frm) {
	const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
	const info = frm.plan_info && frm.plan_info.name === frm.doc.name ? frm.plan_info : {};
	const items = frm.doc.items || [];
	const sizes = [...new Set(items.map((r) => r.size))];
	const lines = [...new Set(items.map((r) => JSON.stringify([r.color, r.team || ""])))];
	const qty = (line, size) =>
		items.filter((r) => (!line || JSON.stringify([r.color, r.team || ""]) === line) && (!size || r.size === size)).reduce((t, r) => t + cint(r.qty), 0);
	const cells = (line) => [...sizes, null].map((s) => `<td class="text-right" style="${!line || !s ? "font-weight:600" : ""}">${qty(line, s) || "-"}</td>`).join("");
	frm.get_field("size_plan").$wrapper.html(
		items.length
			? `<div style="display:flex;gap:18px;align-items:flex-start;flex-wrap:wrap">
				${info.image ? `<a href="${esc(info.image)}" target="_blank" rel="noopener"><img src="${esc(info.image)}" alt="" style="width:110px;height:110px;object-fit:contain;background:#fff;border:1px solid var(--border-color);border-radius:8px"></a>` : ""}
				<div style="overflow-x:auto"><div style="margin-bottom:8px;font-size:15px"><b>${esc(frm.doc.style)}</b> <span class="text-muted">${esc(info.style_name)}</span></div>
				<table class="table table-bordered table-sm" style="width:auto;margin:0"><thead><tr><th style="min-width:130px">${__("Color")}</th>${sizes.map((s) => `<th class="text-right" style="min-width:64px">${esc(s)}</th>`).join("")}<th class="text-right" style="min-width:80px">${__("Total")}</th></tr></thead><tbody>
				${lines.map((l) => `<tr><td><b>${JSON.parse(l).filter(Boolean).map(esc).join(" · ")}</b></td>${cells(l)}</tr>`).join("")}
				${lines.length > 1 ? `<tr style="background:var(--subtle-fg)"><td><b>${__("Total")}</b></td>${cells(null)}</tr>` : ""}</tbody></table></div></div>`
			: `<div class="text-muted">${__("Click Edit Sizes to enter the pieces.")}</div>`
	);
	const fabrics = frm.doc.fabrics || [];
	const demand = frm.doc.material_request
		? `<div style="margin-bottom:10px">${__("Sent to the store")}: <a href="/app/material-request/${encodeURIComponent(frm.doc.material_request)}"><b>${esc(frm.doc.material_request)}</b></a> ${info.demand_status ? `<span class="indicator-pill blue">${esc(__(info.demand_status))}</span>` : ""}</div>`
		: items.length ? `<div style="margin-bottom:10px"><span class="indicator-pill orange">${__("Not sent to the store yet")}</span></div>` : "";
	frm.get_field("fabric_plan").$wrapper.html(demand + nexo_production.fabric_table(fabrics, info.stock));
}
