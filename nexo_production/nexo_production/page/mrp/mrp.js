frappe.pages["mrp"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("MRP"), single_column: true });
	wrapper.mrp = new MRP(page);
};

frappe.pages["mrp"].on_page_show = function (wrapper) {
	if (wrapper.mrp) wrapper.mrp.load_orders();
};

const MRP_METHOD = "nexo_production.nexo_production.page.mrp.mrp.";
const mrp_esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
const mrp_num = (v) => format_number(v || 0, null, flt(v) % 1 ? 2 : 0);
const mrp_date = (d) => (d ? frappe.datetime.str_to_user(d) : "-");

// Choose orders, see what their styles still need to buy, and drag the lines into a Purchase Order.
class MRP {
	constructor(page) {
		this.page = page;
		this.orders = [];
		this.chosen = new Set();
		this.lines = [];
		this.basket = []; // lines on the Purchase Order being made
		this.kind = "";
		this.make();
	}

	make() {
		const page = this.page;
		const reload = frappe.utils.debounce(() => this.load_orders(), 300);
		this.search = page.add_field({ fieldname: "search", fieldtype: "Data", label: __("Search PO / Customer"), change: reload });
		this.customer = page.add_field({ fieldname: "customer", fieldtype: "Link", options: "Customer", label: __("Customer"), change: reload });
		this.category = page.add_field({ fieldname: "category", fieldtype: "Select", label: __("Order Category"),
			options: ["", "Club", "Bulk"].map((v) => ({ value: v, label: v ? __(v) : __("All Categories") })), change: reload });
		this.ship_from = page.add_field({ fieldname: "ship_from", fieldtype: "Date", label: __("Ship From"), change: reload });
		this.ship_to = page.add_field({ fieldname: "ship_to", fieldtype: "Date", label: __("Ship To"), change: reload });
		page.set_secondary_action(__("Refresh"), () => this.load_orders());

		this.$body = $(`<div class="mrp">
			<style>${MRP_STYLE}</style>
			<div class="mrp-box">
				<div class="mrp-box-head"><b>${__("Orders")}</b><span class="mrp-count text-muted"></span></div>
				<div class="mrp-orders"></div>
			</div>
			<div class="mrp-split">
				<div class="mrp-box mrp-left">
					<div class="mrp-box-head">
						<b>${__("Raw Material to Buy")}</b>
						<div class="mrp-kinds"></div>
						<input type="text" class="form-control input-xs mrp-find" placeholder="${__("Search item")}">
					</div>
					<div class="mrp-lines"></div>
					<div class="mrp-left-foot">
						<button class="btn btn-default btn-xs mrp-add-checked">${__("Add Selected")} →</button>
						<span class="text-muted">${__("Drag a line to the Purchase Order, or click →")}</span>
					</div>
				</div>
				<div class="mrp-box mrp-right">
					<div class="mrp-box-head"><b>${__("Purchase Order")}</b></div>
					<div class="mrp-po-fields"></div>
					<div class="mrp-basket"></div>
					<div class="mrp-right-foot">
						<span class="mrp-total"></span>
						<button class="btn btn-primary btn-sm mrp-create">${__("Create Purchase Order")}</button>
					</div>
				</div>
			</div>
		</div>`).appendTo(page.main);

		this.supplier = frappe.ui.form.make_control({
			parent: this.$body.find(".mrp-po-fields"),
			df: { fieldname: "supplier", fieldtype: "Link", options: "Supplier", label: __("Supplier"), reqd: 1 },
			render_input: true,
		});
		this.schedule_date = frappe.ui.form.make_control({
			parent: this.$body.find(".mrp-po-fields"),
			df: { fieldname: "schedule_date", fieldtype: "Date", label: __("Required By"), default: frappe.datetime.add_days(frappe.datetime.get_today(), 7) },
			render_input: true,
		});
		this.schedule_date.set_value(frappe.datetime.add_days(frappe.datetime.get_today(), 7));
		this.bind();
	}

