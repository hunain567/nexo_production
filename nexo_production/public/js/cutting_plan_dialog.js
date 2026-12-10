// The Cutting Plan window: order, style, sizes and quantities in one place, like Add Style in the Customer Order.
// Loaded with the Customer Order, PLM and Cutting Plan forms.
frappe.provide("nexo_production");

// Fabrics with what is required, what the store has and what is short. One fabric in two colors shares its stock.
nexo_production.fabric_table = function (fabrics, stock) {
	const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
	if (!fabrics.length) return `<div class="text-muted">${__("Enter the Parts and consumption in the PLM to see the fabric.")}</div>`;
	const names = [...new Set(fabrics.map((f) => f.fabric))];
	const num = (n) => format_number(n, null, 2);
	const rows = names.map((name) => {
		const list = fabrics.filter((f) => f.fabric === name);
		const need = list.reduce((t, f) => t + flt(f.required_qty), 0);
		const have = stock ? stock[name] : undefined;
		const unknown = have === undefined || have === null;
		const short = !unknown && need - have > 0.001;
		return list
			.map(
				(f, i) => `<tr>${i ? "" : `<td rowspan="${list.length}"><b>${esc(f.fabric_name || f.fabric)}</b></td>`}
				<td>${esc(f.fabric_color)}</td><td class="text-right"><b>${num(f.required_qty)}</b> ${esc(f.uom)}</td>
				${i ? "" : `<td rowspan="${list.length}" class="text-right">${unknown ? "-" : num(have)}</td><td rowspan="${list.length}">${unknown ? "" : short ? `<span style="color:#dc2626;font-weight:600">${__("{0} short", [num(need - have)])}</span>` : `<span style="color:#16a34a;font-weight:600">✓ ${__("Available")}</span>`}</td>`}</tr>`
			)
			.join("");
	});
	return `<table class="table table-bordered table-sm" style="max-width:760px;margin:0"><thead><tr><th>${__("Fabric")}</th><th>${__("Fabric Color")}</th><th class="text-right">${__("Required")}</th><th class="text-right">${__("In Stock")}</th><th></th></tr></thead><tbody>${rows.join("")}</tbody></table>`;
};

