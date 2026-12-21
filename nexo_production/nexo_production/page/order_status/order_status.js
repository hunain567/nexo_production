frappe.pages["order-status"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Orders"), single_column: true });
	wrapper.order_status = new OrderStatus(page);
};

frappe.pages["order-status"].on_page_show = function (wrapper) {
	if (wrapper.order_status) wrapper.order_status.load();
};

const OS_METHOD = "nexo_production.nexo_production.page.order_status.order_status.";
const OS_PAGE_LENGTHS = [20, 100, 500, 2500];

// A style that has its PLM opens the PLM; one without shows as plain text.
function os_style_link(style, plm) {
	if (!plm) return `<span class="os-style-code" title="${__("No PLM yet")}">${os_esc(style)}</span>`;
	return `<a class="os-style-code os-plm-link" href="/app/plm/${encodeURIComponent(plm)}" title="${os_esc(__("Open PLM {0}", [plm]))}">${os_esc(style)}</a>`;
}

// A setting of this page kept in the browser (read with one argument, saved with two).
function os_stored(key, value) {
	try {
		if (value === undefined) return localStorage.getItem("order_status_" + key);
		localStorage.setItem("order_status_" + key, value);
	} catch (e) {
		return null;
	}
}

// The counts on top; each one is a quick filter.
const OS_COUNTS = [
	{ key: "all", label: "Open Orders", set: { status: "", schedule: "" } },
	{ key: "urgent", label: "Urgent", set: { status: "urgent", schedule: "" }, tone: "bad" },
	{ key: "draft", label: "Draft", set: { status: "draft", schedule: "" } },
	{ key: "not_started", label: "Not Started", set: { status: "not_started", schedule: "" } },
	{ key: "production", label: "In Production", set: { status: "production", schedule: "" } },
	{ key: "ready", label: "Ready to Ship", set: { status: "ready", schedule: "" } },
	{ key: "risk", label: "At Risk", set: { status: "", schedule: "risk" }, tone: "warn" },
	{ key: "late", label: "Late", set: { status: "", schedule: "late" }, tone: "bad" },
	{ key: "shipped", label: "Shipped", set: { status: "shipped", schedule: "" }, shipped: true },
];

class OrderStatus {
	constructor(page) {
		this.page = page;
		this.orders = [];
		// orders per page, as in a doctype list; kept for the next visit
		this.page_length = OS_PAGE_LENGTHS.includes(cint(os_stored("page_length"))) ? cint(os_stored("page_length")) : 20;
		this.open = new Set();
		this.can_write = frappe.model.can_write("Customer Order");
		const reload = () => this.load();
		this.search = page.add_field({ fieldname: "search", fieldtype: "Data", label: __("Search PO / Style"), change: reload });
		this.search.$input.on("input", frappe.utils.debounce(reload, 300));
		this.customer = page.add_field({ fieldname: "customer", fieldtype: "Link", options: "Customer", label: __("Customer"), change: reload });
		this.status = page.add_field({
			fieldname: "status", fieldtype: "Select", label: __("Status"), change: reload,
			options: [
				{ value: "", label: __("All Open") },
				{ value: "urgent", label: __("Urgent") },
				{ value: "draft", label: __("Draft") },
				{ value: "not_started", label: __("Not Started") },
				{ value: "production", label: __("In Production") },
				{ value: "ready", label: __("Ready to Ship") },
				{ value: "shipped", label: __("Shipped") },
			],
		});
		this.schedule = page.add_field({
			fieldname: "schedule", fieldtype: "Select", label: __("Schedule"), change: reload,
			options: [
				{ value: "", label: __("All Schedules") },
				{ value: "late", label: __("Late") },
				{ value: "risk", label: __("At Risk") },
				{ value: "ontime", label: __("On Time") },
				{ value: "none", label: __("No Ship Date") },
			],
		});
		this.shipped = page.add_field({ fieldname: "shipped", fieldtype: "Check", label: __("Show Shipped"), change: reload });
		this.make_filter_and_sort(reload);
		if (frappe.model.can_create("Customer Order")) {
			page.set_primary_action(__("Add Customer Order"), () => this.add_order(), "add");
		}
		page.set_secondary_action(__("Refresh"), () => this.load());

		this.$body = $(`<div class="order-status">${OS_STYLE}
			<div class="os-counts" role="toolbar" aria-label="${__("Quick filters")}"></div>
			<div class="os-table" role="table" aria-label="${__("Customer Orders")}">
				<div class="os-row os-head" role="row">
					<span></span><span>${__("Customer")}</span><span>${__("PO #")}</span><span>${__("Style")}</span>
					<span class="r">${__("Qty")}</span><span>${__("PO Date")}</span><span>${__("Ship Date")}</span><span>${__("Order Status")}</span>
					<span>${__("Production")}</span><span class="r">${__("Ready")}</span><span></span><span></span>
				</div>
				<div class="os-list"></div>
			</div>
			<div class="os-foot"></div>
		</div>`).appendTo(page.main);
		this.bind();
	}

