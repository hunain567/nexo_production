// Raise Material Demands: issue what is in stock, purchase what is short.
frappe.ui.form.on("Production Plan", {
	refresh(frm) {
		if (frm.doc.docstatus !== 1 || !frm.doc.customer_order) return;
		frm.add_custom_button(__("Raise Material Demands"), () => show_material_demands(frm), __("Create"));
	},
});

function show_material_demands(frm) {
	frappe
		.call({
			method: "nexo_production.production_demands.get_material_demands",
			args: { production_plan: frm.doc.name },
			freeze: true,
		})
		.then((r) => {
			const { items, requests } = r.message;
			const esc = frappe.utils.escape_html;
			const fmt = (v) => format_number(v, null, 3);

			const rows = items.map((i) => {
				const open = i.to_transfer > 0 || i.to_purchase > 0;
				let status = __("Requested");
				let color = "blue";
				if (open) {
					if (i.stock >= i.needed) [status, color] = [__("In Stock"), "green"];
					else if (i.stock > 0) [status, color] = [__("Partial"), "orange"];
					else [status, color] = [__("Short"), "red"];
				}
				return { ...i, issue: i.to_transfer, buy: i.to_purchase, sel: open, open, status, color };
			});

			const d = new frappe.ui.Dialog({
				title: __("Raise Material Demands") + " · " + frm.doc.name,
				size: "extra-large",
				fields: [{ fieldtype: "HTML", fieldname: "body" }],
				primary_action_label: __("Raise Selected Requests"),
				primary_action() {
					const selected = rows
						.filter((x) => x.sel && (x.issue > 0 || x.buy > 0))
						.map((x) => ({ item_code: x.item_code, issue: x.issue, purchase: x.buy }));
					if (!selected.length) {
						frappe.msgprint(__("Select at least one item with a quantity."));
						return;
					}
					frappe
						.call({
							method: "nexo_production.production_demands.raise_material_demands",
							args: { production_plan: frm.doc.name, selected: JSON.stringify(selected) },
							freeze: true,
						})
						.then((res) => {
							d.hide();
							frappe.msgprint(__("Material Requests made as draft: {0}", [(res.message || []).join(", ")]));
							frm.reload_doc();
						});
				},
			});
			d.show();
			d.$wrapper.find(".modal-dialog").css({ "max-width": "1400px", width: "96%" });

			const $body = d.fields_dict.body.$wrapper;
			const groups = [...new Set(rows.map((x) => x.item_group || __("Other")))];
			const state = { text: "", group: "", only_open: false };

			const card = (label, value, color) =>
				`<div style="flex:1;min-width:140px;padding:10px 14px;border:1px solid var(--border-color);border-radius:8px">
					<div class="text-muted small">${label}</div>
					<div style="font-size:20px;font-weight:600;color:var(--${color}-600, inherit)">${value}</div></div>`;

			function visible() {
				return rows.filter((x) => {
					const text = (x.item_code + " " + (x.item_name || "")).toLowerCase();
					return (
						(!state.text || text.includes(state.text)) &&
						(!state.group || (x.item_group || __("Other")) === state.group) &&
						(!state.only_open || x.open)
					);
				});
			}

			function render() {
				const list = visible();
				const count = (s) => rows.filter((x) => x.status === s).length;
				let html = `<div style="display:flex;gap:10px;flex-wrap:wrap;margin-bottom:14px">
					${card(__("Total Items"), rows.length, "gray")}
					${card(__("In Stock"), count(__("In Stock")), "green")}
					${card(__("Partial"), count(__("Partial")), "orange")}
					${card(__("Short"), count(__("Short")), "red")}
					${card(__("Requested"), count(__("Requested")), "blue")}</div>`;

				if (requests.length) {
					html += `<div class="text-muted small">${__("Already Requested")}</div><div style="margin:6px 0 12px">`;
					requests.forEach((m) => {
						html += `<a class="btn btn-xs btn-default" style="margin:0 6px 6px 0" href="/app/material-request/${encodeURIComponent(m.name)}">${esc(m.name)} · ${esc(m.kind)} · ${esc(m.status)}</a>`;
					});
					html += "</div>";
				}

				html += `<div style="display:flex;gap:10px;margin-bottom:10px;align-items:center">
					<input class="form-control input-sm" id="md-search" placeholder="${__("Search item")}" value="${esc(state.text)}" style="max-width:260px">
					<select class="form-control input-sm" id="md-group" style="max-width:220px">
						<option value="">${__("All Item Groups")}</option>
						${groups.map((g) => `<option ${g === state.group ? "selected" : ""}>${esc(g)}</option>`).join("")}
					</select>
					<label style="margin:0;display:flex;gap:6px;align-items:center"><input type="checkbox" id="md-open" ${state.only_open ? "checked" : ""}> ${__("Pending only")}</label></div>`;

				html += `<div style="max-height:46vh;overflow:auto"><table class="table table-bordered table-sm" style="margin:0">
					<thead style="position:sticky;top:0;background:var(--bg-color);z-index:1"><tr>
					<th style="width:34px"><input type="checkbox" id="md-all"></th>
					<th>${__("Item")}</th><th>${__("Source Store")}</th><th>${__("UOM")}</th>
					<th class="text-right">${__("Needed")}</th><th class="text-right">${__("In Stock")}</th>
					<th class="text-right">${__("Requested")}</th>
					<th class="text-right" style="width:120px">${__("To Issue")}</th>
					<th class="text-right" style="width:120px">${__("To Purchase")}</th>
					<th>${__("Status")}</th></tr></thead><tbody>`;

				let last = null;
				list.forEach((x) => {
					const g = x.item_group || __("Other");
					if (g !== last) {
						html += `<tr style="background:var(--subtle-fg)"><td colspan="10"><b>${esc(g)}</b></td></tr>`;
						last = g;
					}
					const i = rows.indexOf(x);
					const bad = x.source_exists ? "" : "color:var(--red-600)";
					html += `<tr><td><input type="checkbox" class="md-sel" data-i="${i}" ${x.sel ? "checked" : ""}></td>
						<td>${esc(x.item_code)}<div class="text-muted small">${esc(x.item_name || "")}</div></td>
						<td style="${bad}">${esc(x.source || __("Not set"))}</td><td>${esc(x.uom || "")}</td>
						<td class="text-right">${fmt(x.needed)}</td><td class="text-right">${fmt(x.stock)}</td>
						<td class="text-right">${fmt(x.transfer_requested + x.purchase_requested)}</td>
						<td><input type="number" min="0" step="any" class="form-control input-sm text-right md-qty" data-i="${i}" data-k="issue" value="${x.issue}"></td>
						<td><input type="number" min="0" step="any" class="form-control input-sm text-right md-qty" data-i="${i}" data-k="buy" value="${x.buy}"></td>
						<td><span class="indicator-pill ${x.color}">${x.status}</span></td></tr>`;
				});
				if (!list.length) html += `<tr><td colspan="10" class="text-muted text-center">${__("No items")}</td></tr>`;
				html += "</tbody></table></div>";

				const chosen = rows.filter((x) => x.sel);
				html += `<div class="text-muted" style="margin-top:10px">${__("Selected")}: <b>${chosen.length}</b> ·
					${__("Issue lines")}: <b>${chosen.filter((x) => x.issue > 0).length}</b> ·
					${__("Purchase lines")}: <b>${chosen.filter((x) => x.buy > 0).length}</b></div>`;

				$body.html(html);
				bind();
			}

			function bind() {
				$body.find("#md-search").on("input", function () {
					state.text = this.value.toLowerCase();
					render();
					$body.find("#md-search").focus().val(this.value);
				});
				$body.find("#md-group").on("change", function () {
					state.group = this.value;
					render();
				});
				$body.find("#md-open").on("change", function () {
					state.only_open = this.checked;
					render();
				});
				$body.find("#md-all").on("change", function () {
					visible().forEach((x) => (x.sel = this.checked && x.open));
					render();
				});
				$body.find(".md-sel").on("change", function () {
					rows[this.dataset.i].sel = this.checked;
				});
				$body.find(".md-qty").on("change", function () {
					const row = rows[this.dataset.i];
					row[this.dataset.k] = Math.max(flt(this.value), 0);
					row.sel = row.issue > 0 || row.buy > 0;
					render();
				});
			}
			render();
		});
}
