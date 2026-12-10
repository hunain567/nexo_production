frappe.pages["order-status"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Order Status"), single_column: true });
	wrapper.order_status = new OrderStatus(page);
};

frappe.pages["order-status"].on_page_show = function (wrapper) {
	if (wrapper.order_status) wrapper.order_status.load();
};

// The boxes on top; each one filters the list.
const OS_GROUPS = [
	{ key: "all", label: "Open Orders", color: "var(--text-color)", has: (o) => o.group !== "shipped" },
	{ key: "not_started", label: "Not Started", color: "#6b7280", has: (o) => o.group === "not_started" },
	{ key: "production", label: "In Production", color: "#2563eb", has: (o) => o.group === "production" },
	{ key: "ready", label: "Ready to Ship", color: "#16a34a", has: (o) => o.group === "ready" },
	{ key: "late", label: "Late", color: "#dc2626", has: (o) => o.late },
];

class OrderStatus {
	constructor(page) {
		this.page = page;
		this.group = "all";
		this.open = new Set();
		this.orders = [];
		this.search = page.add_field({ fieldname: "search", fieldtype: "Data", label: __("Search PO / Style"), change: () => this.draw() });
		this.search.$input.on("input", frappe.utils.debounce(() => this.draw(), 200));
		this.customer = page.add_field({ fieldname: "customer", fieldtype: "Select", label: __("Customer"), options: [""], change: () => this.draw() });
		this.shipped = page.add_field({ fieldname: "shipped", fieldtype: "Check", label: __("Show Shipped"), change: () => this.load() });
		page.set_primary_action(__("Refresh"), () => this.load(), "refresh");
		this.$body = $(`<div class="order-status">${OS_STYLE}<div class="os-boxes"></div><div class="os-list"></div></div>`).appendTo(page.main);
		this.bind();
	}

	load() {
		const ask = (this.ask = {});
		return frappe
			.call({
				method: "nexo_production.nexo_production.page.order_status.order_status.get_data",
				args: { shipped: this.shipped.get_value() ? 1 : 0 },
				freeze: !this.orders.length,
			})
			.then((r) => {
				if (ask !== this.ask) return;
				this.orders = r.message.orders;
				const customers = [...new Set(this.orders.map((o) => o.customer))].sort();
				const chosen = this.customer.get_value();
				this.customer.df.options = ["", ...customers].map((c) => ({ value: c, label: c || __("All Customers") }));
				this.customer.refresh();
				this.customer.$input.val(customers.includes(chosen) ? chosen : "");
				this.draw();
			});
	}

	bind() {
		this.$body.on("click", "[data-group]", (e) => {
			this.group = $(e.currentTarget).attr("data-group");
			this.draw();
		});
		this.$body.on("click", "[data-toggle]", (e) => {
			const name = $(e.currentTarget).attr("data-toggle");
			this.open.has(name) ? this.open.delete(name) : this.open.add(name);
			this.draw();
		});
	}

	draw() {
		const text = (this.search.$input.val() || "").trim().toLowerCase();
		const customer = this.customer.$input.val() || "";
		const found = this.orders.filter(
			(o) =>
				(!customer || o.customer === customer) &&
				(!text ||
					[o.po, o.name, o.customer, ...o.styles.flatMap((s) => [s.style, s.style_name])].some((v) =>
						(v || "").toLowerCase().includes(text)
					))
		);
		this.$body.find(".os-boxes").html(
			OS_GROUPS.map(
				(g) => `<button type="button" class="os-box ${g.key === this.group ? "on" : ""}" data-group="${g.key}" aria-pressed="${g.key === this.group}">
					<span class="os-count" style="color:${g.color}">${found.filter(g.has).length}</span><span>${__(g.label)}</span></button>`
			).join("")
		);
		const group = OS_GROUPS.find((g) => g.key === this.group);
		// shipped orders come below the open ones when asked for
		const list = found.filter((o) => group.has(o) || (this.group === "all" && o.group === "shipped"));
		this.$body.find(".os-list").html(
			list.length ? list.map((o) => this.card(o)).join("") : `<div class="os-empty text-muted">${__("No orders here.")}</div>`
		);
	}

