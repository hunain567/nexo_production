frappe.ui.form.on("Cutting Entry", {
	setup(frm) {
		frm.set_query("plm", () => ({ filters: { customer_order: frm.doc.customer_order } }));
	},
	refresh(frm) {
		frm.set_df_property("bundles", "cannot_add_rows", true);
		frm.set_df_property("items", "cannot_add_rows", true);
		if (frm.doc.docstatus === 0) {
			frm.add_custom_button(__("Enter Bundles"), () => {
				if (!frm.doc.plm) {
					frappe.msgprint(__("Select Customer Order and PLM first."));
					return;
				}
				frappe
					.call({
						method: "nexo_production.nexo_production.doctype.cutting_entry.cutting_entry.cutting_plan",
						args: { plm: frm.doc.plm, cutting_entry: frm.is_new() ? null : frm.doc.name },
						freeze: true,
					})
					.then((r) => bundle_dialog(frm, r.message || []));
			}).addClass("btn-primary");
		}
		if (frm.doc.docstatus === 1) {
			frm.add_custom_button(__("Bundles"), () => frappe.set_route("List", "Bundle", { cutting_entry: frm.doc.name }));
			frm.add_custom_button(__("Print Bundle Tickets"), () => frm.print_doc());
		}
	},
	customer_order(frm) {
		frm.set_value("plm", null);
	},
	plm(frm) {
		frm.clear_table("bundles");
		frm.clear_table("items");
		frm.refresh_fields();
	},
});

const key_of = (r) => `${r.color}|${r.team || ""}|${r.size}`;
const label_of = (r) => `${r.size}${r.team ? " · " + r.team : ""}`;

// Pick the color, its sizes load below; for each size type how many bundles it was tied into
// (Enter goes to the next size). The pieces are split evenly: 10 pcs in 2 bundles = 5 + 5,
// 37 in 4 = 10 + 9 + 9 + 9. Save Bundles puts them in the form.
function split(pcs, n) {
	if (!pcs || !n) return [];
	const base = Math.floor(pcs / n);
	const extra = pcs % n;
	return Array.from({ length: n }, (_, i) => base + (i < extra ? 1 : 0)).filter((q) => q > 0);
}

function bundle_dialog(frm, plan) {
	if (!plan.length) {
		frappe.msgprint(__("{0} has no quantities.", [frm.doc.plm]));
		return;
	}
	const colors = [...new Set(plan.map((r) => r.color))];
	// per color/team/size: pieces cut and number of bundles
	const state = {};
	plan.forEach((r) => (state[key_of(r)] = { pcs: Math.max(r.planned_qty - r.cut_before, 0), n: 0 }));
	(frm.doc.bundles || []).forEach((b) => {
		const s = state[key_of(b)];
		if (!s) return;
		if (!s.loaded) Object.assign(s, { pcs: 0, n: 0, loaded: true });
		s.pcs += b.qty;
		s.n += 1;
	});

	const d = new frappe.ui.Dialog({
		title: __("Enter Bundles"),
		size: "extra-large",
		fields: [
			{
				fieldtype: "Select",
				fieldname: "color",
				label: __("Garment Color"),
				options: colors,
				default: colors[0],
				reqd: 1,
				description: __("Its sizes load below. Change it to start on the next color."),
				change: () => render(),
			},
			{ fieldtype: "Section Break" },
			{ fieldtype: "HTML", fieldname: "sizes" },
			{ fieldtype: "HTML", fieldname: "totals" },
		],
		primary_action_label: __("Save Bundles"),
		primary_action() {
			frm.clear_table("bundles");
			plan.forEach((r) => {
				const s = state[key_of(r)];
				split(s.pcs, s.n).forEach((qty) => frm.add_child("bundles", { color: r.color, team: r.team, size: r.size, qty: qty }));
			});
			frm.refresh_field("bundles");
			d.hide();
			frm.save();
		},
	});

	const show_totals = () => {
		let bundles = 0;
		let pcs = 0;
		Object.values(state).forEach((s) => {
			const q = split(s.pcs, s.n);
			bundles += q.length;
			pcs += q.reduce((t, x) => t + x, 0);
		});
		d.fields_dict.totals.$wrapper.html(
			`<div style="margin-top:8px"><b>${bundles}</b> ${__("bundle(s)")} · <b>${pcs}</b> ${__("pcs")} ${__("in all colors")}</div>`
		);
	};

	const render = () => {
		const sizes = plan.filter((r) => r.color === d.get_value("color"));
		const body = sizes
			.map((r, i) => {
				const s = state[key_of(r)];
				return `<tr data-key="${frappe.utils.escape_html(key_of(r))}">
					<td style="font-weight:600">${frappe.utils.escape_html(label_of(r))}</td>
					<td style="text-align:right">${r.planned_qty}</td>
					<td style="text-align:right">${r.cut_before}</td>
					<td style="width:110px"><input type="number" min="0" class="form-control input-sm pcs" value="${s.pcs || 0}"></td>
					<td style="width:110px"><input type="number" min="0" class="form-control input-sm n" data-i="${i}" value="${s.n || ""}"></td>
					<td class="preview text-muted"></td></tr>`;
			})
			.join("");
		d.fields_dict.sizes.$wrapper.html(`
			<table class="table table-sm" style="margin:0">
				<thead><tr><th>${__("Size")}</th><th style="text-align:right">${__("Planned")}</th><th style="text-align:right">${__("Cut Before")}</th>
					<th>${__("Cut Pcs")}</th><th>${__("Bundles")}</th><th>${__("Pcs per Bundle")}</th></tr></thead>
				<tbody>${body}</tbody>
			</table>
			<div class="text-muted small">${__("Type the number of bundles and press Enter for the next size. Change Cut Pcs only if a different quantity was cut.")}</div>`);

		const $rows = d.fields_dict.sizes.$wrapper.find("tbody tr");
		const preview = ($tr) => {
			const s = state[$tr.attr("data-key")];
			const q = split(s.pcs, s.n);
			$tr.find(".preview").html(q.length ? q.map((x, j) => `#${j + 1}: <b>${x}</b>`).join(" &nbsp; ") : "");
			show_totals();
		};
		$rows.each(function () {
			const $tr = $(this);
			preview($tr);
			$tr.find(".pcs").on("input", function () {
				state[$tr.attr("data-key")].pcs = cint($(this).val());
				preview($tr);
			});
			$tr.find(".n").on("input", function () {
				state[$tr.attr("data-key")].n = cint($(this).val());
				preview($tr);
			});
		});
		$rows.find("input").on("keydown", function (e) {
			if (e.key !== "Enter") return;
			e.preventDefault();
			const i = cint($(this).closest("tbody").find(".n").index($(this).closest("tr").find(".n")));
			const next = $rows.eq(i + 1).find(".n");
			if (next.length) next.focus().select();
		});
		setTimeout(() => {
			const first = $rows.find(".n").filter((_, el) => !el.value).first();
			(first.length ? first : $rows.find(".n").first()).focus();
		}, 50);
	};

	d.show();
	render();
}