	bind() {
		const $b = this.$body;
		$b.on("change", ".mrp-order-check", (e) => {
			const name = decodeURIComponent($(e.currentTarget).data("name"));
			e.currentTarget.checked ? this.chosen.add(name) : this.chosen.delete(name);
			this.draw_orders();
			this.load_material();
		});
		$b.on("change", ".mrp-all-orders", (e) => {
			this.chosen = new Set(e.currentTarget.checked ? this.orders.map((o) => o.name) : []);
			this.draw_orders();
			this.load_material();
		});
		$b.on("click", ".mrp-kind", (e) => {
			this.kind = $(e.currentTarget).data("kind") || "";
			this.draw_lines();
		});
		$b.on("input", ".mrp-find", frappe.utils.debounce(() => this.draw_lines(), 200));
		$b.on("click", ".mrp-move", (e) => this.add([$(e.currentTarget).closest(".mrp-line").data("key")]));
		$b.on("click", ".mrp-add-checked", () => {
			const keys = $b.find(".mrp-line-check:checked").map((i, el) => $(el).closest(".mrp-line").data("key")).get();
			if (!keys.length) frappe.show_alert({ message: __("Tick the lines to add first."), indicator: "orange" });
			this.add(keys);
		});
		$b.on("change", ".mrp-check-all", (e) => $b.find(".mrp-line-check").prop("checked", e.currentTarget.checked));
		$b.on("click", ".mrp-remove", (e) => this.remove($(e.currentTarget).closest("tr").data("key")));
		$b.on("change", ".mrp-basket input", (e) => {
			const $i = $(e.currentTarget);
			const line = this.basket.find((l) => l.key === $i.closest("tr").data("key"));
			if (line) line[$i.data("field")] = flt($i.val());
			this.draw_total();
		});
		$b.on("click", ".mrp-create", () => this.create());

		// drag a line (or the ticked lines with it) from the left onto the Purchase Order
		$b.on("dragstart", ".mrp-line", (e) => {
			const key = $(e.currentTarget).data("key");
			const ticked = $b.find(".mrp-line-check:checked").map((i, el) => $(el).closest(".mrp-line").data("key")).get();
			e.originalEvent.dataTransfer.setData("text/plain", JSON.stringify(ticked.includes(key) ? ticked : [key]));
			e.originalEvent.dataTransfer.effectAllowed = "move";
		});
		const $drop = $b.find(".mrp-right");
		$drop.on("dragover", (e) => {
			e.preventDefault();
			$drop.addClass("mrp-over");
		});
		$drop.on("dragleave", (e) => {
			if (!$drop[0].contains(e.originalEvent.relatedTarget)) $drop.removeClass("mrp-over");
		});
		$drop.on("drop", (e) => {
			e.preventDefault();
			$drop.removeClass("mrp-over");
			try {
				this.add(JSON.parse(e.originalEvent.dataTransfer.getData("text/plain") || "[]"));
			} catch (err) {
				// not a line from this page
			}
		});
	}

	load_orders() {
		frappe
			.call(MRP_METHOD + "get_orders", {
				search: this.search.get_value(),
				customer: this.customer.get_value(),
				category: this.category.get_value(),
				ship_from: this.ship_from.get_value(),
				ship_to: this.ship_to.get_value(),
			})
			.then((r) => {
				this.orders = r.message || [];
				const names = new Set(this.orders.map((o) => o.name));
				// keep what is still on the list ticked
				this.chosen = new Set([...this.chosen].filter((n) => names.has(n)));
				this.draw_orders();
				this.load_material();
			});
	}

	draw_orders() {
		const all = this.orders.length && this.orders.every((o) => this.chosen.has(o.name));
		this.$body.find(".mrp-count").text(
			this.orders.length ? __("{0} of {1} chosen", [this.chosen.size, this.orders.length]) : ""
		);
		this.$body.find(".mrp-orders").html(
			this.orders.length
				? `<table class="mrp-table"><thead><tr>
					<th style="width:32px"><input type="checkbox" class="mrp-all-orders" ${all ? "checked" : ""}></th>
					<th>${__("Customer PO")}</th><th>${__("Customer")}</th><th>${__("Styles")}</th>
					<th>${__("Order Category")}</th><th>${__("Ship Date")}</th><th class="r">${__("Qty")}</th></tr></thead>
				<tbody>${this.orders
					.map(
						(o) => `<tr class="${this.chosen.has(o.name) ? "mrp-chosen" : ""}">
						<td><input type="checkbox" class="mrp-order-check" data-name="${encodeURIComponent(o.name)}" ${this.chosen.has(o.name) ? "checked" : ""}></td>
						<td><a href="/app/customer-order/${encodeURIComponent(o.name)}">${mrp_esc(o.customer_po_number || o.name)}</a></td>
						<td>${mrp_esc(o.customer_name || o.customer)}</td>
						<td class="text-muted">${mrp_esc(o.styles.join(", "))}</td>
						<td>${mrp_esc(o.order_category || "-")}</td>
						<td>${mrp_date(o.ship_date)}</td>
						<td class="r">${mrp_num(o.order_qty)}</td></tr>`
					)
					.join("")}</tbody></table>`
				: `<div class="mrp-empty">${__("No Confirmed or In Production orders with PLMs match these filters.")}</div>`
		);
	}

	load_material() {
		if (!this.chosen.size) {
			this.lines = [];
			this.draw_lines();
			return;
		}
		const ask = (this.asked = (this.asked || 0) + 1);
		this.$body.find(".mrp-lines").html(`<div class="mrp-empty">${__("Loading...")}</div>`);
		frappe.call(MRP_METHOD + "get_material", { orders: JSON.stringify([...this.chosen]) }).then((r) => {
			if (ask !== this.asked) return; // a newer choice is on its way
			this.lines = r.message || [];
			this.draw_lines();
		});
	}

