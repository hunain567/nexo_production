// Create Purchase Order from the PLM: what is in stock, what other orders hold, what is on the way,
// and what is still to be bought, then one draft Purchase Order per supplier.
frappe.provide("nexo_production");

nexo_production.PurchaseDialog = class PurchaseDialog {
	constructor(frm) {
		this.frm = frm;
		if (frm.is_dirty()) {
			frappe.msgprint(__("Save the PLM first."));
			return;
		}
		frappe.dom.freeze(__("Checking stock..."));
		frappe
			.call({ method: "nexo_production.material_planning.get_material_status", args: { plm: frm.doc.name } })
			.then((r) => {
				this.rows = (r.message || []).map((x) => ({ ...x, qty: x.to_order, supplier: "", selected: false }));
				this.make();
			})
			.always(() => frappe.dom.unfreeze());
	}

	make() {
		if (!this.rows.length) {
			frappe.msgprint(__("This PLM has no fabric, accessories or packing yet."));
			return;
		}
		this.dialog = new frappe.ui.Dialog({
			title: __("Create Purchase Order"),
			size: "extra-large",
			static: true,
			no_submit_on_enter: true,
			fields: [
				{
					fieldname: "schedule_date",
					fieldtype: "Date",
					label: __("Required By"),
					reqd: 1,
					default: frappe.datetime.add_days(frappe.datetime.get_today(), 7),
				},
				{ fieldtype: "Column Break" },
				{ fieldname: "only_short", fieldtype: "Check", label: __("Show only what is short"), default: 1 },
				{ fieldname: "only_open", fieldtype: "Check", label: __("Hide items that have a supplier"), default: 0 },
				{ fieldtype: "Section Break" },
				{ fieldname: "bar", fieldtype: "HTML" },
				{ fieldname: "table", fieldtype: "HTML" },
				{ fieldname: "summary", fieldtype: "HTML" },
			],
			primary_action_label: __("Create Purchase Orders"),
			primary_action: () => this.create(),
		});
		// the filters are kept here: the dialog gives its defaults only after it is drawn
		this.filters = { only_short: 1, only_open: 0 };
		["only_short", "only_open"].forEach((f) =>
			this.dialog.fields_dict[f].$input.on("change", (e) => {
				this.filters[f] = e.currentTarget.checked ? 1 : 0;
				this.draw();
			})
		);
		this.$body = this.dialog.fields_dict.table.$wrapper;
		this.open_pos = new Set();
		this.make_bar();
		this.bind();
		this.dialog.show();
		// static keeps the ticks safe from a stray click outside; the × still closes it
		this.dialog.get_close_btn().show();
		this.draw();
	}

	// Fresh stock and orders, keeping what was typed for the items still to buy.
	reload() {
		const kept = {};
		this.rows.forEach((r) => (kept[r.item_code] = r));
		return frappe
			.call({ method: "nexo_production.material_planning.get_material_status", args: { plm: this.frm.doc.name } })
			.then((r) => {
				this.rows = (r.message || []).map((x) => {
					const old = kept[x.item_code] || {};
					return { ...x, qty: x.to_order, rate: old.rate ?? x.rate, supplier: x.to_order > 0 ? old.supplier || "" : "", selected: false };
				});
				this.draw();
			});
	}

	// Pick items, then one supplier for all of them.
	make_bar() {
		const $bar = this.dialog.fields_dict.bar.$wrapper;
		$bar.html(`<div class="pod-bar" style="display:flex;gap:12px;align-items:center;flex-wrap:wrap;padding:10px 12px;margin-bottom:12px;
				border:1px solid var(--border-color);border-radius:var(--border-radius-md);background:var(--subtle-fg)">
			<div class="pod-count" style="min-width:200px"></div>
			<div class="pod-bar-supplier" style="width:280px"></div>
			<button type="button" class="btn btn-primary btn-sm pod-set">${__("Set Supplier")}</button>
			<a class="pod-clear text-muted small" role="button">${__("Clear Selection")}</a>
		</div>`);
		this.supplier_control = frappe.ui.form.make_control({
			df: { fieldtype: "Link", options: "Supplier", fieldname: "bar_supplier", placeholder: __("Supplier") },
			parent: $bar.find(".pod-bar-supplier"),
			render_input: true,
			only_input: true,
		});
		// a white box with a border, so it reads as a place to type
		this.supplier_control.$input.css({ background: "var(--fg-color)", border: "1px solid var(--border-color)" });
		$bar.on("click", ".pod-set", () => this.set_supplier());
		$bar.on("click", ".pod-clear", () => {
			this.rows.forEach((r) => (r.selected = false));
			this.draw();
		});
	}

	set_supplier() {
		const supplier = this.supplier_control.get_value();
		const chosen = this.rows.filter((r) => r.selected);
		if (!chosen.length) return frappe.show_alert({ message: __("Tick the items first."), indicator: "orange" });
		if (!supplier) return frappe.show_alert({ message: __("Select a supplier."), indicator: "orange" });
		chosen.forEach((r) => {
			r.supplier = supplier;
			r.selected = false;
		});
		// empty the box for the next supplier (the pick list can write the old name back a moment later)
		this.supplier_control.set_value("");
		setTimeout(() => this.supplier_control.$input.val(""), 300);
		this.last_clicked = null;
		this.draw();
		frappe.show_alert({ message: __("{0} items set to {1}", [chosen.length, frappe.utils.escape_html(supplier)]), indicator: "green" });
	}

	// bought in full for this order: shown under its Purchase Order, not in the list to buy
	fully_ordered(r) {
		return r.to_order <= 0 && !flt(r.qty) && (r.purchase_orders || []).length > 0;
	}

	visible() {
		const { only_short, only_open } = this.filters;
		return this.rows
			.map((r, i) => [r, i])
			.filter(([r]) => !this.fully_ordered(r))
			.filter(([r]) => (!only_short || r.to_order > 0 || flt(r.qty) > 0) && (!only_open || !r.supplier));
	}

	draw() {
		const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
		const num = nexo_production.qty_text;
		const td = "padding:6px 8px;border:1px solid var(--border-color);vertical-align:middle";
		const th = `${td};background:var(--subtle-fg);font-weight:600;white-space:nowrap`;
		const right = ";text-align:right;white-space:nowrap";
		// long stock headings wrap onto two lines so the item names keep their room
		const num_th = `${th};text-align:right;white-space:normal;width:90px;line-height:1.3`;
		const shown = this.visible();
		this.order = shown.map(([, i]) => i);
		const kinds = [...new Set(shown.map(([r]) => r.kind))];
		const all = shown.length && shown.every(([r]) => r.selected);
		const body = kinds
			.map((kind) => {
				const list = shown.filter(([r]) => r.kind === kind);
				return `<tr><td colspan="10" style="${td};background:var(--subtle-accent);font-weight:600">${esc(__(kind))}</td></tr>
					${list
						.map(([r, i]) => {
							const uom = esc(r.uom || "");
							const enough = r.to_order <= 0;
							const over = flt(r.qty) > r.to_order + 0.0005;
							const committed = r.committed ? `<a class="pod-held" data-i="${i}" role="button">${num(r.committed)}</a>` : num(0);
							const last = r.last_purchase && r.last_purchase.supplier
								? `<div class="text-muted small">${__("Last: {0} @ {1}", [esc(r.last_purchase.supplier), format_number(r.last_purchase.rate)])}</div>`
								: "";
							const supplier = r.supplier
								? `<span class="indicator-pill blue" style="white-space:nowrap">${esc(r.supplier)}</span>
									<a class="pod-unset text-muted" role="button" title="${__("Remove")}" style="margin-left:4px">×</a>`
								: flt(r.qty) > 0
									? `<span class="text-muted small">${__("Not set")}</span>`
									: "";
							return `<tr data-i="${i}" style="${r.selected ? "background:var(--blue-50)" : enough && !flt(r.qty) ? "color:var(--text-muted)" : ""}">
								<td style="${td};width:32px;text-align:center"><input type="checkbox" class="pod-pick" ${r.selected ? "checked" : ""}></td>
								<td style="${td}"><b>${esc(r.item_name)}</b>${r.item_name !== r.item_code ? `<div class="text-muted small">${esc(r.item_code)}</div>` : ""}${last}</td>
								<td style="${td}${right}">${num(r.still_needed)} ${uom}</td>
								<td style="${td}${right}">${num(r.in_stock)}${r.on_order_general ? `<div class="text-muted small">${__("+{0} coming", [num(r.on_order_general)])}</div>` : ""}</td>
								<td style="${td}${right}">${committed}</td>
								<td style="${td}${right}">${num(r.free)}</td>
								<td style="${td}${right}">${num(r.on_order)}${(r.purchase_orders || [])
									.map((po) => `<div class="small"><a href="/app/purchase-order/${encodeURIComponent(po.purchase_order)}" target="_blank">${esc(po.purchase_order)}</a></div>`)
									.join("")}</td>
								<td style="${td};width:120px">
									<input type="number" min="0" step="any" class="form-control input-xs pod-qty" value="${flt(r.qty, 3)}"
										style="text-align:right;${over ? "border:1px solid var(--orange-500)" : ""}" title="${over ? __("More than needed") : ""}">
								</td>
								<td style="${td};width:100px"><input type="number" min="0" step="any" class="form-control input-xs pod-rate" value="${flt(r.rate)}" style="text-align:right"></td>
								<td style="${td};white-space:nowrap">${supplier}</td>
							</tr>`;
						})
						.join("")}`;
			})
			.join("");
		// redrawing must not jump the list back to the top
		const scroll = this.$body.find(".pod-scroll").scrollTop() || 0;
		this.$body.html(`<div class="pod-scroll" style="overflow-x:auto;max-height:55vh;overflow-y:auto"><table style="width:100%;border-collapse:collapse">
			<thead style="position:sticky;top:0;z-index:1"><tr>
				<th style="${th};text-align:center"><input type="checkbox" class="pod-pick-all" ${all ? "checked" : ""} title="${__("Select all")}"></th>
				<th style="${th}">${__("Item")}</th>
				<th style="${num_th}">${__("Required")}</th>
				<th style="${num_th}">${__("In Stock")}</th>
				<th style="${num_th}">${__("Reserved")}</th>
				<th style="${num_th}">${__("Available")}</th>
				<th style="${num_th}">${__("Ordered")}</th>
				<th style="${th};text-align:right">${__("To Order")}</th>
				<th style="${th};text-align:right">${__("Rate")}</th>
				<th style="${th}">${__("Supplier")}</th>
			</tr></thead>
			<tbody>${body || `<tr><td colspan="10" style="${td}" class="text-muted">${__("Nothing to show.")}</td></tr>`}</tbody>
		</table>${this.ordered_html(td, th)}</div>
`);
		this.$body.find(".pod-scroll").scrollTop(scroll);
		this.draw_bar();
		this.draw_summary();
	}

	// Items already bought for this order, grouped by their Purchase Order.
	ordered_html(td, th) {
		const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
		const num = nexo_production.qty_text;
		const by_po = {};
		this.rows.forEach((r) =>
			(r.purchase_orders || []).forEach((po) => {
				const group = (by_po[po.purchase_order] = by_po[po.purchase_order] || { ...po, items: [] });
				group.items.push({ ...po, item_code: r.item_code, item_name: r.item_name, uom: r.uom });
			})
		);
		const pos = Object.values(by_po);
		if (!pos.length) return "";
		const color = { Draft: "red", "To Receive and Bill": "orange", "To Receive": "orange", "To Bill": "blue", Completed: "green" };
		return `<div style="margin-top:16px;font-weight:600">${__("Already Ordered")}</div>
			<table style="width:100%;border-collapse:collapse;margin-top:6px">
			<thead><tr><th style="${th}">${__("Item")}</th><th style="${th};text-align:right">${__("Ordered")}</th>
				<th style="${th};text-align:right">${__("Received")}</th></tr></thead>
			<tbody>${pos
				.map(
					(po) => {
						const open = this.open_pos.has(po.purchase_order);
						return `<tr class="pod-po" data-po="${esc(po.purchase_order)}" role="button" style="cursor:pointer"><td colspan="3" style="${td};background:var(--subtle-accent)">
						${frappe.utils.icon(open ? "down" : "right", "sm")}
						<a href="/app/purchase-order/${encodeURIComponent(po.purchase_order)}" target="_blank" class="pod-po-link" style="margin-left:4px"><b>${esc(po.purchase_order)}</b></a>
						<span class="text-muted" style="margin:0 6px">·</span>${esc(po.supplier)}
						<span class="text-muted" style="margin:0 6px">·</span>${po.items.length === 1 ? __("1 item") : __("{0} items", [po.items.length])}
						<span class="indicator-pill ${color[po.status] || "gray"}" style="margin-left:8px">${esc(__(po.status))}</span></td></tr>
					${!open ? "" : po.items
						.map(
							(i) => `<tr><td style="${td}">${esc(i.item_name)}${i.item_name !== i.item_code ? ` <span class="text-muted small">${esc(i.item_code)}</span>` : ""}</td>
							<td style="${td};text-align:right;white-space:nowrap">${num(i.qty)} ${esc(i.uom || "")}</td>
							<td style="${td};text-align:right;white-space:nowrap">${num(i.received)}</td></tr>`
						)
						.join("")}`;
					}
				)
				.join("")}</tbody></table>`;
	}

	draw_bar() {
		const n = this.rows.filter((r) => r.selected).length;
		const $bar = this.dialog.fields_dict.bar.$wrapper;
		$bar.find(".pod-count").html(
			n
				? `<b>${n === 1 ? __("1 item ticked") : __("{0} items ticked", [n])}</b>`
				: `<span class="text-muted" title="${__("Hold Shift to tick a range")}">${__("Tick items below, then pick their supplier")}</span>`
		);
		$bar.find(".pod-set").prop("disabled", !n);
		$bar.find(".pod-clear").toggle(Boolean(n));
	}

	// The Purchase Orders that will be made.
	draw_summary() {
		const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
		const to_buy = this.rows.filter((r) => flt(r.qty) > 0);
		const by_supplier = {};
		to_buy.filter((r) => r.supplier).forEach((r) => (by_supplier[r.supplier] = (by_supplier[r.supplier] || 0) + 1));
		const missing = to_buy.filter((r) => !r.supplier).length;
		const items = (n) => (n === 1 ? __("1 item") : __("{0} items", [n]));
		const pill = (color, text) => `<span class="indicator-pill ${color}" style="margin:0 6px 6px 0">${text}</span>`;
		this.dialog.fields_dict.summary.$wrapper.html(
			to_buy.length
				? `<div style="margin-top:12px"><div style="font-weight:600;margin-bottom:6px">${__("Purchase Orders to create")}</div>
					${Object.entries(by_supplier).map(([s, n]) => pill("green", `${esc(s)}: ${items(n)}`)).join("")}
					${missing ? pill("gray", `${__("No supplier yet, order later")}: ${items(missing)}`) : ""}</div>`
				: ""
		);
	}

	bind() {
		const index = (el) => cint($(el).closest("tr").attr("data-i"));
		this.$body.on("click", ".pod-pick", (e) => {
			const i = index(e.currentTarget);
			const on = e.currentTarget.checked;
			// Shift: everything between the last ticked row and this one
			if (e.shiftKey && this.last_clicked != null) {
				const a = this.order.indexOf(this.last_clicked);
				const b = this.order.indexOf(i);
				if (a > -1 && b > -1) {
					this.order.slice(Math.min(a, b), Math.max(a, b) + 1).forEach((k) => (this.rows[k].selected = on));
				}
			}
			this.rows[i].selected = on;
			this.last_clicked = i;
			this.draw();
		});
		this.$body.on("click", ".pod-pick-all", (e) => {
			this.visible().forEach(([r]) => (r.selected = e.currentTarget.checked));
			this.draw();
		});
		this.$body.on("click", ".pod-unset", (e) => {
			this.rows[index(e.currentTarget)].supplier = "";
			this.draw();
		});
		this.$body.on("change", ".pod-qty", (e) => {
			this.rows[index(e.currentTarget)].qty = Math.max(flt(e.currentTarget.value), 0);
			this.draw();
		});
		this.$body.on("change", ".pod-rate", (e) => (this.rows[index(e.currentTarget)].rate = flt(e.currentTarget.value)));
		// a Purchase Order's items show when its line is clicked; its number opens the order
		this.$body.on("click", ".pod-po", (e) => {
			if ($(e.target).closest(".pod-po-link").length) return;
			const po = e.currentTarget.dataset.po;
			this.open_pos.has(po) ? this.open_pos.delete(po) : this.open_pos.add(po);
			this.draw();
		});
		this.$body.on("click", ".pod-held", (e) => nexo_production.show_committed(this.rows[cint(e.currentTarget.dataset.i)]));
	}

	create() {
		const to_buy = this.rows.filter((r) => flt(r.qty) > 0);
		if (!to_buy.length) return frappe.msgprint(__("Nothing to order. Enter a quantity in To Order."));
		// only the items that have a supplier are ordered now; the rest wait for a later round
		const chosen = to_buy.filter((r) => r.supplier);
		if (!chosen.length) return frappe.msgprint(__("Set the supplier of the items you want to order now."));
		const later = to_buy.length - chosen.length;
		const over = chosen.filter((r) => flt(r.qty) > r.to_order + 0.0005).map((r) => r.item_name);
		const go = () =>
			frappe
				.call({
					method: "nexo_production.material_planning.create_purchase_orders",
					args: {
						plm: this.frm.doc.name,
						schedule_date: this.dialog.get_value("schedule_date"),
						rows: chosen.map((r) => ({ item_code: r.item_code, qty: r.qty, supplier: r.supplier, rate: r.rate })),
					},
					freeze: true,
					freeze_message: __("Creating Purchase Orders..."),
				})
				.then((r) => {
					// the window stays open: the new orders move to Already Ordered, the rest can be bought next
					const links = (r.message || []).map(
						(po) => `<a href="/app/purchase-order/${encodeURIComponent(po)}" target="_blank">${frappe.utils.escape_html(po)}</a>`
					);
					frappe.show_alert({ message: __("Draft Purchase Orders created: {0}", [links.join(", ")]), indicator: "green" }, 10);
					this.reload();
					nexo_production.load_material_status(this.frm);
				});
		const notes = [];
		if (later) {
			notes.push(
				__("{0} items have no supplier yet. They are not ordered now; open this window again when you know their supplier.", [later])
			);
		}
		if (over.length) notes.push(__("You are ordering more than needed for: {0}.", [frappe.utils.escape_html(over.join(", "))]));
		if (notes.length) {
			frappe.confirm(`${notes.map((n) => `<p>${n}</p>`).join("")}<p>${__("Create the Purchase Orders?")}</p>`, go);
		} else {
			go();
		}
	}
};

