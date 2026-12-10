frappe.ui.form.on("Cutting Plan", {
	setup(frm) {
		frm.set_query("plm", () => ({ filters: frm.doc.customer_order ? { customer_order: frm.doc.customer_order } : {} }));
	},
	refresh(frm) {
		const color = { Draft: "gray", Planned: "blue", "In Cutting": "orange", Completed: "green" }[frm.doc.status];
		frm.page.set_indicator(__(frm.doc.status), color);
		load_plan(frm);
		if (frm.perm[0] && !frm.perm[0].write) return;
		frm.add_custom_button(__("Suggest Lays"), () => void suggest(frm));
		if (!frm.is_new() && waiting(frm).length) {
			frm.add_custom_button(__("Create Cutting Entry"), () => create_entry(frm, waiting(frm).map((l) => l.name))).addClass("btn-primary");
		}
	},
	customer_order(frm) {
		if (frm.is_new()) frm.set_value("plm", null);
	},
	plm: (frm) => load_plan(frm).then(() => frm.doc.plm && !(frm.doc.lays || []).length && suggest(frm)),
	cutting_type(frm) {
		draw(frm);
		if ((frm.doc.lays || []).length) frappe.show_alert(__("Click Suggest Lays to plan again for this Cutting Type."));
	},
});

const cp_esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
const group_key = (r) => JSON.stringify([r.color, r.team || ""]);
const size_key = (r) => JSON.stringify([r.color, r.team || "", r.size]);
const ratio_of = (lay) => {
	try {
		return JSON.parse(lay.ratio || "{}") || {};
	} catch (e) {
		return {};
	}
};
const waiting = (frm) => (frm.doc.lays || []).filter((l) => !l.cutting_entry);
const is_panel = (frm) => frm.doc.cutting_type === "Panel";
const lay_pieces = (frm, lay, size) => cint(ratio_of(lay)[size]) * (is_panel(frm) ? 1 : cint(lay.plies));

function load_plan(frm) {
	if (!frm.doc.plm) {
		frm.plan = null;
		draw(frm);
		return Promise.resolve();
	}
	const plm = frm.doc.plm;
	return frappe
		.call({
			method: "nexo_production.nexo_production.doctype.cutting_plan.cutting_plan.get_data",
			args: { plm, cutting_plan: frm.is_new() ? null : frm.doc.name },
		})
		.then((r) => {
			if (plm !== frm.doc.plm) return;
			frm.plan = r.message;
			draw(frm);
		});
}

// Pieces of the lays by size: those still to be cut, and of them the ones in a draft Cutting Entry.
function in_lays(frm) {
	const all = {}, drafts = {};
	(frm.doc.lays || []).forEach((l) => {
		if (l.cutting_entry && frm.plan.entries[l.cutting_entry] === 1) return; // counted as cut
		Object.keys(ratio_of(l)).forEach((size) => {
			const key = size_key({ ...l, size });
			const n = lay_pieces(frm, l, size);
			all[key] = (all[key] || 0) + n;
			if (l.cutting_entry) drafts[key] = (drafts[key] || 0) + n;
		});
	});
	return { all, drafts };
}

function suggest(frm) {
	if (!frm.plan) return frappe.msgprint(__("Select the PLM first."));
	const run = () =>
		frappe
			.call({
				method: "nexo_production.nexo_production.doctype.cutting_plan.cutting_plan.suggest_lays",
				args: {
					plm: frm.doc.plm,
					cutting_type: frm.doc.cutting_type,
					max_plies: frm.doc.max_plies,
					max_pieces: frm.doc.max_pieces,
					drafts: in_lays(frm).drafts,
				},
				freeze: true,
			})
			.then((r) => {
				waiting(frm).forEach((l) => frappe.model.clear_doc(l.doctype, l.name));
				r.message.forEach((l) => frm.add_child("lays", l));
				frm.dirty();
				draw(frm);
				frappe.show_alert({
					message: r.message.length ? __("{0} lays suggested. Check and save.", [r.message.length]) : __("Nothing is left to plan."),
					indicator: "green",
				});
			});
	waiting(frm).length ? frappe.confirm(__("Replace the lays that are not in a Cutting Entry yet?"), run) : run();
}