	// The same Filter button and Sort selector as the Customer Order list, on the right of the page's filters
	make_filter_and_sort(reload) {
		const $tools = $(`<div class="os-tools">
			<div class="filter-selector"><div class="btn-group">
				<button class="btn btn-default btn-sm filter-button">
					<span class="filter-icon">${frappe.utils.icon("es-line-filter")}</span>
					<span class="button-label hidden-xs">${__("Filter")}</span>
				</button>
				<button class="btn btn-default btn-sm filter-x-button" title="${__("Clear all filters")}">
					<span class="filter-icon">${frappe.utils.icon("es-small-close")}</span>
				</button>
			</div></div>
			<div class="os-sort"></div>
		</div>`).appendTo(this.page.page_form.addClass("os-form"));
		frappe.model.with_doctype("Customer Order", () => {
			this.filter_group = new frappe.ui.FilterGroup({
				parent: $tools,
				doctype: "Customer Order",
				filter_button: $tools.find(".filter-button"),
				filter_x_button: $tools.find(".filter-x-button"),
				default_filters: [],
				on_change: frappe.utils.debounce(reload, 300),
			});
		});
		this.sort_selector = new frappe.ui.SortSelector({
			parent: $tools.find(".os-sort"),
			doctype: "Customer Order",
			args: {
				sort_by: "ship_date",
				sort_order: "asc",
				options: [
					{ fieldname: "ship_date", label: __("Ship Date") },
					{ fieldname: "modified", label: __("Last Updated On") },
					{ fieldname: "customer_po_number", label: __("Customer PO Number") },
					{ fieldname: "name", label: __("ID") },
					{ fieldname: "creation", label: __("Created On") },
					{ fieldname: "customer_name", label: __("Customer") },
					{ fieldname: "order_date", label: __("PO Date") },
					{ fieldname: "status", label: __("Status") },
					{ fieldname: "order_category", label: __("Order Category") },
					{ fieldname: "progress", label: __("Progress") },
				],
			},
			onchange: reload,
		});
	}

	filters() {
		return {
			search: this.search.get_value() || "",
			customer: this.customer.get_value() || "",
			status: this.status.get_value() || "",
			schedule: this.schedule.get_value() || "",
			sort: this.sort_selector.sort_by || "ship_date",
			sort_order: this.sort_selector.sort_order || "asc",
			filters: JSON.stringify(this.filter_group ? this.filter_group.get_filters() : []),
			shipped: this.shipped.get_value() ? 1 : 0,
		};
	}

	load(more) {
		const ask = (this.ask = {});
		const args = { ...this.filters(), start: more ? this.orders.length : 0, page_length: this.page_length,
			focus: frappe.nexo_order_status_new };
		this.$body.find(".os-more").prop("disabled", true);
		return frappe.call({ method: OS_METHOD + "get_data", args, freeze: !this.orders.length && !more }).then((r) => {
			if (ask !== this.ask) return;
			const d = r.message;
			this.orders = more ? this.orders.concat(d.orders) : d.orders;
			this.total = d.total;
			this.counts = d.counts;
			this.draw();
			this.highlight();
		});
	}