// Whole numbers without decimals, the rest with up to 3.
nexo_production.qty_text = function (v) {
	v = flt(v, 3);
	return format_number(v, null, Number.isInteger(v) ? 0 : 3);
};

// The orders that hold the stock of an item.
nexo_production.show_committed = function (row) {
	const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
	const td = "padding:6px 10px;border:1px solid var(--border-color)";
	const list = row.committed_to || [];
	frappe.msgprint({
		title: __("Reserved: {0}", [esc(row.item_name)]),
		message: `<table style="width:100%;border-collapse:collapse">
			<thead><tr><th style="${td}">${__("Customer Order")}</th><th style="${td}">${__("Customer")}</th>
				<th style="${td}">${__("Customer's Purchase Order")}</th><th style="${td};text-align:right">${__("Still Needed")}</th></tr></thead>
			<tbody>${list
				.map(
					(h) => `<tr><td style="${td}"><a href="/app/customer-order/${encodeURIComponent(h.customer_order)}">${esc(h.customer_order)}</a></td>
					<td style="${td}">${esc(h.customer)}</td><td style="${td}">${esc(h.po)}</td>
					<td style="${td};text-align:right">${nexo_production.qty_text(h.qty)} ${esc(row.uom)}</td></tr>`
				)
				.join("")}</tbody></table>`,
	});
};