function create_entry(frm, lays) {
	if (frm.is_dirty()) return frappe.msgprint(__("Save the plan first."));
	frm.call({ method: "create_cutting_entry", doc: frm.doc, args: { lays }, freeze: true }).then((r) => {
		if (r.message) frappe.set_route("Form", "Cutting Entry", r.message);
	});
}

function draw(frm) {
	const $plan = frm.get_field("lay_plan").$wrapper;
	const $fabric = frm.get_field("fabric_plan").$wrapper;
	if (!frm.plan) {
		$plan.html(`<div class="text-muted">${__("Select Customer Order and PLM.")}</div>`);
		$fabric.html("");
		return;
	}
	const sizes = frm.plan.sizes;
	const groups = [...new Set([...sizes, ...(frm.doc.lays || [])].map(group_key))];
	$plan.html(CP_STYLE + (groups.map((g) => group_html(frm, g)).join("") || `<div class="text-muted">${__("The PLM has no quantities.")}</div>`));
	if (!$plan.data("bound")) bind($plan.data("bound", 1), frm);
	totals(frm);
}

function group_sizes(frm, group) {
	const planned = frm.plan.sizes.filter((r) => group_key(r) === group).map((r) => r.size);
	const laid = (frm.doc.lays || []).filter((l) => group_key(l) === group).flatMap((l) => Object.keys(ratio_of(l)));
	return [...new Set([...planned, ...laid])];
}

function group_html(frm, group) {
	const [color, team] = JSON.parse(group);
	const sizes = group_sizes(frm, group);
	const panel = is_panel(frm);
	const can_write = !frm.perm[0] || frm.perm[0].write;
	const lays = (frm.doc.lays || []).filter((l) => group_key(l) === group);
	const rows = lays
		.map((l, i) => {
			const ratio = ratio_of(l);
			const fixed = l.cutting_entry || !can_write;
			const box = (field, value, label) =>
				fixed
					? `<td>${value || ""}</td>`
					: `<td class="cp-in"><input type="text" inputmode="numeric" autocomplete="off" data-lay="${cp_esc(l.name)}" data-field="${field}" value="${value || ""}" aria-label="${cp_esc(label)}"></td>`;
			const entry = l.cutting_entry
				? `<a href="/app/cutting-entry/${encodeURIComponent(l.cutting_entry)}">${cp_esc(l.cutting_entry)}</a>
					<span class="cp-tag ${frm.plan.entries[l.cutting_entry] === 1 ? "cut" : ""}">${frm.plan.entries[l.cutting_entry] === 1 ? __("Cut") : __("Draft")}</span>`
				: can_write
					? `${frm.is_new() ? "" : `<button type="button" class="btn btn-default btn-xs" data-entry="${cp_esc(l.name)}">${__("Create Cutting Entry")}</button>`}
						<button type="button" class="btn btn-default btn-xs" data-remove="${cp_esc(l.name)}" title="${__("Remove")}">&times;</button>`
					: "";
			return `<tr><td class="cp-name">${panel ? __("Pieces") : __("Lay {0}", [i + 1])}</td>
				${sizes.map((s) => box(`size:${encodeURIComponent(s)}`, cint(ratio[s]), `${color} ${s}`)).join("")}
				${panel ? "" : box("plies", cint(l.plies), __("Plies"))}
				<td class="cp-sum" data-pieces="${cp_esc(l.name)}"></td><td class="cp-left">${entry}</td></tr>`;
		})
		.join("");
	const line = (kind, label) =>
		`<tr class="cp-${kind}"><td class="cp-name">${label}</td>${sizes.map((s) => `<td data-${kind}="${encodeURIComponent(s)}"></td>`).join("")}${panel ? "" : "<td></td>"}<td class="cp-sum" data-${kind}-total></td><td></td></tr>`;
	return `<div class="cp-group" data-group="${encodeURIComponent(group)}">
		<div class="cp-head"><b>${cp_esc([color, team].filter(Boolean).join(" · "))}</b></div>
		<div style="overflow-x:auto"><table class="cp-table">
			<thead><tr><th class="cp-name">${panel ? "" : __("Pcs in one ply")}</th>${sizes.map((s) => `<th>${cp_esc(s)}</th>`).join("")}${panel ? "" : `<th>${__("Plies")}</th>`}<th>${__("Total Pcs")}</th><th></th></tr></thead>
			<tbody>${rows}</tbody>
			<tfoot>${line("planned", __("Planned"))}${line("cut", __("Already Cut"))}${line("laid", __("In Lays"))}${line("diff", __("Difference"))}</tfoot>
		</table></div>
		${can_write ? `<button type="button" class="btn btn-default btn-xs" style="margin-top:8px" data-add="${encodeURIComponent(group)}">${panel ? __("Add Pieces") : __("Add Lay")}</button>` : ""}
	</div>`;
}