	bind() {
		this.$body.on("click", ".os-urgent-btn", (e) => {
			e.stopPropagation();
			const name = $(e.currentTarget).closest(".os-main").data("name");
			const urgent = cint($(e.currentTarget).data("urgent"));
			frappe.call(OS_METHOD + "set_urgent", { name, urgent }).then(() => {
				const o = this.orders.find((x) => x.name === name);
				if (o) o.urgent = urgent;
				this.draw_row(name);
				frappe.show_alert({ message: urgent ? __("Marked urgent") : __("Urgent cleared"), indicator: urgent ? "red" : "green" });
			});
		});
		const toggle = (name) => {
			this.open.has(name) ? this.open.delete(name) : this.open.add(name);
			this.draw_row(name);
		};
		this.$body.on("click", ".os-main", (e) => {
			if ($(e.target).closest("a").length) return;
			toggle(e.currentTarget.dataset.name);
		});
		this.$body.on("keydown", ".os-main", (e) => {
			if (e.key !== "Enter" && e.key !== " ") return;
			if ($(e.target).closest("a").length) return;
			e.preventDefault();
			toggle(e.currentTarget.dataset.name);
		});
		this.$body.on("click", ".os-count", (e) => {
			const c = OS_COUNTS.find((x) => x.key === e.currentTarget.dataset.key);
			this.status.set_value(c.set.status);
			this.schedule.set_value(c.set.schedule);
			// set_value calls load through change; one more call is not needed
		});
		this.$body.on("click", ".os-more", () => this.load(true));
		this.$body.on("click", ".os-paging button", (e) => {
			const size = cint($(e.currentTarget).attr("data-size"));
			if (size === this.page_length) return;
			this.page_length = size;
			os_stored("page_length", size);
			this.load();
		});
	}

	draw() {
		const f = this.filters();
		this.$body.find(".os-counts").html(
			OS_COUNTS.filter((c) => !c.shipped || f.shipped || f.status === "shipped")
				.map((c) => {
					const on = c.set.status === f.status && c.set.schedule === f.schedule;
					return `<button type="button" class="os-count ${c.tone || ""} ${on ? "on" : ""}" data-key="${c.key}" aria-pressed="${on}">
						<b>${(this.counts || {})[c.key] || 0}</b> ${__(c.label)}</button>`;
				})
				.join("")
		);
		this.$body.find(".os-list").html(
			this.orders.length
				? this.orders.map((o) => `<div class="os-order${this.open.has(o.name) ? " os-open" : ""}" data-name="${os_esc(o.name)}">${this.row(o)}</div>`).join("")
				: `<div class="os-empty text-muted">${__("No orders match these filters.")}</div>`
		);
		// as at the foot of a doctype list: the page lengths on the left, Load More on the right
		const sizes = OS_PAGE_LENGTHS.map((n) =>
			`<button type="button" class="btn btn-default btn-sm${n === this.page_length ? " active" : ""}" data-size="${n}">${n}</button>`
		).join("");
		this.$body.find(".os-foot").html(
			this.total
				? `<div class="btn-group os-paging" role="group" aria-label="${__("Orders per page")}">${sizes}</div>
					<span class="os-foot-right">
						<span class="text-muted">${__("{0} of {1}", [this.orders.length, this.total])}</span>
						${this.orders.length < this.total ? `<button type="button" class="btn btn-default btn-sm os-more">${__("Load More")}</button>` : ""}
					</span>`
				: ""
		);
	}

	draw_row(name) {
		const o = this.orders.find((x) => x.name === name);
		if (!o) return;
		const $order = this.$body.find(`.os-order[data-name="${CSS.escape(name)}"]`);
		$order.html(this.row(o)).toggleClass("os-open", this.open.has(name));
		$order.find(".os-main").trigger("focus");
	}