	card(o) {
		const esc = os_esc;
		const open = this.open.has(o.name);
		const photos = o.styles.filter((s) => s.image).slice(0, 2);
		const more = o.styles.length > 1 ? `${o.styles.length} ${__("styles")}` : esc((o.styles[0] || {}).style);
		return `<div class="os-card ${o.late ? "late" : ""}">
			<div class="os-top">
				<div class="os-photos">${photos.length ? photos.map((s) => os_photo(s.image, 52)).join("") : `<div class="os-nophoto"></div>`}</div>
				<div class="os-who">
					<a class="os-po" href="/app/customer-order/${encodeURIComponent(o.name)}">${esc(o.po || o.name)}</a>
					<div class="text-muted">${esc(o.customer)} · ${more}</div>
				</div>
				<div class="os-cell"><label>${__("Qty")}</label><b>${os_num(o.qty)}</b></div>
				<div class="os-cell os-ship"><label>${__("Ship Date")}</label><b>${o.ship_date ? frappe.datetime.str_to_user(o.ship_date) : "-"}</b>${os_days(o)}</div>
				<div class="os-cell os-now"><label>${__("Now")}</label><span class="os-badge ${o.group}">${esc(o.now)}</span></div>
				<div class="os-cell os-done"><label>${__("Production")}</label>
					<div class="os-bar"><div style="width:${o.pct}%"></div></div><b>${o.pct}%</b></div>
			</div>
			<div class="os-steps">${o.steps.map((s) => os_step(s)).join("")}</div>
			<button type="button" class="os-toggle" data-toggle="${esc(o.name)}" aria-expanded="${open}">${open ? __("Hide Styles") : __("Show Styles")} (${o.styles.length}) ${frappe.utils.icon(open ? "up-line" : "down", "xs")}</button>
			${open ? `<div class="os-styles">${o.styles.map((s) => this.style(s)).join("")}</div>` : ""}
		</div>`;
	}

	style(s) {
		const waiting = s.operations.filter((op) => op.waiting).map((op) => [__("At {0}", [op.operation]), op.waiting]);
		const where = [[__("Not cut"), s.not_cut], ...waiting, [__("Finished"), s.finished]].filter(([, n]) => n);
		const steps = s.operations.map((op) =>
			os_step({
				label: op.operation,
				kind: "operation",
				state: op.pct >= 100 ? "done" : op.done || op.pct ? "now" : "todo",
				note: op.stage === "fabric" ? `${op.pct}%` : `${os_num(op.done)} / ${os_num(op.of)}`,
				date: op.pct >= 100 ? op.last_on : op.first_on,
				outsourced: op.type === "Outsourced",
			})
		);
		return `<div class="os-style">
			<div class="os-style-name">${s.image ? os_photo(s.image, 44) : ""}
				<div><a href="/app/style/${encodeURIComponent(s.style)}"><b>${os_esc(s.style)}</b></a>
				<div class="text-muted">${os_esc(s.style_name)} ${os_num(s.qty)} ${__("pcs")}</div>
				${s.plm ? `<a class="small" href="/app/plm/${encodeURIComponent(s.plm)}">${__("Open PLM")}</a>` : `<span class="small text-muted">${__("No PLM yet")}</span>`}</div></div>
			<div style="min-width:0;flex:1">
				<div class="os-steps">${steps.join("") || `<span class="text-muted">${__("No operations yet.")}</span>`}</div>
				${where.length ? `<div class="os-where">${where.map(([label, n]) => `<span>${os_esc(label)} <b>${os_num(n)}</b></span>`).join("")}</div>` : ""}
			</div>
		</div>`;
	}
}

const os_esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
const os_num = (n) => format_number(n || 0, null, 0);
const os_photo = (url, px) =>
	`<img src="${os_esc(url)}" alt="" loading="lazy" style="width:${px}px;height:${px}px">`;

function os_days(o) {
	if (o.days_left == null || o.group === "shipped") return "";
	if (o.late) return `<span class="os-days bad">${__("{0} days late", [-o.days_left])}</span>`;
	if (o.days_left === 0) return `<span class="os-days warn">${__("Today")}</span>`;
	return `<span class="os-days ${o.days_left <= 7 ? "warn" : ""}">${__("{0} days left", [o.days_left])}</span>`;
}

function os_step(s) {
	const mark = { done: "✓", now: "●", skip: "–", todo: "" }[s.state];
	const meaning = { done: __("Done"), now: __("Now"), skip: __("Not made"), todo: __("Pending") }[s.state];
	const date = s.date ? moment(s.date).format("DD MMM") : "";
	const note = s.state === "done" ? date : s.state === "skip" ? meaning : s.note || (s.state === "now" ? meaning : "");
	return `<div class="os-step ${s.state} ${s.kind}" title="${os_esc([s.label, meaning, s.note, date, s.outsourced ? __("Outsourced") : ""].filter(Boolean).join(" · "))}">
		<div class="os-dot">${mark}</div><div class="os-label">${os_esc(s.label)}</div><div class="os-note">${os_esc(note)}</div></div>`;
}