// Pieces, differences and fabric, as the numbers are typed.
function totals(frm) {
	const $plan = frm.get_field("lay_plan").$wrapper;
	const laid = in_lays(frm).all;
	const plan = {};
	frm.plan.sizes.forEach((r) => (plan[size_key(r)] = r));
	const by_group = {};
	(frm.doc.lays || []).forEach((l) => {
		const pieces = Object.keys(ratio_of(l)).reduce((t, s) => t + lay_pieces(frm, l, s), 0);
		$plan.find("[data-pieces]").filter((_i, el) => el.dataset.pieces === l.name).text(pieces || "");
	});
	$plan.find(".cp-group").each((_i, el) => {
		const $g = $(el);
		const group = decodeURIComponent(el.dataset.group);
		const [color, team] = JSON.parse(group);
		const sum = { planned: 0, cut: 0, laid: 0, diff: 0 };
		group_sizes(frm, group).forEach((size) => {
			const key = size_key({ color, team, size });
			const v = { planned: cint((plan[key] || {}).planned_qty), cut: cint((plan[key] || {}).cut_before), laid: laid[key] || 0 };
			v.diff = v.cut + v.laid - v.planned;
			Object.keys(v).forEach((kind) => {
				sum[kind] += v[kind];
				const $td = $g.find(`[data-${kind}]`).filter((_j, td) => td.getAttribute(`data-${kind}`) === encodeURIComponent(size));
				kind === "diff" ? show_diff($td, v.diff) : $td.text(v[kind] || "-");
			});
		});
		["planned", "cut", "laid"].forEach((kind) => $g.find(`[data-${kind}-total]`).text(sum[kind] || "-"));
		show_diff($g.find("[data-diff-total]"), sum.diff);
		by_group[group] = sum.laid;
	});
	draw_fabric(frm, by_group);
}

function show_diff($td, n) {
	$td.text(n === 0 ? "✓" : n > 0 ? `+${n}` : n)
		.attr("title", n === 0 ? __("Exact") : n > 0 ? __("{0} pcs extra", [n]) : __("{0} pcs short", [-n]))
		.css({ color: n === 0 ? "#16a34a" : n > 0 ? "#b45309" : "#dc2626", fontWeight: 600 });
}

function draw_fabric(frm, pieces) {
	const need = {};
	frm.plan.fabrics.forEach((f) => {
		const key = JSON.stringify([f.fabric, f.fabric_color]);
		need[key] = need[key] || { ...f, qty: 0, missing: false };
		need[key].qty += f.per_piece * (pieces[group_key(f)] || 0);
		if (!f.per_piece) need[key].missing = true;
	});
	const rows = Object.values(need);
	frm.get_field("fabric_plan").$wrapper.html(
		rows.length
			? `<table class="table table-bordered table-sm" style="max-width:640px;margin:0"><thead><tr><th>${__("Fabric")}</th><th>${__("Fabric Color")}</th><th class="text-right">${__("Required for Lays")}</th></tr></thead><tbody>
				${rows.map((f) => `<tr><td>${cp_esc(f.fabric_name)}</td><td>${cp_esc(f.fabric_color)}</td><td class="text-right">${f.missing ? `<span class="text-muted">${__("Enter consumption in the PLM")}</span>` : `<b>${format_number(f.qty, null, 2)}</b> ${cp_esc(f.uom)}`}</td></tr>`).join("")}
			</tbody></table>`
			: `<div class="text-muted">${__("Add Parts in the PLM to see the fabric.")}</div>`
	);
}