	row(o) {
		const open = this.open.has(o.name);
		const style = o.styles.length > 1 ? `${o.styles.length} ${__("styles")}` : o.styles[0] || "-";
		const teams = o.teams.length > 2 ? `${o.teams.slice(0, 2).join(", ")} +${o.teams.length - 2}` : o.teams.join(", ");
		const urgent_btn = this.can_write
			? `<button type="button" class="btn btn-xs ${o.urgent ? "btn-default" : "btn-default os-mark"} os-urgent-btn" data-urgent="${o.urgent ? 0 : 1}">${
				o.urgent ? `× ${__("Clear urgent")}` : __("Mark urgent")}</button>`
			: "";
		return `<div class="os-row os-main ${o.schedule}" role="button" tabindex="0" data-name="${os_esc(o.name)}" aria-expanded="${open}">
			<span class="os-thumb">${o.image && o.styles.length < 2 ? `<img src="${os_esc(o.image)}" alt="" loading="lazy">` : ""}</span>
			<span class="os-cust" title="${os_esc(o.customer)}">${os_esc(o.customer)}</span>
			<span class="os-who">
				<a class="os-po" href="/app/customer-order/${encodeURIComponent(o.name)}" title="${os_esc(o.name)}">${os_esc(o.po || o.name)}</a>
				${o.urgent ? `<span class="os-tag os-urgent">${__("URGENT")}</span>` : ""}
			</span>
			<span class="os-style-cell" title="${os_esc([style, teams].filter(Boolean).join(" · "))}">
				${os_style_link(style, o.lines.length === 1 && o.lines[0].plm)}${teams ? `<span class="os-sub">${os_esc(teams)}</span>` : ""}
			</span>
			<span class="r">${os_num(o.qty)}</span>
			<span>${os_date(o.po_date)}</span>
			<span class="os-ship">${os_days(o)}${os_date(o.ship_date)}</span>
			<span><span class="os-tag os-st-${frappe.scrub(o.status)}">${__(o.status)}</span></span>
			<span class="os-prod">${this.production(o)}</span>
			<span class="r">${o.ready ? os_num(o.ready) : `<span class="text-muted">-</span>`}</span>
			<span class="os-actions">${urgent_btn}</span>
			<span class="os-chev">${frappe.utils.icon(open ? "up-line" : "down", "sm")}</span>
		</div>
		${open ? this.detail(o) : ""}`;
	}

	// the last department that finished, and the one at work now with its pieces
	production(o) {
		if (!o.has_route) return `<span class="text-muted os-noroute" title="${__("Route shows once the PLM has operations")}">${__("No route yet")}</span>`;
		if (o.status === "Draft") return `<span class="text-muted">-</span>`;
		const d = o.done_step, w = o.wip_step;
		const line = (label, html) => `<span class="os-pl"><em>${label}</em>${html}</span>`;
		return [
			line(__("Done"), d ? `<span class="os-tag os-done">${os_esc(d.label)} ✓</span>` : `<span class="text-muted">-</span>`),
			line(__("WIP"), w
				? `<span class="os-tag ${w.started ? "os-now" : "os-next"}">${os_esc(w.label)}</span>${w.outsourced ? `<span class="os-out">${__("Out")}</span>` : ""}<small>${os_esc(w.note || "")}</small>`
				: `<span class="os-tag os-done">${__("Complete")}</span>`),
		].join("");
	}

	// Opened: each style of an order of more than one style on a line of its own, under the same columns, with its
	// photo and where its pieces are; then the order's category and merchandiser.
	detail(o) {
		const dash = `<span class="text-muted">-</span>`;
		const lines = o.lines.length > 1 ? o.lines.map((l, i) => this.style_line(o, l, i === o.lines.length - 1)).join("") : "";
		const facts = [
			[__("Order Category"), o.order_category],
			[__("Merchandiser"), o.merchandiser],
		].map(([k, v]) => `<span><em>${k}</em> ${v ? os_esc(v) : dash}</span>`).join("");
		return `<div class="os-detail">${lines}
			<div class="os-facts-line">${facts}
				<a href="/app/customer-order/${encodeURIComponent(o.name)}">${__("Open Customer Order")}</a></div>
		</div>`;
	}