nexo_production.CuttingPlanDialog = class CuttingPlanDialog {
	// customer_order / plm: already known. plan: the Cutting Plan form that is being edited.
	constructor({ customer_order, plm, plan }) {
		this.plan = plan;
		this.plm = plm || "";
		this.styles = [];
		this.qty = {};
		this.sizes = new Set();
		const order = customer_order || "";
		this.dialog = new frappe.ui.Dialog({
			title: plan ? __("Edit {0}", [plan.doc.name]) : __("Cutting Plan"),
			size: "extra-large",
			static: true,
			no_submit_on_enter: true,
			fields: [
				{
					fieldname: "customer", fieldtype: "Link", label: __("Customer"), options: "Customer", only_select: 1, hidden: order ? 1 : 0,
					onchange: () => this.customer_changed(),
				},
				{ fieldtype: "Column Break" },
				{
					fieldname: "customer_order", fieldtype: "Link", label: __("Customer Order"), options: "Customer Order", reqd: order ? 0 : 1, only_select: 1, hidden: order ? 1 : 0,
					get_query: () => ({
						filters: {
							status: ["in", ["Confirmed", "In Production"]],
							...(this.dialog.get_value("customer") ? { customer: this.dialog.get_value("customer") } : {}),
						},
					}),
					onchange: () => this.order_changed(),
				},
				{ fieldtype: "Section Break", label: __("Style") },
				{ fieldname: "style_list", fieldtype: "HTML" },
				{ fieldtype: "Section Break", label: __("Size") },
				{ fieldname: "size_list", fieldtype: "HTML" },
				{ fieldtype: "Section Break", label: __("Qty to Cut") },
				{ fieldname: "qty_grid", fieldtype: "HTML" },
				{ fieldtype: "Section Break", label: __("Fabric Required") },
				{ fieldname: "fabric_list", fieldtype: "HTML" },
			],
			primary_action_label: plan ? __("Update and Send to Store") : __("Make Plan and Send to Store"),
			primary_action: () => this.save(),
		});
		this.dialog.$wrapper.addClass("cutting-plan-dialog").on("hidden.bs.modal", () => {
			$(document).off("hidden.bs.modal.cutting_plan");
			this.dialog.$wrapper.remove();
		});
		// a message closed on top of this window stops it from scrolling
		$(document).on("hidden.bs.modal.cutting_plan", () => $("body").addClass("modal-open"));
		$(CP_STYLE).appendTo(this.dialog.$body);
		this.bind();
		this.dialog.get_close_btn().show();
		this.dialog.show();
		this.draw_styles();
		this.draw();
		if (order) this.load_order(order);
	}

	wrapper(fieldname) {
		return this.dialog.get_field(fieldname).$wrapper;
	}

	customer_changed() {
		const customer = this.dialog.get_value("customer") || "";
		if (customer === (this.customer || "")) return;
		this.customer = customer;
		const field = this.dialog.get_field("customer_order");
		if (field.$input) field.$input.cache = {};
		if (customer && this.order && this.order_customer !== customer) this.dialog.set_value("customer_order", "");
	}

	order_changed() {
		const order = this.dialog.get_value("customer_order") || "";
		if (order === (this.order || "")) return;
		this.plm = "";
		this.load_order(order);
	}

	load_order(order) {
		this.order = order;
		this.styles = [];
		if (!order) {
			this.dialog.set_title(__("Cutting Plan"));
			this.draw_styles();
			return this.load_style("");
		}
		return this.call("get_styles", { customer_order: order }).then((r) => {
			if (order !== this.order) return;
			this.styles = r.styles;
			this.order_customer = r.customer;
			// the order brings its customer; from here the list of orders is this customer's
			this.customer = r.customer;
			this.dialog.set_value("customer", r.customer);
			const field = this.dialog.get_field("customer_order");
			if (field.$input) field.$input.cache = {};
			this.dialog.set_title(`${this.plan ? __("Edit {0}", [this.plan.doc.name]) : __("Cutting Plan")} · ${r.customer} · PO ${r.po}`);
			const ready = this.styles.filter((s) => s.plm);
			const start = ready.find((s) => s.plm === this.plm) || (ready.length === 1 ? ready[0] : null);
			this.load_style(start ? start.plm : "");
		});
	}

	load_style(plm) {
		this.plm = plm;
		this.data = null;
		this.qty = {};
		this.sizes = new Set();
		this.draw_styles();
		this.draw();
		if (!plm) return Promise.resolve();
		return this.call("get_plan_data", { plm, cutting_plan: this.plan ? this.plan.doc.name : null }).then((data) => {
			if (plm !== this.plm) return;
			this.data = data;
			// a new plan starts with everything that is left; editing starts with the plan's own pieces
			if (this.plan) {
				(this.plan.doc.items || []).forEach((r) => (this.qty[this.key(r.color, r.team, r.size)] = cint(r.qty)));
				this.sizes = new Set((this.plan.doc.items || []).map((r) => r.size));
			} else {
				data.rows.forEach((r) => (this.qty[this.key(r.color, r.team, r.size)] = r.left));
				this.sizes = new Set(data.rows.filter((r) => r.left).map((r) => r.size));
			}
			this.draw();
		});
	}

	call(method, args, freeze) {
		return frappe
			.call({ method: `nexo_production.nexo_production.doctype.cutting_plan.cutting_plan.${method}`, args, freeze })
			.then((r) => r.message);
	}

	key(color, team, size) {
		return JSON.stringify([color, team || "", size]);
	}

	draw_styles() {
		const esc = frappe.utils.escape_html;
		const list = this.plan ? this.styles.filter((s) => s.plm === this.plm) : this.styles;
		this.wrapper("style_list").html(
			list.length
				? `<div class="cpd-styles">${list
						.map(
							(s) => `<button type="button" class="cpd-style ${s.plm && s.plm === this.plm ? "on" : ""}" ${s.plm ? `data-plm="${encodeURIComponent(s.plm)}" aria-pressed="${s.plm === this.plm}"` : "disabled"}>
								${s.image ? `<img src="${esc(s.image)}" alt="">` : `<span class="cpd-nophoto"></span>`}
								<span><b>${esc(s.style)}</b><br><span class="text-muted">${s.plm ? esc(s.style_name || "") : __("Make the PLM first")}</span></span></button>`
						)
						.join("")}</div>`
				: `<div class="text-muted">${this.order ? __("Loading...") : __("Select the Customer Order.")}</div>`
		);
	}

	draw() {
		const esc = frappe.utils.escape_html;
		if (!this.data) {
			const text = this.plm ? __("Loading...") : __("Select the Style.");
			this.wrapper("size_list").html(`<div class="text-muted">${text}</div>`);
			["qty_grid", "fabric_list"].forEach((f) => this.wrapper(f).html(""));
			return;
		}
		const sizes = [...new Set(this.data.rows.map((r) => r.size))];
		const left = (size) => this.data.rows.filter((r) => r.size === size).reduce((t, r) => t + r.left, 0);
		this.wrapper("size_list").html(
			`<div class="cpd-links"><a data-sizes="all">${__("Select All")}</a><a data-sizes="none">${__("Clear")}</a></div>
			<div class="cpd-sizes">${sizes
				.map((s) => `<label><input type="checkbox" data-size="${encodeURIComponent(s)}" ${this.sizes.has(s) ? "checked" : ""}>${esc(s)}<span class="text-muted">&nbsp;(${left(s) ? __("{0} left", [left(s)]) : __("done")})</span></label>`)
				.join("")}</div>`
		);
		this.draw_grid();
	}

	draw_grid() {
		const esc = frappe.utils.escape_html;
		this.grid_sizes = [...new Set(this.data.rows.map((r) => r.size))].filter((s) => this.sizes.has(s));
		this.lines = [...new Set(this.data.rows.map((r) => JSON.stringify([r.color, r.team])))].map((l) => JSON.parse(l));
		const $grid = this.wrapper("qty_grid");
		if (!this.grid_sizes.length) {
			$grid.html(`<div class="text-muted">${__("Select the sizes to cut.")}</div>`);
			return this.totals();
		}
		const row_of = (line, size) => this.data.rows.find((r) => r.color === line[0] && r.team === line[1] && r.size === size);
		$grid.html(`<div style="overflow-x:auto"><table class="cpd-grid"><thead><tr><th class="cpd-name">${__("Color")}</th>${this.grid_sizes.map((s) => `<th>${esc(s)}</th>`).join("")}<th>${__("Total")}</th></tr></thead>
			<tbody>${this.lines
				.map((line, y) => `<tr><td class="cpd-name">${line.filter(Boolean).map(esc).join(" · ")}</td>${this.grid_sizes
					.map((s, x) => {
						const r = row_of(line, s);
						return r
							? `<td class="cpd-cell"><input type="text" inputmode="numeric" autocomplete="off" data-y="${y}" data-x="${x}" value="${this.qty[this.key(line[0], line[1], s)] || ""}" title="${__("Order {0}, cut {1}, in other plans {2}, left {3}", [r.order, r.cut, r.planned, r.left])}" aria-label="${esc([...line, s].filter(Boolean).join(" "))}"></td>`
							: `<td class="text-muted">-</td>`;
					})
					.join("")}<td class="cpd-total" data-row="${y}"></td></tr>`)
				.join("")}</tbody>
			<tfoot><tr><td class="cpd-name cpd-total">${__("Total")}</td>${this.grid_sizes.map((s, x) => `<td class="cpd-total" data-col="${x}"></td>`).join("")}<td class="cpd-total" data-all></td></tr></tfoot></table></div>
			<div class="cpd-over"></div>`);
		this.totals();
	}

	// the pieces entered, of the ticked sizes
	items() {
		const out = [];
		(this.lines || []).forEach(([color, team]) =>
			(this.grid_sizes || []).forEach((size) => {
				const qty = cint(this.qty[this.key(color, team, size)]);
				if (qty && this.data.rows.some((r) => r.color === color && r.team === team && r.size === size)) out.push({ color, team, size, qty });
			})
		);
		return out;
	}

	totals() {
		const items = this.items();
		const $grid = this.wrapper("qty_grid");
		const sum = (list) => list.reduce((t, i) => t + i.qty, 0) || "";
		this.lines.forEach(([color, team], y) => $grid.find(`[data-row="${y}"]`).text(sum(items.filter((i) => i.color === color && i.team === team))));
		this.grid_sizes.forEach((s, x) => $grid.find(`[data-col="${x}"]`).text(sum(items.filter((i) => i.size === s))));
		$grid.find("[data-all]").text(sum(items));

		const over = items
			.map((i) => ({ ...i, by: i.qty - this.data.rows.find((r) => r.color === i.color && r.team === i.team && r.size === i.size).left }))
			.filter((i) => i.by > 0);
		$grid.find(".cpd-over").text(over.length ? __("More than what is left: {0}", [over.map((i) => `${i.color} ${i.size} +${i.by}`).join(", ")]) : "");

		const need = {};
		items.forEach((i) =>
			this.data.fabrics
				.filter((f) => f.color === i.color && f.team === i.team && f.per_piece)
				.forEach((f) => {
					const key = JSON.stringify([f.fabric, f.fabric_color]);
					need[key] = need[key] || { ...f, required_qty: 0 };
					need[key].required_qty += f.per_piece * i.qty;
				})
		);
		const has_rates = this.data.fabrics.some((f) => f.per_piece);
		this.wrapper("fabric_list").html(items.length || !has_rates ? nexo_production.fabric_table(Object.values(need), this.data.stock) : "");
	}

	save() {
		if (!this.data) return frappe.msgprint(this.order ? __("Select the Style.") : __("Select the Customer Order."));
		const items = this.items();
		if (!items.length) return frappe.msgprint(__("Enter the quantity of at least one size."));
		this.call("save_plan", { plm: this.plm, items, cutting_plan: this.plan ? this.plan.doc.name : null }, true).then((r) => {
			this.dialog.hide();
			const done = () => {
				if (r.problem) frappe.msgprint({ title: __("Plan saved"), message: frappe.utils.escape_html(r.problem), indicator: "orange" });
				else frappe.show_alert({ message: __("Plan saved. {0} sent to the store.", [r.material_request]), indicator: "green" }, 7);
			};
			if (this.plan) this.plan.reload_doc().then(done);
			else frappe.set_route("Form", "Cutting Plan", r.name).then(done);
		});
	}

	bind() {
		const $body = this.dialog.$body;
		$body.on("click", "[data-plm]", (e) => {
			const plm = decodeURIComponent(e.currentTarget.dataset.plm);
			if (plm !== this.plm && !this.plan) this.load_style(plm);
		});
		$body.on("change", ".cpd-sizes input", (e) => {
			const size = decodeURIComponent(e.currentTarget.dataset.size);
			e.currentTarget.checked ? this.sizes.add(size) : this.sizes.delete(size);
			this.draw_grid();
		});
		$body.on("click", "[data-sizes]", (e) => {
			this.sizes = new Set(e.currentTarget.dataset.sizes === "all" ? this.data.rows.map((r) => r.size) : []);
			this.draw();
		});
		const cell = (el) => [cint(el.dataset.y), cint(el.dataset.x)];
		const set = (y, x, value) => {
			const [color, team] = this.lines[y];
			this.qty[this.key(color, team, this.grid_sizes[x])] = cint(value);
		};
		const input = (y, x) => $body.find(`.cpd-grid input[data-y="${y}"][data-x="${x}"]`);
		$body.on("input", ".cpd-grid input", (e) => {
			const digits = e.currentTarget.value.replace(/\D/g, "");
			if (digits !== e.currentTarget.value) e.currentTarget.value = digits;
			set(...cell(e.currentTarget), digits);
			this.totals();
		});
		$body.on("focus", ".cpd-grid input", (e) => e.currentTarget.select());
		$body.on("keydown", ".cpd-grid input", (e) => {
			const [y, x] = cell(e.currentTarget);
			const width = this.grid_sizes.length;
			const side = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
			const step = { ArrowDown: 1, ArrowUp: -1, Enter: 1 }[e.key];
			if (!side && !step) return;
			e.preventDefault();
			e.stopPropagation();
			if (side) {
				const next = y * width + x + side;
				if (next >= 0) input(Math.floor(next / width), next % width).trigger("focus");
			} else {
				const last = e.key === "Enter" && y === this.lines.length - 1;
				(last ? input(0, x + 1) : input(y + step, x)).trigger("focus");
			}
		});
	}
};