function bind($plan, frm) {
	const lay = (name) => (frm.doc.lays || []).find((l) => l.name === name);
	$plan.on("input", "input[data-lay]", (e) => {
		const el = e.currentTarget;
		const digits = el.value.replace(/\D/g, "");
		if (digits !== el.value) el.value = digits;
		const row = lay(el.dataset.lay);
		if (el.dataset.field === "plies") row.plies = cint(digits);
		else {
			const ratio = ratio_of(row);
			ratio[decodeURIComponent(el.dataset.field.slice(5))] = cint(digits);
			row.ratio = JSON.stringify(ratio);
		}
		frm.dirty();
		totals(frm);
	});
	$plan.on("focus", "input[data-lay]", (e) => e.currentTarget.select());
	$plan.on("keydown", "input[data-lay]", (e) => {
		const $all = $plan.find("input[data-lay]");
		const at = $all.index(e.currentTarget);
		const same = $all.filter((_i, el) => el.dataset.field === e.currentTarget.dataset.field);
		const row = same.index(e.currentTarget);
		const next = { ArrowRight: $all.get(at + 1), ArrowLeft: at ? $all.get(at - 1) : null, ArrowDown: same.get(row + 1), ArrowUp: row ? same.get(row - 1) : null, Enter: same.get(row + 1) }[e.key];
		if (!["ArrowRight", "ArrowLeft", "ArrowDown", "ArrowUp", "Enter"].includes(e.key)) return;
		e.preventDefault();
		e.stopPropagation();
		if (next) next.focus();
	});
	$plan.on("click", "[data-add]", (e) => {
		const [color, team] = JSON.parse(decodeURIComponent(e.currentTarget.dataset.add));
		const row = frm.add_child("lays", { color, team: team || null, plies: is_panel(frm) ? 1 : 0, ratio: "{}" });
		frm.dirty();
		draw(frm);
		$plan.find("input[data-lay]").filter((_i, el) => el.dataset.lay === row.name).first().trigger("focus");
	});
	$plan.on("click", "[data-remove]", (e) => {
		const row = lay(e.currentTarget.dataset.remove);
		frappe.model.clear_doc(row.doctype, row.name);
		frm.dirty();
		draw(frm);
	});
	$plan.on("click", "[data-entry]", (e) => create_entry(frm, [e.currentTarget.dataset.entry]));
}

const CP_STYLE = `<style>
	.cp-group { margin-bottom: 26px; } .cp-head { font-size: 15px; margin-bottom: 8px; }
	.cp-table { border-collapse: collapse; }
	.cp-table th, .cp-table td { border: 1px solid var(--border-color); padding: 5px 10px; min-width: 64px; text-align: right; white-space: nowrap; }
	.cp-table th { background: var(--subtle-fg); font-weight: 500; }
	.cp-table .cp-name { min-width: 120px; text-align: left; } .cp-table .cp-left { text-align: left; border: 0; }
	.cp-table thead th:last-child, .cp-table tfoot td:last-child { border: 0; background: none; }
	.cp-table .cp-sum { font-weight: 600; } .cp-table tfoot td { background: var(--subtle-fg); }
	.cp-table td.cp-in { padding: 0; }
	.cp-table input { width: 72px; height: 34px; border: 0; padding: 0 10px; text-align: right; background: transparent; color: var(--text-color); }
	.cp-table input:focus { outline: 2px solid var(--primary); outline-offset: -2px; }
	.cp-tag { padding: 1px 8px; border-radius: 9px; font-size: 12px; background: var(--subtle-fg); } .cp-tag.cut { background: #dcfce7; color: #15803d; }
</style>`;