	// lines of the chosen orders that are not on the Purchase Order yet
	left_lines() {
		const taken = new Set(this.basket.map((l) => l.key));
		const find = (this.$body.find(".mrp-find").val() || "").toLowerCase();
		return this.lines.filter(
			(l) =>
				!taken.has(l.key) &&
				this.chosen.has(l.customer_order) &&
				(!this.kind || l.kind === this.kind) &&
				(!find || `${l.item_code} ${l.item_name} ${l.po}`.toLowerCase().includes(find))
		);
	}

	draw_lines() {
		const kinds = [...new Set(this.lines.map((l) => l.kind))];
		this.$body.find(".mrp-kinds").html(
			kinds.length > 1
				? ["", ...kinds]
						.map((k) => `<button class="btn btn-xs mrp-kind ${k === this.kind ? "btn-primary" : "btn-default"}" data-kind="${mrp_esc(k)}">${k ? __(k) : __("All")}</button>`)
						.join("")
				: ""
		);
		const lines = this.left_lines();
		let empty = __("Tick one or more orders above.");
		if (this.chosen.size) empty = this.lines.length ? __("Everything is on the Purchase Order.") : __("Nothing to buy: stock and Purchase Orders already cover these orders.");
		this.$body.find(".mrp-lines").html(
			lines.length
				? `<table class="mrp-table"><thead><tr>
					<th style="width:32px"><input type="checkbox" class="mrp-check-all"></th>
					<th>${__("Item")}</th><th>${__("Customer PO")}</th><th class="r">${__("Required")}</th>
					<th class="r">${__("From Stock")}</th><th class="r">${__("On Order")}</th><th class="r">${__("To Order")}</th><th></th></tr></thead>
				<tbody>${lines
					.map(
						(l) => `<tr class="mrp-line" draggable="true" data-key="${mrp_esc(l.key)}">
						<td><input type="checkbox" class="mrp-line-check"></td>
						<td><div class="mrp-item">${mrp_esc(l.item_name)}</div><div class="mrp-sub">${mrp_esc(l.item_code)} · ${__(l.kind)}</div></td>
						<td class="nowrap"><div>${mrp_esc(l.po)}</div><div class="mrp-sub">${mrp_esc(l.styles.join(", "))}</div></td>
						<td class="r">${mrp_num(l.required)}</td>
						<td class="r">${mrp_num(l.from_stock)}</td>
						<td class="r">${mrp_num(l.on_order)}</td>
						<td class="r"><b>${mrp_num(l.to_order)}</b> <span class="mrp-sub">${mrp_esc(l.uom)}</span></td>
						<td><button class="btn btn-default btn-xs mrp-move" title="${__("Add to Purchase Order")}">→</button></td></tr>`
					)
					.join("")}</tbody></table>`
				: `<div class="mrp-empty">${empty}</div>`
		);
		this.draw_basket();
	}

	add(keys) {
		const lines = keys.map((k) => this.lines.find((l) => l.key === k)).filter((l) => l && !this.basket.some((b) => b.key === l.key));
		if (!lines.length) return;
		// the supplier these items were last bought from, if none is chosen yet
		if (!this.supplier.get_value()) {
			const hint = lines.find((l) => l.supplier);
			if (hint) this.supplier.set_value(hint.supplier);
		}
		lines.forEach((l) => this.basket.push({ ...l, qty: l.to_order }));
		this.draw_lines();
	}

	remove(key) {
		this.basket = this.basket.filter((l) => l.key !== key);
		this.draw_lines();
	}

	draw_basket() {
		this.$body.find(".mrp-basket").html(
			this.basket.length
				? `<table class="mrp-table"><thead><tr><th>${__("Item")}</th><th>${__("Customer PO")}</th>
					<th class="r">${__("Qty")}</th><th class="r">${__("Rate")}</th><th class="r">${__("Amount")}</th><th></th></tr></thead>
				<tbody>${this.basket
					.map(
						(l) => `<tr data-key="${mrp_esc(l.key)}">
						<td><div class="mrp-item">${mrp_esc(l.item_name)}</div><div class="mrp-sub">${mrp_esc(l.uom)}</div></td>
						<td class="nowrap">${mrp_esc(l.po)}</td>
						<td class="r"><input type="number" min="0" step="any" class="form-control input-xs" data-field="qty" value="${flt(l.qty)}"></td>
						<td class="r"><input type="number" min="0" step="any" class="form-control input-xs" data-field="rate" value="${flt(l.rate)}"></td>
						<td class="r mrp-amount">${format_currency(flt(l.qty) * flt(l.rate))}</td>
						<td><button class="btn btn-link btn-xs mrp-remove" title="${__("Back to the list")}">×</button></td></tr>`
					)
					.join("")}</tbody></table>`
				: `<div class="mrp-drop">${__("Drag items here")}</div>`
		);
		this.draw_total();
	}