// Stock of the PLM's materials, shown in the Fabric, Accessories and Packing tables.
nexo_production.load_material_status = function (frm) {
	if (frm.is_new() || frm.material_status_loading) return;
	frm.material_status_loading = true;
	frappe
		// unsaved changes count too, so the column follows what is typed
		.call({
			method: "nexo_production.material_planning.get_material_status",
			args: { plm: frm.doc.name, doc: frm.is_dirty() ? frm.doc : null },
		})
		.then((r) => {
			frm.material_status = { doc: frm.doc.name, items: {} };
			(r.message || []).forEach((x) => (frm.material_status.items[x.item_code] = x));
			if (frm.material_status_redraw) frm.material_status_redraw();
		})
		.always(() => (frm.material_status_loading = false));
};

// The "Available" cell of an item, or null while the stock is not loaded.
nexo_production.available_cell = function (frm, item, style, attrs) {
	const status = frm.material_status;
	if (!status || status.doc !== frm.doc.name) return null;
	const r = status.items[item];
	if (!r) return `<td style="${style}" ${attrs || ""}></td>`;
	const short = r.to_order > 0;
	const color = short ? "red" : "green";
	const uom = frappe.utils.escape_html(r.uom || "");
	const q = nexo_production.qty_text;
	// short: how much is missing; covered: how much is in stock for it, or already ordered
	const text = short
		? __("{0} {1} short", [q(r.to_order), uom])
		: r.free >= r.still_needed || !r.on_order
			? __("{0} {1} available", [q(r.free), uom])
			: __("{0} {1} ordered", [q(r.on_order), uom]);
	const tip = __("In Stock {0}, Reserved {1}, Available {2}, Ordered {3}", [r.in_stock, r.committed, r.free, r.on_order]);
	return `<td style="${style};white-space:nowrap" ${attrs || ""}>
		<span class="indicator-pill ${color} nx-available" data-item="${frappe.utils.escape_html(item)}" title="${frappe.utils.escape_html(tip)}" role="button">${text}</span></td>`;
};
