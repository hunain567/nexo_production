// The Cutting Plan window: order, styles, sizes and quantities in one place, like Add Style in the Customer Order.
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
		this.picked = [];
		this.state = {};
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
				{ fieldtype: "Section Break", label: __("Styles") },
				{ fieldname: "style_list", fieldtype: "HTML" },
				{ fieldtype: "Section Break", label: __("Sizes to Cut") },
				{ fieldname: "plans", fieldtype: "HTML" },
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
		this.picked = [];
		this.state = {};
		if (!order) {
			this.dialog.set_title(__("Cutting Plan"));
			this.draw_styles();
			return this.draw();
		}
		this.draw_styles();
		this.draw();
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
			this.pick(start ? [start.plm] : []);
		});
	}

	// The styles being planned. Their sizes are read the first time, and what was typed stays when one is taken out.
	pick(plms) {
		this.picked = plms;
		this.draw_styles();
		this.draw();
		plms.filter((plm) => !this.state[plm]).forEach((plm) => {
			const own = (this.state[plm] = { data: null, qty: {}, sizes: new Set() });
			this.call("get_plan_data", { plm, cutting_plan: this.plan ? this.plan.doc.name : null }).then((data) => {
				if (this.state[plm] !== own) return;
				own.data = data;
				// a new plan starts with everything that is left; editing starts with the plan's own pieces
				const start = this.plan ? (this.plan.doc.items || []).map((r) => ({ ...r, left: cint(r.qty) })) : data.rows;
				start.forEach((r) => {
					own.qty[this.key(r.color, r.team, r.size)] = r.left;
					if (r.left) own.sizes.add(r.size);
				});
				this.draw();
			});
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
		const list = this.plan ? this.styles.filter((s) => this.picked.includes(s.plm)) : this.styles;
		if (!list.length) {
			this.wrapper("style_list").html(`<div class="text-muted">${this.order ? __("Loading...") : __("Select the Customer Order.")}</div>`);
			return;
		}
		const several = !this.plan && list.filter((s) => s.plm).length > 1;
		this.wrapper("style_list").html(
			`${several ? `<div class="cpd-links"><a data-styles="all">${__("Select All")}</a><a data-styles="none">${__("Clear")}</a></div>` : ""}
			<div class="cpd-styles">${list
				.map((s) => {
					const on = s.plm && this.picked.includes(s.plm);
					const note = !s.plm ? __("Make the PLM first") : s.left ? __("{0} pcs left", [s.left]) : __("All planned");
					return `<button type="button" class="cpd-style ${on ? "on" : ""}" ${s.plm ? `data-plm="${encodeURIComponent(s.plm)}" aria-pressed="${on}"` : "disabled"} title="${esc(s.style_name || "")}">
						${s.plm && !this.plan ? `<input type="checkbox" tabindex="-1" style="pointer-events:none;margin:0;flex-shrink:0" ${on ? "checked" : ""}>` : ""}
						${s.image ? `<img src="${esc(s.image)}" alt="">` : `<span class="cpd-nophoto"></span>`}
						<span class="cpd-text"><b>${esc(s.style)}</b><br><span class="text-muted">${esc(s.style_name || "")}</span><br><span class="${s.plm && !s.left ? "cpd-done" : "text-muted"}">${note}</span></span></button>`;
				})
				.join("")}</div>`
		);
	}

	draw() {
		this.wrapper("plans").html(
			this.picked.length
				? this.picked.map((plm, i) => `<div class="cpd-plan" data-plan="${i}"></div>`).join("")
				: `<div class="text-muted">${this.order ? __("Select one or more styles.") : ""}</div>`
		);
		this.picked.forEach((plm) => this.draw_plan(plm));
		this.totals();
	}

	$plan(plm) {
		return this.wrapper("plans").find(`[data-plan="${this.picked.indexOf(plm)}"]`);
	}

	draw_plan(plm) {
		const esc = frappe.utils.escape_html;
		const own = this.state[plm];
		const style = this.styles.find((s) => s.plm === plm) || {};
		const head = `<div class="cpd-head"><b>${esc(style.style || "")}</b> <span class="text-muted">${esc(style.style_name || "")}</span></div>`;
		if (!own || !own.data) return this.$plan(plm).html(`${head}<div class="text-muted">${__("Loading...")}</div>`);
		const sizes = [...new Set(own.data.rows.map((r) => r.size))];
		const of = (size) => own.data.rows.filter((r) => r.size === size);
		const left = (size) => of(size).reduce((t, r) => t + r.left, 0);
		const note = (size) => (left(size) ? __("{0} left", [left(size)]) : of(size).every((r) => r.cut >= r.order) ? __("cut") : __("planned"));
		const plans = own.data.plans || [];
		this.$plan(plm).html(
			`${head}
			${plans.length ? `<div class="cpd-plans">${__("Already in")}: ${plans.map((n) => `<a href="/app/cutting-plan/${encodeURIComponent(n)}" target="_blank" rel="noopener">${esc(n)}</a>`).join(", ")}</div>` : ""}
			<div class="cpd-links"><a data-sizes="all">${__("Select All Sizes")}</a><a data-sizes="none">${__("Clear")}</a></div>
			<div class="cpd-sizes">${sizes
				.map((s) => `<label><input type="checkbox" data-size="${encodeURIComponent(s)}" ${own.sizes.has(s) ? "checked" : ""}>${esc(s)}<span class="text-muted">&nbsp;(${note(s)})</span></label>`)
				.join("")}</div>
			<div class="cpd-qty"></div>`
		);
		this.draw_grid(plm);
	}

	grid_of(plm) {
		const own = this.state[plm];
		if (!own || !own.data) return { sizes: [], lines: [] };
		return {
			sizes: [...new Set(own.data.rows.map((r) => r.size))].filter((s) => own.sizes.has(s)),
			lines: [...new Set(own.data.rows.map((r) => JSON.stringify([r.color, r.team])))].map((l) => JSON.parse(l)),
		};
	}

	row_of(plm, color, team, size) {
		return this.state[plm].data.rows.find((r) => r.color === color && r.team === team && r.size === size);
	}

	draw_grid(plm) {
		const esc = frappe.utils.escape_html;
		const own = this.state[plm];
		const { sizes, lines } = this.grid_of(plm);
		const $qty = this.$plan(plm).find(".cpd-qty");
		if (!sizes.length) return $qty.html(`<div class="text-muted">${__("Select the sizes to cut.")}</div>`);
		$qty.html(`<div style="overflow-x:auto"><table class="cpd-grid"><thead><tr><th class="cpd-name">${__("Color")}</th>${sizes.map((s) => `<th>${esc(s)}</th>`).join("")}<th>${__("Total")}</th></tr></thead>
			<tbody>${lines
				.map(([color, team], y) => `<tr><td class="cpd-name">${[color, team].filter(Boolean).map(esc).join(" · ")}</td>${sizes
					.map((s, x) => {
						const r = this.row_of(plm, color, team, s);
						return r
							? `<td class="cpd-cell"><input type="text" inputmode="numeric" autocomplete="off" data-y="${y}" data-x="${x}" value="${own.qty[this.key(color, team, s)] || ""}" title="${__("Order {0}, cut {1}, in other plans {2}, left {3}", [r.order, r.cut, r.planned, r.left])}" aria-label="${esc([color, team, s].filter(Boolean).join(" "))}"></td>`
							: `<td class="text-muted">-</td>`;
					})
					.join("")}<td class="cpd-total" data-row="${y}"></td></tr>`)
				.join("")}</tbody>
			<tfoot><tr><td class="cpd-name cpd-total">${__("Total")}</td>${sizes.map((s, x) => `<td class="cpd-total" data-col="${x}"></td>`).join("")}<td class="cpd-total" data-all></td></tr></tfoot></table></div>
			<div class="cpd-over"></div>`);
	}

	// the pieces entered for a style, of its ticked sizes
	items(plm) {
		const own = this.state[plm];
		const { sizes, lines } = this.grid_of(plm);
		const out = [];
		lines.forEach(([color, team]) =>
			sizes.forEach((size) => {
				const qty = cint(own.qty[this.key(color, team, size)]);
				if (qty && this.row_of(plm, color, team, size)) out.push({ color, team, size, qty });
			})
		);
		return out;
	}

	totals() {
		const sum = (list) => list.reduce((t, i) => t + i.qty, 0) || "";
		const need = {}, stock = {};
		let pieces = 0, rates = true;
		this.picked.forEach((plm) => {
			const own = this.state[plm];
			if (!own || !own.data) return;
			const items = this.items(plm);
			const { sizes, lines } = this.grid_of(plm);
			const $plan = this.$plan(plm);
			lines.forEach(([color, team], y) => $plan.find(`[data-row="${y}"]`).text(sum(items.filter((i) => i.color === color && i.team === team))));
			sizes.forEach((s, x) => $plan.find(`[data-col="${x}"]`).text(sum(items.filter((i) => i.size === s))));
			$plan.find("[data-all]").text(sum(items));
			const over = items.map((i) => ({ ...i, by: i.qty - this.row_of(plm, i.color, i.team, i.size).left })).filter((i) => i.by > 0);
			$plan.find(".cpd-over").text(over.length ? __("More than what is left: {0}", [over.map((i) => `${i.color} ${i.size} +${i.by}`).join(", ")]) : "");

			pieces += cint(sum(items));
			Object.assign(stock, own.data.stock);
			if (!own.data.fabrics.some((f) => f.per_piece)) rates = false;
			items.forEach((i) =>
				own.data.fabrics
					.filter((f) => f.color === i.color && f.team === i.team && f.per_piece)
					.forEach((f) => {
						const key = JSON.stringify([f.fabric, f.fabric_color]);
						need[key] = need[key] || { ...f, required_qty: 0 };
						need[key].required_qty += f.per_piece * i.qty;
					})
			);
		});
		const fabrics = Object.values(need).sort((a, b) => a.fabric.localeCompare(b.fabric));
		this.wrapper("fabric_list").html(pieces || !rates ? nexo_production.fabric_table(fabrics, stock) : "");
	}

	save() {
		if (!this.picked.length) return frappe.msgprint(this.order ? __("Select one or more styles.") : __("Select the Customer Order."));
		const plans = this.picked.map((plm) => ({ plm, items: this.items(plm) }));
		const empty = plans.filter((p) => !p.items.length).map((p) => (this.styles.find((s) => s.plm === p.plm) || {}).style || p.plm);
		if (empty.length) return frappe.msgprint(__("Enter the quantity of at least one size, or take out: {0}", [frappe.utils.escape_html(empty.join(", "))]));
		this.call("save_plans", { plans, cutting_plan: this.plan ? this.plan.doc.name : null }, true).then((saved) => {
			const order = this.order;
			this.dialog.hide();
			const done = () => {
				const problems = saved.filter((r) => r.problem);
				if (problems.length) {
					const list = problems.map((r) => `<li><b>${frappe.utils.escape_html(r.style)}</b>: ${frappe.utils.escape_html(r.problem)}</li>`).join("");
					frappe.msgprint({ title: __("Plan saved"), message: `<ul>${list}</ul>`, indicator: "orange" });
				} else {
					frappe.show_alert({ message: __("Plan saved. {0} sent to the store.", [saved.map((r) => r.material_request).join(", ")]), indicator: "green" }, 7);
				}
			};
			if (this.plan) this.plan.reload_doc().then(done);
			else if (saved.length === 1) frappe.set_route("Form", "Cutting Plan", saved[0].name).then(done);
			else frappe.set_route("List", "Cutting Plan", { customer_order: order }).then(done);
		});
	}

	bind() {
		const $body = this.dialog.$body;
		const plm_of = (el) => this.picked[cint($(el).closest(".cpd-plan").attr("data-plan"))];
		$body.on("click", "[data-plm]", (e) => {
			if (this.plan) return;
			const plm = decodeURIComponent(e.currentTarget.dataset.plm);
			this.pick(this.picked.includes(plm) ? this.picked.filter((p) => p !== plm) : [...this.picked, plm]);
		});
		$body.on("click", "[data-styles]", (e) => {
			const ready = this.styles.filter((s) => s.plm);
			// a style with nothing left has nothing to plan
			const left = ready.filter((s) => s.left);
			this.pick(e.currentTarget.dataset.styles === "all" ? (left.length ? left : ready).map((s) => s.plm) : []);
		});
		$body.on("change", ".cpd-sizes input", (e) => {
			const plm = plm_of(e.currentTarget);
			const size = decodeURIComponent(e.currentTarget.dataset.size);
			e.currentTarget.checked ? this.state[plm].sizes.add(size) : this.state[plm].sizes.delete(size);
			this.draw_grid(plm);
			this.totals();
		});
		$body.on("click", "[data-sizes]", (e) => {
			const plm = plm_of(e.currentTarget);
			const own = this.state[plm];
			own.sizes = new Set(e.currentTarget.dataset.sizes === "all" ? own.data.rows.map((r) => r.size) : []);
			this.draw_plan(plm);
			this.totals();
		});
		const input = ($plan, y, x) => $plan.find(`.cpd-grid input[data-y="${y}"][data-x="${x}"]`);
		$body.on("input", ".cpd-grid input", (e) => {
			const el = e.currentTarget;
			const digits = el.value.replace(/\D/g, "");
			if (digits !== el.value) el.value = digits;
			const plm = plm_of(el);
			const { sizes, lines } = this.grid_of(plm);
			const [color, team] = lines[cint(el.dataset.y)];
			this.state[plm].qty[this.key(color, team, sizes[cint(el.dataset.x)])] = cint(digits);
			this.totals();
		});
		$body.on("focus", ".cpd-grid input", (e) => e.currentTarget.select());
		$body.on("keydown", ".cpd-grid input", (e) => {
			const side = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
			const step = { ArrowDown: 1, ArrowUp: -1, Enter: 1 }[e.key];
			if (!side && !step) return;
			e.preventDefault();
			e.stopPropagation();
			const $plan = $(e.currentTarget).closest(".cpd-plan");
			const { sizes, lines } = this.grid_of(plm_of(e.currentTarget));
			const [y, x] = [cint(e.currentTarget.dataset.y), cint(e.currentTarget.dataset.x)];
			if (side) {
				const next = y * sizes.length + x + side;
				if (next >= 0) input($plan, Math.floor(next / sizes.length), next % sizes.length).trigger("focus");
			} else {
				const last = e.key === "Enter" && y === lines.length - 1;
				(last ? input($plan, 0, x + 1) : input($plan, y + step, x)).trigger("focus");
			}
		});
	}
};

var CP_STYLE = `<style>
	.cutting-plan-dialog .cpd-styles { display: flex; flex-wrap: wrap; gap: 10px; }
	.cutting-plan-dialog .cpd-style { max-width: 340px; display: flex; align-items: center; gap: 10px; min-width: 180px; padding: 8px 14px 8px 8px; border: 1px solid var(--border-color); border-radius: 10px; background: var(--fg-color); color: var(--text-color); text-align: left; font-size: 13px; }
	.cutting-plan-dialog .cpd-style.on { border-color: var(--primary); box-shadow: inset 0 0 0 1px var(--primary); }
	.cutting-plan-dialog .cpd-style:disabled { opacity: .55; }
	.cutting-plan-dialog .cpd-style img, .cutting-plan-dialog .cpd-nophoto { width: 52px; height: 52px; flex-shrink: 0; object-fit: contain; border-radius: 6px; background: var(--subtle-fg); }
	.cutting-plan-dialog .cpd-style img { background: #fff; }
	.cutting-plan-dialog .cpd-text { min-width: 0; overflow: hidden; } .cutting-plan-dialog .cpd-text span { display: inline-block; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; vertical-align: bottom; }
	.cutting-plan-dialog .cpd-done { color: #16a34a; font-weight: 600; }
	.cutting-plan-dialog .cpd-plan { padding: 12px 0 18px; } .cutting-plan-dialog .cpd-plan + .cpd-plan { border-top: 1px solid var(--border-color); }
	.cutting-plan-dialog .cpd-head { font-size: 15px; margin-bottom: 8px; } .cutting-plan-dialog .cpd-plans { margin-bottom: 8px; font-size: 13px; } .cutting-plan-dialog .cpd-qty { margin-top: 10px; }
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