	draw_total() {
		const total = this.basket.reduce((s, l) => s + flt(l.qty) * flt(l.rate), 0);
		this.$body.find(".mrp-basket tbody tr").each((i, tr) => {
			const l = this.basket.find((b) => b.key === $(tr).data("key"));
			if (l) $(tr).find(".mrp-amount").text(format_currency(flt(l.qty) * flt(l.rate)));
		});
		this.$body.find(".mrp-total").html(this.basket.length ? `${__("{0} items", [this.basket.length])} · <b>${format_currency(total)}</b>` : "");
		this.$body.find(".mrp-create").prop("disabled", !this.basket.length);
	}

	create() {
		const supplier = this.supplier.get_value();
		if (!supplier) {
			frappe.msgprint(__("Select the Supplier."));
			return;
		}
		frappe
			.call({
				method: MRP_METHOD + "create_purchase_order",
				args: {
					supplier,
					schedule_date: this.schedule_date.get_value(),
					lines: JSON.stringify(this.basket.map((l) => ({ customer_order: l.customer_order, item_code: l.item_code, qty: l.qty, rate: l.rate }))),
				},
				freeze: true,
				freeze_message: __("Creating Purchase Order..."),
			})
			.then((r) => {
				const po = r.message;
				frappe.show_alert({
					message: __("Purchase Order {0} created as draft.", [`<a href="/app/purchase-order/${encodeURIComponent(po)}">${mrp_esc(po)}</a>`]),
					indicator: "green",
				}, 10);
				this.basket = [];
				this.supplier.set_value("");
				// what is now on order drops off the list
				this.load_material();
			});
	}
}

const MRP_STYLE = `
.mrp { display: flex; flex-direction: column; gap: 14px; padding-bottom: 30px; }
.mrp-box { border: 1px solid var(--border-color); border-radius: 8px; background: var(--fg-color); overflow: hidden; }
.mrp-box-head { display: flex; align-items: center; gap: 10px; padding: 9px 12px; border-bottom: 1px solid var(--border-color); flex-wrap: wrap; }
.mrp-count { font-size: 12px; }
.mrp-orders { max-height: 260px; overflow: auto; }
.mrp-split { display: grid; grid-template-columns: minmax(0, 1.4fr) minmax(0, 1fr); gap: 14px; align-items: start; }
.mrp-lines { max-height: 560px; overflow: auto; }
.mrp-kinds { display: flex; gap: 4px; }
.mrp-find { margin-left: auto; max-width: 200px; }
.mrp-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.mrp-table th { position: sticky; top: 0; z-index: 1; background: #eef0f2; color: var(--text-muted); font-weight: 600; font-size: 11px;
	padding: 7px 10px; text-align: left; white-space: nowrap; border-bottom: 1px solid var(--border-color); }
[data-theme="dark"] .mrp-table th { background: var(--gray-800, #2a2a2a); }
.mrp-table td { padding: 6px 10px; border-bottom: 1px solid var(--border-color); vertical-align: middle; }
.mrp-table tbody tr:last-child td { border-bottom: 0; }
.mrp-table .r { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.mrp-table input.form-control { width: 72px; display: inline-block; text-align: right; }
.mrp-table .nowrap { white-space: nowrap; }
.mrp-basket .mrp-item { min-width: 140px; }
.mrp-chosen td { background: rgba(37, 99, 235, .05); }
.mrp-line { cursor: grab; }
.mrp-line:hover td { background: var(--subtle-fg, #fafafa); }
.mrp-item { font-weight: 500; }
.mrp-sub { font-size: 11px; color: var(--text-muted); }
.mrp-empty { padding: 24px; text-align: center; color: var(--text-muted); font-size: 12px; }
.mrp-left-foot, .mrp-right-foot { display: flex; align-items: center; gap: 10px; padding: 9px 12px; border-top: 1px solid var(--border-color); font-size: 12px; }
.mrp-right-foot { justify-content: space-between; }
.mrp-po-fields { display: grid; grid-template-columns: 1fr 1fr; gap: 0 12px; padding: 10px 12px 0; }
.mrp-basket { min-height: 160px; }
.mrp-drop { margin: 12px; padding: 40px 12px; border: 2px dashed var(--border-color); border-radius: 8px; text-align: center; color: var(--text-muted); }
.mrp-right.mrp-over { outline: 2px solid var(--primary, #2563eb); }
.mrp-right.mrp-over .mrp-drop { border-color: var(--primary, #2563eb); color: var(--primary, #2563eb); }
@media (max-width: 991px) { .mrp-split { grid-template-columns: 1fr; } }
`;