	style_line(o, l, last) {
		const link = l.plm ? "" : `<span class="os-hint">${__("No PLM yet")}</span>`;
		return `<div class="os-row os-line${last ? " os-line-last" : ""}">
			<span class="os-thumb">${l.image ? `<img src="${os_esc(l.image)}" alt="" loading="lazy">` : ""}</span>
			<span class="os-line-mark" aria-hidden="true"></span>
			<span class="text-muted">${os_esc(o.po || o.name)}</span>
			<span class="os-style-cell" title="${os_esc([l.style, l.style_name].filter(Boolean).join(" · "))}">
				${os_style_link(l.style, l.plm)}
				${l.style_name ? `<span class="os-sub">${os_esc(l.style_name)}</span>` : ""}
			</span>
			<span class="r">${os_num(l.qty)}</span>
			<span></span><span></span><span></span>
			<span class="os-prod">${this.production({ ...l, status: o.status })}</span>
			<span class="r">${l.ready ? os_num(l.ready) : `<span class="text-muted">-</span>`}</span>
			<span class="os-actions">${link}</span>
			<span></span>
		</div>`;
	}

	highlight() {
		const name = frappe.nexo_order_status_new;
		if (!name) return;
		delete frappe.nexo_order_status_new;
		const $row = this.$body.find(`.os-order[data-name="${CSS.escape(name)}"]`);
		if ($row.length) {
			$row.addClass("os-new")[0].scrollIntoView({ block: "center" });
			setTimeout(() => $row.removeClass("os-new"), 3000);
		}
		frappe.show_alert({ message: __("Customer Order {0} saved.", [name]), indicator: "green" });
	}

	// The Customer Order form opens with its Add Style window (customer, PO number, style, colors, sizes), so all
	// the Customer Order's own checks and steps stay as they are. Saving brings you back here.
	add_order() {
		frappe.nexo_order_from_status = true;
		frappe.new_doc("Customer Order");
	}
}

const os_esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
const os_num = (n) => format_number(n || 0, null, 0);
const os_date = (d) => (d ? moment(d).format("DD MMM YY") : `<span class="text-muted">-</span>`);

function os_days(o) {
	if (o.days_left == null || o.schedule === "shipped") return "";
	const label = { late: __("Late"), risk: __("At Risk"), ontime: __("On Time") }[o.schedule] || "";
	const days =
		o.days_left < 0 ? __("{0}d late", [-o.days_left]) : o.days_left === 0 ? __("Today") : __("{0}d left", [o.days_left]);
	return `<span class="os-days ${o.schedule}" title="${os_esc(label)}">${os_esc(days)}</span>`;
}

function os_step(s, extra) {
	const meaning = { done: __("Completed"), now: __("In Progress"), next: __("Next"), todo: __("Not Started") }[s.state];
	const tip = [s.label, meaning, s.note, s.outsourced ? __("Outsourced") : ""].filter(Boolean).join(" · ");
	// pieces done out of the order's pieces under each department (fabric steps in %), as on the old screen
	const note = s.note || "";
	return `<span class="os-step ${s.state} ${extra || ""}" title="${os_esc(tip)}"><i></i><em>${os_esc(s.label)}</em>${
		note ? `<small>${os_esc(note)}</small>` : ""}</span>`;
}

