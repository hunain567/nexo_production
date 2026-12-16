frappe.pages["order-status"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Order Status"), single_column: true });
	wrapper.order_status = new OrderStatus(page);
};

frappe.pages["order-status"].on_page_show = function (wrapper) {
	if (wrapper.order_status) wrapper.order_status.load();
};

const OS_METHOD = "nexo_production.nexo_production.page.order_status.order_status.";

// The counts on top; each one is a quick filter.
const OS_COUNTS = [
	{ key: "all", label: "Open Orders", set: { status: "", schedule: "" } },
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
		this.open = new Set();
		this.details = {};
		const reload = () => this.load();
		this.search = page.add_field({ fieldname: "search", fieldtype: "Data", label: __("Search PO / Style"), change: reload });
		this.search.$input.on("input", frappe.utils.debounce(reload, 300));
		this.customer = page.add_field({ fieldname: "customer", fieldtype: "Link", options: "Customer", label: __("Customer"), change: reload });
		this.status = page.add_field({
			fieldname: "status", fieldtype: "Select", label: __("Status"), change: reload,
			options: [
				{ value: "", label: __("All Open") },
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
		this.sort = page.add_field({
			fieldname: "sort", fieldtype: "Select", label: __("Sort By"), default: "ship_date", change: reload,
			options: [
				{ value: "ship_date", label: __("Ship Date (soonest)") },
				{ value: "po_date_desc", label: __("PO Date (newest)") },
				{ value: "po_date", label: __("PO Date (oldest)") },
				{ value: "progress", label: __("Progress (lowest)") },
				{ value: "progress_desc", label: __("Progress (highest)") },
			],
		});
		this.shipped = page.add_field({ fieldname: "shipped", fieldtype: "Check", label: __("Show Shipped"), change: reload });
		if (frappe.model.can_create("Customer Order")) {
			page.set_primary_action(__("Add Customer Order"), () => this.add_order(), "add");
		}
		page.set_secondary_action(__("Refresh"), () => this.load());

		this.$body = $(`<div class="order-status">${OS_STYLE}
			<div class="os-counts" role="toolbar" aria-label="${__("Quick filters")}"></div>
			<div class="os-table" role="table" aria-label="${__("Customer Orders")}">
				<div class="os-row os-head" role="row">
					<span></span><span>${__("Customer PO / Customer")}</span><span>${__("PO Date")}</span><span>${__("Ship Date")}</span>
					<span class="r">${__("Qty")}</span><span>${__("Department")}</span><span>${__("Progress")}</span><span>${__("Production Route")}</span><span></span>
				</div>
				<div class="os-list"></div>
			</div>
			<div class="os-foot"></div>
		</div>`).appendTo(page.main);
		this.bind();
	}

	filters() {
		return {
			search: this.search.get_value() || "",
			customer: this.customer.get_value() || "",
			status: this.status.get_value() || "",
			schedule: this.schedule.get_value() || "",
			sort: this.sort.get_value() || "ship_date",
			shipped: this.shipped.get_value() ? 1 : 0,
		};
	}

	load(more) {
		const ask = (this.ask = {});
		const args = { ...this.filters(), start: more ? this.orders.length : 0, focus: frappe.nexo_order_status_new };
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
				? this.orders.map((o) => `<div class="os-order" data-name="${os_esc(o.name)}">${this.row(o)}</div>`).join("")
				: `<div class="os-empty text-muted">${__("No orders match these filters.")}</div>`
		);
		this.$body.find(".os-foot").html(
			this.orders.length < this.total
				? `<button type="button" class="btn btn-default btn-sm os-more">${__("Load More")}</button>
					<span class="text-muted">${__("{0} of {1} orders", [this.orders.length, this.total])}</span>`
				: this.total ? `<span class="text-muted">${__("{0} orders", [this.total])}</span>` : ""
		);
	}

	draw_row(name) {
		const o = this.orders.find((x) => x.name === name);
		if (!o) return;
		const $order = this.$body.find(`.os-order[data-name="${CSS.escape(name)}"]`);
		$order.html(this.row(o));
		$order.find(".os-main").trigger("focus");
		if (this.open.has(name) && !this.details[name]) {
			frappe.call({ method: OS_METHOD + "get_order_detail", args: { name } }).then((r) => {
				this.details[name] = r.message;
				if (this.open.has(name)) $order.find(".os-detail").replaceWith(this.detail(o, r.message));
			});
		}
	}

	row(o) {
		const open = this.open.has(o.name);
		const style = o.styles.length > 1 ? `${o.styles.length} ${__("styles")}` : o.styles[0] || "";
		const sub = [o.customer, style, o.styles.length === 1 ? o.style_name : ""].filter(Boolean).join(" · ");
		return `<div class="os-row os-main ${o.schedule}" role="button" tabindex="0" data-name="${os_esc(o.name)}" aria-expanded="${open}">
			<span class="os-thumb">${o.image ? `<img src="${os_esc(o.image)}" alt="" loading="lazy">` : ""}</span>
			<span class="os-who">
				<a class="os-po" href="/app/customer-order/${encodeURIComponent(o.name)}" title="${os_esc(o.name)}">${os_esc(o.po || o.name)}</a>
				${o.status === "Draft" ? `<span class="os-draft">${__("Draft")}</span>` : ""}
				<span class="os-sub" title="${os_esc(sub)}">${os_esc(sub)}</span>
			</span>
			<span>${os_date(o.po_date)}</span>
			<span>${os_date(o.ship_date)}${os_days(o)}</span>
			<span class="r">${os_num(o.qty)}</span>
			<span class="os-now"><span class="os-pill ${o.group}" title="${os_esc(o.now)}">${os_esc(o.now)}</span>
				${o.hint ? `<span class="os-hint" title="${os_esc(o.hint)}">${os_esc(o.hint)}</span>` : ""}</span>
			<span class="os-prog" title="${__("Average of the route's departments")}"><span class="os-bar"><span style="width:${o.pct}%"></span></span><b>${o.pct}%</b></span>
			<span class="os-route">${o.has_route ? o.route.map((s) => os_step(s)).join("") : `${os_step(o.route[0], "solo")}<span class="os-noroute">${__("Route shows once the PLM has operations")}</span>`}</span>
			<span class="os-chev">${frappe.utils.icon(open ? "up-line" : "down", "sm")}</span>
		</div>
		${open ? (this.details[o.name] ? this.detail(o, this.details[o.name]) : `<div class="os-detail text-muted">${__("Loading...")}</div>`) : ""}`;
	}

	detail(o, d) {
		const doc = (doctype, name) =>
			name ? `<a href="/app/${frappe.router.slug(doctype)}/${encodeURIComponent(name)}">${os_esc(name)}</a>` : `<span class="text-muted">-</span>`;
		const facts = [
			[__("Customer Order"), o.name, doc("Customer Order", o.name)],
			[__("PO Date"), o.po_date, os_date(o.po_date)],
			[__("Ship Date"), o.ship_date, os_date(o.ship_date)],
			[__("Confirmed On"), d.confirmed_on, os_date(d.confirmed_on)],
			[__("Order Type"), d.order_type],
			[__("Mode of Delivery"), d.mode_of_delivery],
			[__("Port"), d.port],
			[__("Incoterm"), d.incoterm],
			[__("Merchandiser"), d.merchandiser],
			[__("Delivered Qty"), d.delivered_qty, os_num(d.delivered_qty)],
			[__("Revision"), d.revision],
			...d.documents.map((x) => [__(x.doctype), x.name, doc(x.doctype, x.name)]),
			[__("Work Orders"), d.work_orders, `<a href="/app/work-order?customer_order=${encodeURIComponent(o.name)}">${d.work_orders}</a>`],
		]
			.filter(([, raw]) => raw)
			.map(([k, raw, html]) => [k, html || os_esc(raw)]);
		return `<div class="os-detail">
			<dl class="os-facts">${facts.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("")}
				${d.comments ? `<dt>${__("Comments")}</dt><dd class="os-comments">${os_esc(d.comments)}</dd>` : ""}</dl>
			<div class="os-styles">${d.styles.map((s) => this.style_table(s)).join("") || `<div class="text-muted">${__("No styles yet.")}</div>`}</div>
		</div>`;
	}

	style_table(s) {
		const head = `<div class="os-style-head">
			<a href="/app/style/${encodeURIComponent(s.style)}"><b>${os_esc(s.style)}</b></a>
			<span class="text-muted">${os_esc(s.style_name)}</span><span>${os_num(s.qty)} ${__("pcs")}</span>
			${s.plm ? `<a href="/app/plm/${encodeURIComponent(s.plm)}">${os_esc(s.plm)}</a>` : `<span class="os-hint">${__("No PLM yet")}</span>`}
			${s.routing ? `<span class="text-muted">${__("Routing")}: ${os_esc(s.routing)}</span>` : ""}
			${s.not_cut ? `<span class="os-chip">${__("Not cut")} <b>${os_num(s.not_cut)}</b></span>` : ""}
			${s.finished ? `<span class="os-chip">${__("Finished")} <b>${os_num(s.finished)}</b></span>` : ""}
		</div>`;
		if (!s.operations.length) {
			return `<div class="os-style">${head}<div class="text-muted small">${
				s.plm ? __("Add operations in the PLM's Operations tab to see its route.") : __("The route shows once the PLM is made.")
			}</div></div>`;
		}
		const state = { done: __("Completed"), now: __("In Progress"), todo: __("Not Started") };
		const rows = s.operations
			.map((op) => {
				const unit = op.stage === "fabric" ? ` ${os_esc(op.uom || "")}` : "";
				const qty = (n) => (op.stage === "fabric" ? format_number(n || 0, null, 2) : os_num(n)) + unit;
				return `<tr class="${op.state}">
					<td>${os_esc(op.operation)}${op.type === "Outsourced" ? ` <span class="os-out">${__("Outsourced")}</span>` : ""}</td>
					<td><span class="os-state ${op.state}">${state[op.state]}</span>${op.inferred ? ` <span class="text-muted" title="${__("Nothing booked; at least as far as Cutting")}">*</span>` : ""}</td>
					<td>${os_date(op.first_on)}</td><td>${op.state === "done" ? os_date(op.last_on) : ""}</td>
					<td class="r">${qty(op.done)}</td><td class="r">${op.of ? qty(op.of) : "-"}</td><td class="r">${op.of ? qty(op.pending) : "-"}</td>
					<td class="r">${op.pct}%</td>
					<td class="r">${op.waiting ? os_num(op.waiting) : ""}</td>
				</tr>`;
			})
			.join("");
		return `<div class="os-style">${head}
			<table class="os-ops"><thead><tr><th>${__("Department")}</th><th>${__("Status")}</th><th>${__("Started")}</th><th>${__("Completed")}</th>
				<th class="r">${__("Completed Qty")}</th><th class="r">${__("Total Qty")}</th><th class="r">${__("Pending Qty")}</th><th class="r">%</th><th class="r">${__("Waiting")}</th></tr></thead>
			<tbody>${rows}</tbody></table></div>`;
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

	// Header first in a small window, then the Customer Order form opens with its Add Style window, so all the
	// Customer Order's own checks and steps stay as they are. Saving brings you back here.
	add_order() {
		frappe.model.with_doctype("Customer Order", () => {
			const meta = frappe.get_meta("Customer Order");
			const pick = ["customer", "customer_po_number", "order_date", "ship_date", "order_type", "mode_of_delivery",
				"port", "incoterm", "merchandiser", "designer", "comments"];
			const fields = [];
			pick.forEach((fieldname, i) => {
				const df = meta.fields.find((f) => f.fieldname === fieldname);
				if (!df) return;
				fields.push({
					fieldname, fieldtype: df.fieldtype, options: df.options, reqd: df.reqd,
					label: fieldname === "order_date" ? __("PO Date") : __(df.label),
					default: fieldname === "order_date" ? frappe.datetime.get_today() : fieldname === "merchandiser" ? frappe.session.user : df.default,
					get_query: fieldname === "designer" ? () => ({ query: "nexo_production.nexo_production.doctype.customer_order.customer_order.designer_query" }) : null,
				});
				if (i === 3 || i === 7) fields.push({ fieldtype: "Column Break" });
			});
			const dialog = new frappe.ui.Dialog({
				title: __("Add Customer Order"),
				size: "large",
				fields,
				primary_action_label: __("Next: Add Styles"),
				primary_action: (values) => {
					dialog.hide();
					frappe.nexo_order_from_status = true;
					frappe.new_doc("Customer Order", values);
				},
			});
			dialog.show();
		});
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
.os-row { display: grid; grid-template-columns: 34px minmax(170px, 1.35fr) 72px 92px 56px minmax(110px, 0.85fr) 100px minmax(260px, 2.8fr) 16px; gap: 10px; align-items: center; padding: 6px 10px; }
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
.os-days { display: block; font-size: 11px; color: var(--text-muted); }
.os-days.risk { color: #b45309; font-weight: 600; } .os-days.late { color: #dc2626; font-weight: 600; }
.os-now { min-width: 0; line-height: 1.3; }
.os-pill { display: inline-block; max-width: 100%; padding: 1px 8px; border-radius: 10px; font-size: 12px; font-weight: 500; background: var(--gray-100, #f3f4f6); color: var(--gray-700, #374151); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; vertical-align: middle; }
.os-pill.production { background: #dbeafe; color: #1e40af; } .os-pill.ready, .os-pill.shipped { background: #dcfce7; color: #166534; }
.os-prog { display: flex; align-items: center; gap: 6px; }
.os-bar { flex: 1; height: 6px; border-radius: 3px; background: var(--gray-200, #e5e7eb); overflow: hidden; }
.os-bar > span { display: block; height: 100%; background: #16a34a; }
.os-prog b { width: 34px; text-align: right; font-size: 12px; }
.os-route { display: flex; align-items: flex-start; min-width: 0; overflow: hidden; }
.os-step { position: relative; flex: 1 1 0; min-width: 34px; text-align: center; }
.os-step::before { content: ""; position: absolute; top: 4px; right: 50%; width: 100%; height: 2px; background: var(--gray-200, #e5e7eb); }
.os-step:first-child::before { display: none; }
.os-step.done::before, .os-step.now::before { background: #16a34a; }
.os-step i { position: relative; z-index: 1; display: block; width: 10px; height: 10px; margin: 0 auto 2px; border-radius: 50%; border: 2px solid var(--gray-300, #d1d5db); background: var(--fg-color); }
.os-step.done i { background: #16a34a; border-color: #16a34a; }
.os-step.now i { background: #2563eb; border-color: #2563eb; box-shadow: 0 0 0 3px rgba(37, 99, 235, .2); }
.os-step.next i { border-color: #2563eb; border-style: dashed; }
.os-step em { display: block; font-style: normal; font-size: 10.5px; line-height: 1.25; color: var(--text-muted); padding: 0 1px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.os-step small { display: block; font-size: 10.5px; line-height: 1.2; color: var(--text-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.os-step.done small { color: var(--text-color); } .os-step.now small { color: var(--text-color); font-weight: 600; }
.os-step.solo { flex: 0 0 64px; }
.os-step.done em { color: var(--text-color); } .os-step.now em { color: #1d4ed8; font-weight: 600; }
.os-noroute { align-self: center; font-size: 11px; color: var(--text-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; padding-left: 8px; }
.os-chev { color: var(--text-muted); }
.os-detail { display: grid; grid-template-columns: 240px 1fr; gap: 16px; padding: 10px 14px 14px 47px; background: var(--subtle-fg, #fafafa); border-top: 1px dashed var(--border-color); }
.os-facts { display: grid; grid-template-columns: auto 1fr; gap: 3px 10px; margin: 0; font-size: 12px; align-content: start; }
.os-facts dt { font-weight: 400; color: var(--text-muted); } .os-facts dd { margin: 0; overflow-wrap: anywhere; }
.os-comments { white-space: pre-wrap; }
.os-style + .os-style { margin-top: 12px; }
.os-style-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 12px; margin-bottom: 4px; }
.os-chip { font-size: 11px; padding: 0 8px; border-radius: 10px; background: var(--fg-color); border: 1px solid var(--border-color); }
.os-ops { width: 100%; border-collapse: collapse; background: var(--fg-color); font-size: 12px; }
.os-ops th { font-weight: 600; color: var(--text-muted); font-size: 11px; padding: 4px 8px; border-bottom: 1px solid var(--border-color); text-align: left; white-space: nowrap; }
.os-ops td { padding: 4px 8px; border-bottom: 1px solid var(--border-color); white-space: nowrap; }
.os-ops .r { text-align: right; } .os-ops tr.now td { background: rgba(37, 99, 235, .06); }
.os-state { font-size: 11px; font-weight: 600; color: var(--text-muted); } .os-state.done { color: #15803d; } .os-state.now { color: #1d4ed8; }
.os-out { font-size: 10px; padding: 0 5px; border-radius: 3px; background: #fef3c7; color: #92400e; }
.os-foot { display: flex; align-items: center; gap: 10px; margin-top: 10px; font-size: 12px; }
.os-empty { text-align: center; padding: 40px 0; }
[data-theme="dark"] .os-pill { background: #374151; color: #e5e7eb; } [data-theme="dark"] .os-pill.production { background: #1e3a8a; color: #bfdbfe; }
[data-theme="dark"] .os-pill.ready, [data-theme="dark"] .os-pill.shipped { background: #14532d; color: #bbf7d0; }
[data-theme="dark"] .os-new .os-main { background: #064e3b; } [data-theme="dark"] .os-out { background: #78350f; color: #fde68a; }
[data-theme="dark"] .os-step.now em { color: #93c5fd; }
@media (max-width: 1200px) {
	.os-row { grid-template-columns: 34px minmax(150px, 1.4fr) 72px 92px 56px minmax(110px, 1fr) 100px 16px; }
	.os-head span:nth-child(8) { display: none; }
	.os-route { grid-column: 2 / -2; grid-row: 2; }
}
@media (max-width: 768px) {
	.os-head { display: none; }
	.os-row { grid-template-columns: 34px 1fr auto; }
	.os-main > span:nth-child(3), .os-main > span:nth-child(5) { display: none; }
	.os-route, .os-prog, .os-now { grid-column: 2 / -1; }
	.os-detail { grid-template-columns: 1fr; padding-left: 14px; }
	.os-ops { display: block; overflow-x: auto; }
}
</style>`;