const OS_STYLE = `<style>
.order-status { padding: 12px 0 40px; }
.os-boxes { display: grid; grid-template-columns: repeat(5, 1fr); gap: 12px; margin-bottom: 16px; }
.os-box { display: flex; align-items: center; gap: 12px; padding: 12px 16px; border: 1px solid var(--border-color); border-radius: 10px; background: var(--card-bg, var(--fg-color)); color: var(--text-color); text-align: left; font-size: 14px; }
.os-box.on { border-color: var(--primary); box-shadow: inset 0 0 0 1px var(--primary); }
.os-count { font-size: 26px; font-weight: 700; line-height: 1.1; }
.os-card { border: 1px solid var(--border-color); border-radius: 12px; background: var(--card-bg, var(--fg-color)); padding: 16px 18px 10px; margin-bottom: 14px; }
.os-card.late { border-left: 4px solid #dc2626; }
.os-top { display: grid; grid-template-columns: auto minmax(150px, 1.4fr) 70px 150px minmax(150px, 1.2fr) 160px; gap: 18px; align-items: center; }
.os-photos { display: flex; gap: 6px; min-width: 52px; }
.order-status img { flex-shrink: 0; object-fit: contain; background: #fff; border: 1px solid var(--border-color); border-radius: 8px; }
.os-nophoto { width: 52px; height: 52px; border-radius: 8px; background: var(--subtle-fg, rgba(0,0,0,.04)); }
.os-who { min-width: 0; } .os-po { font-size: 18px; font-weight: 700; color: var(--text-color); overflow-wrap: anywhere; }
.os-cell label { display: block; margin: 0 0 2px; font-size: 12px; font-weight: 400; color: var(--text-muted); }
.os-cell b { font-size: 15px; }
.os-days { display: block; font-size: 12px; color: var(--text-muted); } .os-days.warn { color: #b45309; font-weight: 600; } .os-days.bad { color: #dc2626; font-weight: 600; }
.os-badge { display: inline-block; padding: 4px 12px; border-radius: 14px; font-size: 14px; font-weight: 600; background: #f3f4f6; color: #374151; }
.os-badge.production { background: #dbeafe; color: #1d4ed8; } .os-badge.ready, .os-badge.shipped { background: #dcfce7; color: #15803d; }
.os-done .os-bar { display: inline-block; vertical-align: middle; width: 100px; height: 8px; margin-right: 8px; border-radius: 4px; background: var(--gray-200, #e5e7eb); overflow: hidden; }
.os-bar > div { height: 100%; background: #16a34a; }
.os-steps { display: flex; overflow-x: auto; padding: 16px 0 6px; }
.os-step { position: relative; flex: 1 0 84px; text-align: center; padding: 0 4px; }
.os-step::before { content: ""; position: absolute; top: 11px; left: -50%; width: 100%; height: 3px; background: var(--gray-200, #e5e7eb); }
.os-step:first-child::before { display: none; }
.os-step.done::before, .os-step.now::before { background: #16a34a; }
.os-dot { position: relative; z-index: 1; width: 25px; height: 25px; line-height: 21px; margin: 0 auto 6px; border-radius: 50%; border: 2px solid var(--gray-300, #d1d5db); background: var(--card-bg, #fff); font-size: 13px; font-weight: 700; color: var(--text-muted); }
.os-step.done .os-dot { background: #16a34a; border-color: #16a34a; color: #fff; }
.os-step.now .os-dot { background: #2563eb; border-color: #2563eb; color: #fff; box-shadow: 0 0 0 4px rgba(37, 99, 235, .18); }
.os-step.skip .os-dot { border-style: dashed; }
.os-label { font-size: 13px; line-height: 1.25; color: var(--text-muted); }
.os-step.done .os-label { color: var(--text-color); } .os-step.now .os-label { color: #2563eb; font-weight: 700; }
.os-note { font-size: 12px; min-height: 18px; color: var(--text-muted); } .os-step.now .os-note { color: var(--text-color); font-weight: 600; }
.os-toggle { border: 0; background: none; padding: 6px 0; font-size: 13px; color: var(--text-muted); }
.os-styles { border-top: 1px solid var(--border-color); margin-top: 4px; }
.os-style { display: flex; gap: 18px; padding: 12px 0; align-items: flex-start; } .os-style + .os-style { border-top: 1px solid var(--border-color); }
.os-style-name { display: flex; gap: 10px; width: 210px; flex-shrink: 0; overflow-wrap: anywhere; }
.os-where { display: flex; flex-wrap: wrap; gap: 6px 10px; margin-top: 6px; font-size: 13px; } .os-where span { padding: 2px 10px; border-radius: 10px; background: var(--subtle-fg, rgba(0,0,0,.04)); }
.os-empty { text-align: center; padding: 50px 0; font-size: 15px; }
[data-theme="dark"] .os-badge { background: #374151; color: #e5e7eb; } [data-theme="dark"] .os-badge.production { background: #1e3a8a; color: #bfdbfe; } [data-theme="dark"] .os-badge.ready, [data-theme="dark"] .os-badge.shipped { background: #14532d; color: #bbf7d0; }
[data-theme="dark"] .os-step.now .os-label { color: #60a5fa; }
@media (max-width: 1000px) { .os-top { grid-template-columns: auto 1fr 1fr; gap: 12px; } .os-boxes { grid-template-columns: repeat(2, 1fr); } }
@media (max-width: 640px) { .os-style { flex-direction: column; } }
</style>`;