const OS_STYLE = `<style>
.order-status { padding: 8px 0 32px; font-size: 13px; }
.os-counts { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 10px; }
.os-count { border: 1px solid var(--border-color); background: var(--fg-color); color: var(--text-muted); border-radius: 6px; padding: 4px 10px; font-size: 12px; }
.os-count b { color: var(--text-color); font-size: 13px; margin-right: 2px; }
.os-count.warn b { color: #b45309; } .os-count.bad b { color: #dc2626; }
.os-count:hover { border-color: var(--gray-400, #9ca3af); }
.os-count.on { border-color: var(--primary); color: var(--text-color); box-shadow: inset 0 0 0 1px var(--primary); }
.os-table { border: 1px solid var(--border-color); border-radius: 8px; background: var(--fg-color); }
.os-row { display: grid; grid-template-columns: 34px minmax(110px, 1.1fr) minmax(110px, 1fr) minmax(110px, 1.1fr) 52px 70px 84px 104px minmax(190px, 1.8fr) 56px 104px 16px; gap: 10px; align-items: center; padding: 6px 10px; }
.os-head { position: sticky; top: var(--navbar-height, 48px); z-index: 2; background: var(--subtle-fg, #f8f9fa); border-bottom: 1px solid var(--border-color); border-radius: 8px 8px 0 0; font-size: 11px; font-weight: 600; color: var(--text-muted); text-transform: uppercase; letter-spacing: .03em; }
.os-row .r { text-align: right; }
.os-order + .os-order { border-top: 1px solid var(--border-color); }
.os-main { cursor: pointer; min-height: 50px; border-left: 3px solid transparent; }
.os-main:hover { background: var(--subtle-fg, rgba(0,0,0,.025)); }
.os-main:focus-visible { outline: 2px solid var(--primary); outline-offset: -2px; }
.os-main.late { border-left-color: #dc2626; } .os-main.risk { border-left-color: #f59e0b; }
.os-new .os-main { background: #ecfdf5; }
.os-thumb { width: 34px; height: 34px; }
.os-thumb img { width: 34px; height: 34px; object-fit: contain; background: #fff; border: 1px solid var(--border-color); border-radius: 4px; }
.os-who { min-width: 0; line-height: 1.3; }
.os-po { font-weight: 600; font-size: 13px; color: var(--text-color); }
.os-draft { margin-left: 6px; font-size: 10px; padding: 0 5px; border-radius: 3px; background: var(--gray-200, #e5e7eb); color: var(--text-muted); }
.os-sub, .os-hint { display: block; font-size: 12px; color: var(--text-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
/* the date sits level with PO Date; days left or late is a small note just above it */
.os-ship { position: relative; }
.os-days { position: absolute; left: 0; bottom: 100%; font-size: 10px; line-height: 1.1; color: var(--text-muted); white-space: nowrap; }
.os-days.risk { color: #b45309; font-weight: 600; } .os-days.late { color: #dc2626; font-weight: 600; }
.os-route { display: flex; align-items: flex-start; min-width: 0; overflow-x: auto; padding-bottom: 2px; }
.os-step { position: relative; flex: 0 0 calc(100% / var(--os-steps, 8)); min-width: 62px; text-align: center; }
.os-step::before { content: ""; position: absolute; top: 4px; right: 50%; width: 100%; height: 2px; background: var(--gray-200, #e5e7eb); }
.os-step:first-child::before { display: none; }
.os-step.done::before, .os-step.now::before { background: #16a34a; }
.os-step i { position: relative; z-index: 1; display: block; width: 10px; height: 10px; margin: 0 auto 2px; border-radius: 50%; border: 2px solid var(--gray-300, #d1d5db); background: var(--fg-color); }
.os-step.done i { background: #16a34a; border-color: #16a34a; }
.os-step.now i { background: #2563eb; border-color: #2563eb; box-shadow: 0 0 0 3px rgba(37, 99, 235, .2); }
.os-step.next i { border-color: #2563eb; border-style: dashed; }
.os-step em { display: block; font-style: normal; font-size: 10.5px; line-height: 1.2; color: var(--text-muted); padding: 0 2px; overflow-wrap: normal; word-break: normal; }
.os-step small { display: block; font-size: 10.5px; line-height: 1.2; color: var(--text-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.os-step.done small { color: var(--text-color); } .os-step.now small { color: var(--text-color); font-weight: 600; }
.os-step.done em { color: var(--text-color); } .os-step.now em { color: #1d4ed8; font-weight: 600; }
.os-noroute { align-self: center; font-size: 11px; color: var(--text-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; padding-left: 8px; }
.os-chev { color: var(--text-muted); }
.os-cust { font-size: 12.5px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.os-who { display: flex; flex-direction: column; align-items: flex-start; gap: 2px; }
.os-style-cell { min-width: 0; line-height: 1.3; }
.os-style-code { display: block; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.os-plm-link { color: var(--primary); font-weight: 500; }
.os-plm-link:hover, .os-plm-link:focus-visible { color: var(--primary); text-decoration: underline; }
.os-tag { display: inline-block; font-size: 11px; font-weight: 500; padding: 1px 8px; border-radius: 10px; white-space: nowrap; line-height: 1.5;
	background: var(--subtle-accent, #f1f2f3); color: var(--text-muted); }
.os-urgent { background: #fee2e2; color: #b91c1c; font-weight: 700; font-size: 10px; letter-spacing: .03em; }
.os-st-confirmed { background: #dcfce7; color: #166534; } .os-st-in_production { background: #dbeafe; color: #1e40af; }
.os-st-ready_to_ship { background: #fef3c7; color: #92400e; } .os-st-shipped { background: #e0e7ff; color: #3730a3; }
.os-done { background: #dcfce7; color: #166534; } .os-now { background: #fce7f3; color: #9d174d; } .os-next { background: #fff; color: var(--text-muted); border: 1px dashed var(--gray-300, #d1d5db); }
.os-prod { display: flex; flex-direction: column; align-items: flex-start; gap: 3px; min-width: 0; }
.os-prod .os-noroute { align-self: flex-start; padding-left: 0; }
.os-pl { display: flex; align-items: center; gap: 6px; min-width: 0; }
.os-pl em { font-style: normal; font-size: 10px; text-transform: uppercase; color: var(--text-muted); width: 30px; flex: 0 0 30px; }
.os-pl small { font-size: 11.5px; color: var(--text-color); white-space: nowrap; }
.os-actions .btn { white-space: nowrap; }
.os-mark { color: var(--text-muted); opacity: 0; } /* Mark urgent shows on the row under the mouse */
.os-main:hover .os-mark, .os-mark:focus { opacity: 1; }
[data-theme="dark"] .os-done, [data-theme="dark"] .os-st-confirmed { background: #14532d; color: #bbf7d0; }
[data-theme="dark"] .os-now { background: #831843; color: #fbcfe8; } [data-theme="dark"] .os-urgent { background: #7f1d1d; color: #fecaca; }
.os-form { flex-wrap: nowrap; position: relative; z-index: 5; }  /* sort and filter menus open above the list */
.os-form > .frappe-control { flex: 1 1 0; max-width: 220px; min-width: 110px; }
.os-form > .frappe-control[data-fieldtype="Check"] { flex: 0 0 auto; min-width: 0; }
.os-tools { display: flex; align-items: center; gap: 8px; margin-left: auto; padding: 0 8px; flex: 0 0 auto; }
.os-tools .sort-selector { margin: 0; }
.os-wip { display: flex; align-items: center; gap: 4px; min-width: 0; }
.os-stage { padding: 1px 8px; border-radius: 10px; font-size: 12px; font-weight: 500; background: #dbeafe; color: #1e40af; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.os-more-stages { font-size: 11px; color: var(--text-muted); }
[data-theme="dark"] .os-stage { background: #1e3a8a; color: #bfdbfe; }
.os-detail { background: var(--subtle-fg, #fafafa); border-top: 1px dashed var(--border-color); }
.os-line { min-height: 46px; border-left: 3px solid transparent; }
.os-line + .os-line { border-top: 1px solid var(--border-color); }
/* an opened order and its styles in one box, the styles hanging from it like branches */
.os-order.os-open { position: relative; z-index: 1; margin: 8px 0; border: 1.5px solid var(--primary); border-radius: 8px;
	overflow: hidden; box-shadow: 0 4px 14px rgba(0, 0, 0, .08); }
.os-order.os-open + .os-order, .os-order + .os-order.os-open { border-top: 1.5px solid var(--primary); }
.os-open > .os-main { background: color-mix(in srgb, var(--primary) 9%, var(--fg-color)); font-weight: 500; }
.os-open > .os-main:hover { background: color-mix(in srgb, var(--primary) 13%, var(--fg-color)); }
.os-open .os-detail { background: color-mix(in srgb, var(--primary) 3%, var(--fg-color)); border-top: 1px solid color-mix(in srgb, var(--primary) 35%, transparent); }
.os-open .os-line { border-left: 3px solid color-mix(in srgb, var(--primary) 55%, transparent); }
.os-line-mark { position: relative; align-self: stretch; padding-left: 4px; }
.os-open .os-line-mark::before { content: ""; position: absolute; left: 10px; top: -7px; bottom: 50%; width: 18px;
	border-left: 2px solid color-mix(in srgb, var(--primary) 55%, transparent); border-bottom: 2px solid color-mix(in srgb, var(--primary) 55%, transparent);
	border-bottom-left-radius: 6px; }
.os-open .os-line:not(.os-line-last) .os-line-mark::after { content: ""; position: absolute; left: 10px; top: 50%; bottom: -7px;
	border-left: 2px solid color-mix(in srgb, var(--primary) 55%, transparent); }

.os-facts-line { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 22px; padding: 8px 10px 10px 57px; font-size: 12px;
	border-top: 1px solid var(--border-color); }
.os-line + .os-facts-line { border-top: 1px dashed var(--border-color); }
.os-facts-line em { font-style: normal; color: var(--text-muted); margin-right: 4px; }
.os-facts-line a { margin-left: auto; }
.os-comments { white-space: pre-wrap; }
.os-out { font-size: 10px; padding: 0 5px; border-radius: 3px; background: #fef3c7; color: #92400e; }
.os-foot { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-top: 12px; padding: 10px 12px;
	border: 1px solid var(--border-color); border-radius: var(--border-radius-md, 8px); background: var(--fg-color); font-size: 12px; }
.os-foot:empty { display: none; }
.os-foot-right { display: flex; align-items: center; gap: 12px; }
.order-status .os-paging { background: var(--control-bg, #f3f3f3); border-radius: var(--border-radius, 6px); padding: 2px; }
.order-status .os-paging .btn { min-width: 44px; box-shadow: none; background: transparent; border: 0; color: var(--text-muted); }
.order-status .os-paging .btn.active, .order-status .os-paging .btn.active:hover { background: var(--fg-color); color: var(--text-color);
	font-weight: 600; box-shadow: 0 0 0 1px var(--border-color); border-radius: var(--border-radius, 6px); }
.os-empty { text-align: center; padding: 40px 0; }
[data-theme="dark"] .os-new .os-main { background: #064e3b; } [data-theme="dark"] .os-out { background: #78350f; color: #fde68a; }
[data-theme="dark"] .os-step.now em { color: #93c5fd; }
@media (max-width: 1280px) {
	.os-row { grid-template-columns: 34px minmax(100px, 1fr) minmax(100px, 1fr) minmax(100px, 1fr) 48px 70px 84px minmax(170px, 1.6fr) 50px 96px 16px; }
	.os-head span:nth-child(8), .os-main > span:nth-child(8), .os-line > span:nth-child(8) { display: none; }
}
@media (max-width: 768px) {
	.os-head { display: none; }
	.os-row { grid-template-columns: 34px 1fr auto; }
	.os-main > span:not(.os-thumb):not(.os-who):not(.os-prod):not(.os-chev) { display: none; }
	.os-line > span:not(.os-thumb):not(.os-style-cell):not(.os-prod) { display: none; }
	.os-facts-line { padding-left: 14px; }
	.os-prod { grid-column: 2 / -1; }
}
</style>`;