var CP_STYLE = `<style>
	.cutting-plan-dialog .cpd-styles { display: flex; flex-wrap: wrap; gap: 10px; }
	.cutting-plan-dialog .cpd-style { display: flex; align-items: center; gap: 10px; min-width: 180px; padding: 8px 14px 8px 8px; border: 1px solid var(--border-color); border-radius: 10px; background: var(--fg-color); color: var(--text-color); text-align: left; font-size: 13px; }
	.cutting-plan-dialog .cpd-style.on { border-color: var(--primary); box-shadow: inset 0 0 0 1px var(--primary); }
	.cutting-plan-dialog .cpd-style:disabled { opacity: .55; }
	.cutting-plan-dialog .cpd-style img, .cutting-plan-dialog .cpd-nophoto { width: 52px; height: 52px; flex-shrink: 0; object-fit: contain; border-radius: 6px; background: var(--subtle-fg); }
	.cutting-plan-dialog .cpd-style img { background: #fff; }
	.cutting-plan-dialog .cpd-links { margin-bottom: 8px; font-size: 12px; } .cutting-plan-dialog .cpd-links a { margin-right: 12px; }
	.cutting-plan-dialog .cpd-sizes { display: grid; grid-template-columns: repeat(auto-fill, minmax(130px, 1fr)); gap: 4px 12px; }
	.cutting-plan-dialog .cpd-sizes label { display: flex; align-items: center; margin: 0; padding: 3px 0; cursor: pointer; }
	.cutting-plan-dialog .cpd-grid { border-collapse: collapse; }
	.cutting-plan-dialog .cpd-grid th, .cutting-plan-dialog .cpd-grid td { border: 1px solid var(--border-color); padding: 4px 8px; text-align: right; white-space: nowrap; font-size: 13px; }
	.cutting-plan-dialog .cpd-grid th { background: var(--subtle-fg); font-weight: 500; }
	.cutting-plan-dialog .cpd-grid .cpd-name { text-align: left; min-width: 130px; } .cutting-plan-dialog .cpd-grid td.cpd-cell { padding: 0; }
	.cutting-plan-dialog .cpd-grid input { width: 68px; height: 32px; border: 0; padding: 0 8px; text-align: right; background: transparent; color: var(--text-color); }
	.cutting-plan-dialog .cpd-grid input:focus { outline: 2px solid var(--primary); outline-offset: -2px; }
	.cutting-plan-dialog .cpd-total { font-weight: 600; } .cutting-plan-dialog .cpd-over { margin-top: 8px; color: #b45309; font-size: 13px; }
</style>`;
