// Order Summary: one Customer Order Import reviewed before its Draft Customer Order is made.
// Route: /app/order-summary/<import name>?section=<section>[&style=<code>]
// (not a #hash: Frappe's router reads the hash as a route of its own)
//
// The page only shows what the server returns (review.py) and sends every change to the import's own
// methods (decide_matches, validate_import, run_action) and to generation.generate. The readiness it
// shows is the server's; Generate checks everything again on the server whatever this page shows.

const OS_API = "nexo_production.nexo_production.doctype.customer_order_import.";
const OS_SECTIONS = [
	["overview", __("Overview")],
	["styles", __("Styles")],
	["colors", __("Colors")],
	["quantities", __("Quantities")],
	["matching", __("Matching")],
	["validation", __("Validation")],
	["generation", __("Generation")],
];
const OS_TONE = {
	Critical: "red", Error: "red", Warning: "orange", Info: "blue", OK: "green",
	Matched: "green", Confirmed: "green", "Linked by Rule": "green",
	Suggested: "orange", Ambiguous: "orange", "Not Found": "red", Rejected: "gray", "Left Unmatched": "gray",
	"Ready for Generation": "green", "Review Required": "orange", "Generation Blocked": "red", "Already Generated": "blue",
};

frappe.pages["order-summary"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Order Summary"), single_column: true });
	wrapper.order_summary = new OrderSummary(page, wrapper);
};

frappe.pages["order-summary"].on_page_show = function (wrapper) {
	wrapper.order_summary && wrapper.order_summary.show();
};

class OrderSummary {
	constructor(page, wrapper) {
		this.page = page;
		this.wrapper = wrapper;
		this.$root = $(`<div class="os" aria-live="polite"></div>`).appendTo(page.body);
		this.cache = {};
		this.styles_query = { search: "", match_status: "", validation_status: "", sort_by: "style_code", sort_order: "asc", start: 0 };
		this.validation_filter = { level: "", category: "", search: "", start: 0 };
		this.matching_filter = { match_for: "", state: "open" };
		this.busy = false;
		$(window).on("popstate.order_summary", () => this.name && frappe.get_route()[0] === "order-summary" && this.from_url());
	}

	// ------------------------------------------------------------ loading

	show() {
		const name = frappe.get_route()[1];
		if (!name) {
			this.$root.html(this.empty(__("No import selected"), __("Open an import from Customer Order Import and click Order Summary.")));
			return;
		}
		if (name !== this.name) {
			this.name = decodeURIComponent(name);
			this.cache = {};
			this.styles_query.start = 0;
			this.build();
		}
		this.load_overview();
	}

	call(method, args, opts = {}) {
		return frappe
			.call({ method: OS_API + method, args: Object.assign({ name: this.name }, args || {}), ...opts })
			.then((r) => r.message);
	}

	invalidate() {
		this.cache = {};
	}

	load_overview(force) {
		if (this.cache.overview && !force) {
			this.render_all();
			return Promise.resolve(this.cache.overview);
		}
		this.$main.html(this.loading(__("Loading the order...")));
		return this.call("review.get_overview")
			.then((data) => {
				this.cache.overview = data;
				this.render_all();
				return data;
			})
			.catch(() => {
				// nothing to show in the header and tabs without the order
				this.$header.prop("hidden", true);
				this.$tabs.prop("hidden", true);
				this.$main.html(this.error(__("The order could not be loaded. It may not exist, or you may not have access to it."), () => this.load_overview(true)));
			});
	}

	refresh_after_change() {
		this.invalidate();
		return this.load_overview(true);
	}

	// ------------------------------------------------------------ skeleton

	build() {
		this.$root.html(`
			<div class="os-header" role="group" aria-label="${__("Order")}"></div>
			<nav class="os-tabs" role="tablist" aria-label="${__("Order Summary sections")}"></nav>
			<div class="os-main" role="tabpanel"></div>`);
		this.$header = this.$root.find(".os-header");
		this.$tabs = this.$root.find(".os-tabs");
		this.$main = this.$root.find(".os-main");
		this.$tabs.html(
			OS_SECTIONS.map(
				([key, label]) =>
					`<button class="os-tab" role="tab" id="os-tab-${key}" data-section="${key}" aria-selected="false" tabindex="-1">
						<span>${label}</span><span class="count" data-count="${key}" hidden></span></button>`
			).join("")
		);
		this.$tabs.on("click", ".os-tab", (e) => this.go($(e.currentTarget).data("section")));
		this.$tabs.on("keydown", ".os-tab", (e) => {
			const keys = OS_SECTIONS.map((s) => s[0]);
			const i = keys.indexOf($(e.currentTarget).data("section"));
			let next = null;
			if (e.key === "ArrowRight") next = keys[(i + 1) % keys.length];
			if (e.key === "ArrowLeft") next = keys[(i - 1 + keys.length) % keys.length];
			if (e.key === "Home") next = keys[0];
			if (e.key === "End") next = keys[keys.length - 1];
			if (next) {
				e.preventDefault();
				this.go(next);
				this.$tabs.find(`[data-section="${next}"]`).trigger("focus");
			}
		});
		this.page.clear_actions();
		this.page.clear_menu();
		this.page.clear_inner_toolbar();
		this.page.set_secondary_action(__("Refresh Validation"), () => this.refresh_validation(), "refresh");
		this.page.add_inner_button(__("Back to Import"), () => frappe.set_route("Form", "Customer Order Import", this.name));
		this.page.add_menu_item(__("Re-analyze File"), () => this.reanalyze());
		this.page.add_menu_item(__("Back to Import"), () => frappe.set_route("Form", "Customer Order Import", this.name));
	}

	from_url() {
		const params = new URLSearchParams(window.location.search);
		const section = params.get("section");
		this.section = OS_SECTIONS.some((s) => s[0] === section) ? section : "overview";
		this.style_open = this.section === "styles" ? params.get("style") : null;
		this.focus_row = this.style_open ? cint(params.get("row")) || null : null;
		this.render_section();
	}

	go(section, style, row) {
		// The section is kept in the address, so a reload or a shared link opens the same place.
		const params = new URLSearchParams(window.location.search);
		params.set("section", section);
		if (style) params.set("style", style);
		else params.delete("style");
		if (style && row) params.set("row", row);
		else params.delete("row");
		const url = window.location.pathname + "?" + params.toString();
		if (url !== window.location.pathname + window.location.search) {
			window.history.pushState(window.history.state, "", url);
		}
		this.from_url();
	}

	render_all() {
		this.$header.prop("hidden", false);
		this.$tabs.prop("hidden", false);
		this.render_header();
		this.render_actions();
		this.render_counts();
		this.from_url();
	}

	render_header() {
		const h = this.cache.overview.header;
		const r = this.cache.overview.readiness;
		const narrow = window.matchMedia("(max-width: 991px)").matches; // the page head has little room on a phone
		this.page.set_title(
			h.customer_po_number ? (narrow ? __("PO {0}", [h.customer_po_number]) : __("Order Summary: PO {0}", [h.customer_po_number])) : __("Order Summary")
		);
		this.page.set_indicator(__(r.state), OS_TONE[r.state] || "gray");
		const field = (label, value) => `<div class="os-field"><span class="lbl">${label}</span><span class="val">${value || "<span class='muted'>—</span>"}</span></div>`;
		this.$header.html(
			[
				field(__("Customer"), h.customer ? `<a href="/app/customer/${encodeURIComponent(h.customer)}">${esc(h.customer_name || h.customer)}</a>` : esc(h.customer_name)),
				field(__("Customer PO"), esc(h.customer_po_number)),
				field(__("Order Date"), fmt_date(h.order_date)),
				field(__("Delivery Date"), fmt_date(h.ship_date)),
				field(__("Import"), `<a href="/app/customer-order-import/${encodeURIComponent(h.name)}">${esc(h.name)}</a>`),
				field(__("Excel File"), h.import_file ? `<a href="${encodeURI(h.import_file)}" download>${esc(h.file_name || h.import_file)}</a>` : esc(h.file_name)),
				field(__("Analysis"), `${pill(h.status)}${h.extracted_on ? `<span class="muted"> · ${__("read")} ${frappe.datetime.comment_when(h.extracted_on, true)}</span>` : ""}`),
				field(__("Review"), pill(r.state)),
			].join("") +
				(h.can_write && !h.locked
					? `<div class="os-header-edit"><button class="btn btn-xs btn-default" data-edit-order>${__("Edit Order Details")}</button></div>`
					: "")
		);
		this.$header.find("[data-edit-order]").on("click", () => this.edit_order());
	}

	render_actions() {
		const h = this.cache.overview.header;
		const r = this.cache.overview.readiness;
		this.page.set_primary_action(
			r.state === "Already Generated" ? __("Open Customer Order") : __("Generate Draft Customer Order"),
			() => (r.state === "Already Generated" ? frappe.set_route("Form", "Customer Order", r.customer_order) : this.confirm_generate())
		);
		const can = r.state === "Already Generated" || r.can_generate;
		this.page.btn_primary.prop("disabled", !can).attr("aria-disabled", String(!can));
		this.page.btn_primary.attr("title", can ? "" : __("Not available: see Generation."));
		this.page.btn_secondary.prop("disabled", h.locked || !h.can_write);
	}

	render_counts() {
		const o = this.cache.overview;
		const set = (key, value, red) => {
			const $c = this.$tabs.find(`[data-count="${key}"]`);
			$c.prop("hidden", !value).toggleClass("red", !!red).text(value ? format_number(value, null, 0) : "");
		};
		set("styles", o.metrics.styles);
		set("validation", o.metrics.critical || o.metrics.warnings, o.metrics.critical > 0);
		set("matching", o.metrics.open_matches, true);
	}

	render_section() {
		this.$tabs.find(".os-tab").each((_, el) => {
			const on = $(el).data("section") === this.section;
			$(el).attr({ "aria-selected": String(on), tabindex: on ? "0" : "-1" });
		});
		this.$main.attr("aria-labelledby", "os-tab-" + this.section);
		const render = {
			overview: () => this.render_overview(),
			styles: () => (this.style_open ? this.render_style(this.style_open, 0, this.focus_row) : this.render_styles()),
			colors: () => this.render_colors(),
			quantities: () => this.render_quantities(),
			matching: () => this.render_matching(),
			validation: () => this.render_validation(),
			generation: () => this.render_generation(),
		}[this.section];
		render();
	}

	// ------------------------------------------------------------ overview

	render_overview() {
		const o = this.cache.overview;
		const m = o.metrics;
		const metric = (label, value, sub, opts = {}) =>
			`<${opts.go ? "button" : "div"} class="os-metric${opts.alert ? " alert" : ""}" ${opts.go ? `data-go="${opts.go}"` : ""}>
				<span class="lbl">${label}</span><span class="val">${value}</span>${sub ? `<span class="sub">${sub}</span>` : ""}</${opts.go ? "button" : "div"}>`;
		const critical = o.checks.filter(is_critical);
		const $el = $(`
			<div class="os-metrics" role="group" aria-label="${__("Order figures")}">
				${metric(__("Styles"), num(m.styles), null, { go: "styles" })}
				${metric(__("Colors"), num(m.colors), null, { go: "colors" })}
				${metric(__("Sizes"), num(m.sizes))}
				${metric(__("Ordered Qty"), num(m.qty), __("{0} rows", [num(m.rows)]), { go: "quantities" })}
				${metric(__("Matched Rows"), num(m.matched_rows), m.rows ? __("{0}% of rows", [Math.floor((100 * m.matched_rows) / m.rows)]) : null)}
				${metric(__("Unmatched Rows"), num(m.unmatched_rows), null, { go: "matching", alert: m.unmatched_rows > 0 })}
				${metric(__("Critical"), num(m.critical), null, { go: "validation:Critical", alert: m.critical > 0 })}
				${metric(__("Warnings"), num(m.warnings), null, { go: "validation:Warning" })}
			</div>
			<div class="os-cols">
				<section class="os-panel" aria-labelledby="os-ready-h">
					<header><h3 id="os-ready-h">${__("Generation Readiness")}</h3><div class="right">${pill(o.readiness.state)}</div></header>
					<div class="body">${this.checklist(o.readiness)}</div>
				</section>
				<section class="os-panel" aria-labelledby="os-attn-h">
					<header><h3 id="os-attn-h">${__("Needs Attention")}</h3>
						<div class="right">${o.metrics.critical ? `<button class="btn btn-xs btn-default" data-go="validation:Critical">${__("All {0} critical", [num(o.metrics.critical)])}</button>` : ""}</div></header>
					${
						critical.length
							? `<div class="os-table-wrap"><table class="os-table stack"><tbody>${critical
									.slice(0, 6)
									.map(
										(c) => `<tr>
											<td class="no-label wrap"><div>${pill(level_word(c.level), OS_TONE[c.level])} <span class="mono muted">${esc(c.issue_code)}</span></div>
												<div style="margin-top:4px">${esc(c.message)}</div>${c.action ? `<span class="sub">${esc(c.action)}</span>` : ""}</td>
											<td class="num no-label">${c.style ? `<button class="btn btn-xs btn-default" data-style="${esc(c.style)}" data-row="${cint(c.item_row) || ""}">${__("Open style")}</button>` : ""}</td></tr>`
									)
									.join("")}</tbody></table></div>`
							: `<div class="os-empty"><strong>${__("No critical checks")}</strong>${o.metrics.warnings ? __("{0} warnings to review.", [o.metrics.warnings]) : __("Nothing needs attention.")}</div>`
					}
				</section>
			</div>
			${this.sheets_panel()}
			${this.checks_stale_note()}`);
		this.$main.empty().append($el);
		this.bind_go(this.$main);
		this.bind_sheets($el);
	}

	sheets_panel() {
		const h = this.cache.overview.header;
		if (!h.sheets || !h.sheets.length) return "";
		const editable = h.can_write && !h.locked;
		return `<section class="os-panel" aria-labelledby="os-sheets-h"><header><h3 id="os-sheets-h">${__("Sheets Read")}</h3>
			<div class="right">${editable ? `<button class="btn btn-xs btn-default" data-sheets-apply disabled>${__("Read Again With These Sheets")}</button>` : ""}</div></header>
			<div class="os-table-wrap"><table class="os-table stack"><thead><tr><th style="width:36px">${__("Read")}</th><th>${__("Sheet / Table")}</th><th class="num">${__("Header Row")}</th><th class="num">${__("Rows Read")}</th></tr></thead><tbody>
			${h.sheets
				.map(
					(r) => `<tr><td class="no-label"><input type="checkbox" data-sheet="${esc(r.sheet)}" ${r.include ? "checked" : ""} ${editable ? "" : "disabled"} aria-label="${__("Read sheet {0}", [esc(r.sheet)])}"></td>
					<td data-label="${__("Sheet / Table")}">${esc(r.sheet)}${r.include ? "" : ` <span class="muted">(${__("not read")})</span>`}</td>
					<td class="num" data-label="${__("Header Row")}">${r.header_row || "<span class='muted'>—</span>"}</td>
					<td class="num" data-label="${__("Rows Read")}">${num(r.rows)}</td></tr>`
				)
				.join("")}</tbody></table></div>
			<p class="os-note">${__("Header rows and column mapping are changed in the import form, Sheets tab.")}</p></section>`;
	}

	bind_sheets($el) {
		const $apply = $el.find("[data-sheets-apply]");
		const chosen = () => $el.find("input[data-sheet]:checked").map((_, x) => String($(x).data("sheet"))).get();
		const initial = JSON.stringify(chosen());
		$el.find("input[data-sheet]").on("change", () => $apply.prop("disabled", JSON.stringify(chosen()) === initial || !chosen().length));
		$apply.on("click", () => {
			if (this.busy) return;
			this.busy = true;
			frappe
				.call({ method: OS_API + "customer_order_import.set_sheets", args: { name: this.name, included: chosen() }, freeze: true, freeze_message: __("Reading the chosen sheets...") })
				.then((r) => {
					const m = r.message || {};
					if (m.done === 0) frappe.msgprint(m.message);
					else frappe.show_alert({ message: __("Read again with {0} sheets.", [chosen().length]), indicator: "green" });
					return this.refresh_after_change();
				})
				.always(() => (this.busy = false));
		});
	}

	checks_stale_note() {
		return this.cache.overview.checks_saved_differ
			? `<p class="os-note">${__("The checks on this page are worked out now. The Checks saved on the import are older; click Refresh Validation to save these.")}</p>`
			: "";
	}

	bind_go($el) {
		$el.find("[data-go]").on("click", (e) => {
			const [section, level] = String($(e.currentTarget).data("go")).split(":");
			if (section === "validation") this.validation_filter = { level: level || "", category: "", search: "", start: 0 };
			this.go(section);
		});
		$el.find("[data-style]").on("click", (e) => {
			e.stopPropagation();
			const $b = $(e.currentTarget);
			this.go("styles", String($b.data("style")), $b.data("row") || null);
		});
	}

	checklist(r) {
		return `<ul class="os-checklist">${r.items
			.map(
				(i) => `<li class="${i.ok ? "ok" : "no"}"><span class="mark" aria-hidden="true">${i.ok ? "✓" : "✕"}</span>
					<span class="label">${esc(i.label)} <span class="sr-only">${i.ok ? __("Passed") : __("Not passed")}</span></span>
					<span class="detail">${esc(i.detail)}</span></li>`
			)
			.join("")}</ul>`;
	}

	// ------------------------------------------------------------ styles

	render_styles() {
		const q = this.styles_query;
		const $panel = $(`<section class="os-panel">
			<div class="os-toolbar" role="search">
				<label class="sr-only" for="os-style-search">${__("Search styles")}</label>
				<input type="search" id="os-style-search" placeholder="${__("Search style code, style or description")}" value="${esc(q.search)}">
				<label class="sr-only" for="os-style-match">${__("Match Status")}</label>
				<select id="os-style-match">${options(["", "Matched", "Confirmed", "Suggested", "Ambiguous", "Not Found", "Rejected", "Left Unmatched"], q.match_status, __("All match statuses"))}</select>
				<label class="sr-only" for="os-style-valid">${__("Validation")}</label>
				<select id="os-style-valid">${options(["", "Critical", "Warning", "OK"], q.validation_status, __("All validation"))}</select>
				<div class="right muted" data-total></div>
			</div>
			<div data-table>${this.loading()}</div>
		</section>`);
		this.$main.empty().append($panel);
		let timer;
		$panel.find("#os-style-search").on("input", (e) => {
			clearTimeout(timer);
			timer = setTimeout(() => {
				q.search = e.target.value;
				q.start = 0;
				this.load_styles($panel);
			}, 250);
		});
		$panel.find("#os-style-match").on("change", (e) => {
			q.match_status = e.target.value;
			q.start = 0;
			this.load_styles($panel);
		});
		$panel.find("#os-style-valid").on("change", (e) => {
			q.validation_status = e.target.value;
			q.start = 0;
			this.load_styles($panel);
		});
		this.load_styles($panel);
	}

	load_styles($panel) {
		const q = this.styles_query;
		const key = JSON.stringify(q);
		const draw = (data) => this.draw_styles($panel, data);
		if (this.cache.styles && this.cache.styles[key]) return draw(this.cache.styles[key]);
		$panel.find("[data-table]").html(this.loading());
		this.call("review.get_styles", { ...q, page_length: 50 })
			.then((data) => {
				this.cache.styles = this.cache.styles || {};
				this.cache.styles[key] = data;
				if (JSON.stringify(q) === key) draw(data);
			})
			.catch(() => $panel.find("[data-table]").html(this.error(__("Styles could not be loaded."), () => this.load_styles($panel))));
	}

	draw_styles($panel, data) {
		const q = this.styles_query;
		$panel.find("[data-total]").text(
			data.total === data.total_all ? __("{0} styles", [num(data.total)]) : __("{0} of {1} styles", [num(data.total), num(data.total_all)])
		);
		if (!data.rows.length) {
			$panel.find("[data-table]").html(this.empty(__("No styles"), data.total_all ? __("No style fits these filters.") : __("No rows were read from the file.")));
			return;
		}
		const cols = [
			["style_code", __("Style Code")],
			["style", __("Internal Style")],
			["description", __("Description")],
			["colors", __("Colors"), "num"],
			["sizes", __("Sizes"), "num"],
			["qty", __("Quantity"), "num"],
			["match_status", __("Match Status")],
			["validation", __("Validation")],
		];
		const head = cols
			.map(([k, label, cls]) => {
				const on = q.sort_by === k;
				return `<th class="${cls || ""}" ${on ? `aria-sort="${q.sort_order === "asc" ? "ascending" : "descending"}"` : ""}>
					<button class="sort" data-sort="${k}" ${on ? `aria-sort="${q.sort_order}"` : ""}>${label}<span aria-hidden="true">${on ? (q.sort_order === "asc" ? "▲" : "▼") : ""}</span></button></th>`;
			})
			.join("");
		const body = data.rows
			.map(
				(s) => `<tr class="clickable${s.style_code === this.last_style ? " selected" : ""}" tabindex="0" data-open="${esc(s.style_code)}" aria-label="${__("Open style {0}", [esc(s.style_code)])}">
					<td class="code mono" data-label="${__("Style Code")}">${esc(s.style_code)}</td>
					<td data-label="${__("Internal Style")}">${s.style ? esc(s.style) : `<span class="muted">${__("Not linked")}</span>`}</td>
					<td class="wrap" data-label="${__("Description")}">${esc(s.description) || "<span class='muted'>—</span>"}</td>
					<td class="num" data-label="${__("Colors")}">${num(s.colors)}</td>
					<td class="num" data-label="${__("Sizes")}">${num(s.sizes)}</td>
					<td class="num" data-label="${__("Quantity")}">${num(s.qty)}</td>
					<td data-label="${__("Match Status")}">${pill(s.match_status)}</td>
					<td data-label="${__("Validation")}">${pill(s.validation)}</td></tr>`
			)
			.join("");
		const $t = $(`<div class="os-table-wrap"><table class="os-table stack"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>${this.pager(data)}`);
		$panel.find("[data-table]").empty().append($t);
		$t.find("[data-sort]").on("click", (e) => {
			const k = $(e.currentTarget).data("sort");
			q.sort_order = q.sort_by === k && q.sort_order === "asc" ? "desc" : "asc";
			q.sort_by = k;
			q.start = 0;
			this.load_styles($panel);
		});
		$t.find("[data-open]")
			.on("click", (e) => this.go("styles", String($(e.currentTarget).data("open"))))
			.on("keydown", (e) => {
				if (e.key === "Enter" || e.key === " ") {
					e.preventDefault();
					this.go("styles", String($(e.currentTarget).data("open")));
				}
			});
		this.bind_pager($t, data, (start) => {
			q.start = start;
			this.load_styles($panel);
		});
	}

	pager(data) {
		if (data.total <= data.page_length) return "";
		const from = data.start + 1;
		const to = Math.min(data.start + data.page_length, data.total);
		return `<div class="os-pager"><span>${__("{0}–{1} of {2}", [num(from), num(to), num(data.total)])}</span>
			<div class="right"><button class="btn btn-xs btn-default" data-page="prev" ${data.start ? "" : "disabled"}>${__("Previous")}</button>
			<button class="btn btn-xs btn-default" data-page="next" ${to < data.total ? "" : "disabled"}>${__("Next")}</button></div></div>`;
	}

	bind_pager($el, data, go) {
		$el.find("[data-page]").on("click", (e) => {
			const next = $(e.currentTarget).data("page") === "next";
			go(Math.max(0, data.start + (next ? data.page_length : -data.page_length)));
		});
	}

	// ------------------------------------------------------------ one style

	render_style(code, start = 0, focus_row = null) {
		const key = code + "|" + start + "|" + (focus_row || "");
		this.cache.style = this.cache.style || {};
		this.last_style = code; // marked in the list when the user goes back
		const draw = (d) => this.draw_style(d);
		if (this.cache.style[key]) return draw(this.cache.style[key]);
		this.$main.html(this.loading(__("Loading style {0}...", [esc(code)])));
		this.call("review.get_style", { style_code: code, start, page_length: 100, focus_row })
			.then((d) => {
				this.cache.style[key] = d;
				if (this.style_open === code) draw(d);
			})
			.catch(() => this.$main.html(this.error(__("Style {0} could not be loaded.", [esc(code)]), () => this.render_style(code, start))));
	}

	draw_style(d) {
		const field = (label, value) => `<div class="os-field"><span class="lbl">${label}</span><span class="val">${value || "<span class='muted'>—</span>"}</span></div>`;
		const diffs = new Set(d.quantity_differences.map((x) => x.sheet + "|" + x.row_no));
		const matrix = `<div class="os-table-wrap"><table class="os-table os-matrix" aria-label="${__("Size breakdown of style {0}", [esc(d.style_code)])}">
			<thead><tr><th scope="col">${__("Color")} / ${__("Size")}</th>${d.sizes.map((s) => `<th scope="col" class="num">${esc(s)}</th>`).join("")}<th scope="col" class="num total">${__("Total")}</th></tr></thead>
			<tbody>${d.colors
				.map(
					(c) => `<tr><th scope="row" style="font-weight:500;text-transform:none;letter-spacing:0;font-size:13px;color:var(--text-color);background:var(--card-bg)">${esc(c.color)}</th>
					${d.sizes.map((s) => `<td class="num ${c.sizes[s] ? "" : "zero"}">${c.sizes[s] ? num(c.sizes[s]) : "–"}</td>`).join("")}
					<td class="num total">${num(c.qty)}</td></tr>`
				)
				.join("")}</tbody>
			<tfoot><tr><td>${__("Total")}</td>${d.sizes.map((s) => `<td class="num">${num(d.size_totals[s])}</td>`).join("")}<td class="num total">${num(d.qty)}</td></tr></tfoot>
		</table></div>`;
		const colors = `<div class="os-table-wrap"><table class="os-table stack"><thead><tr>
			<th>${__("Color in File")}</th><th>${__("Normalized")}</th><th>${__("ERPNext Color")}</th><th class="num">${__("Quantity")}</th><th>${__("Match Status")}</th></tr></thead>
			<tbody>${d.colors
				.map(
					(c) => `<tr><td data-label="${__("Color in File")}">${esc(c.color_text) || "<span class='muted'>—</span>"}</td>
					<td class="mono" data-label="${__("Normalized")}">${esc(c.normalized) || "<span class='muted'>—</span>"}</td>
					<td data-label="${__("ERPNext Color")}">${c.linked ? esc(c.linked) : `<span class="muted">${__("Not linked")}</span>`}</td>
					<td class="num" data-label="${__("Quantity")}">${num(c.qty)}</td>
					<td data-label="${__("Match Status")}">${pill(c.match_status)}${c.reason ? `<span class="sub">${esc(c.reason)}</span>` : ""}</td></tr>`
				)
				.join("")}</tbody></table></div>`;
		const rows = `<div class="os-table-wrap"><table class="os-table stack"><thead><tr>
			<th class="num">${__("Item Row")}</th><th>${__("Sheet")}</th><th class="num">${__("Row")}</th><th>${__("Cell")}</th><th>${__("Color")}</th><th>${__("Size")}</th><th>${__("Team")}</th><th class="num">${__("Qty")}</th></tr></thead>
			<tbody>${d.rows
				.map(
					(r) => `<tr class="${diffs.has(r.sheet + "|" + r.row_no) ? "hl" : ""}${d.focus_row === r.idx ? " focus" : ""}" data-idx="${r.idx}">
					<td class="num" data-label="${__("Item Row")}">${__("Row #{0}", [r.idx])}</td>
					<td data-label="${__("Sheet")}">${esc(r.sheet)}</td><td class="num" data-label="${__("Row")}">${r.row_no || ""}${diffs.has(r.sheet + "|" + r.row_no) ? ` <span class="sr-only">${__("total differs")}</span>⚠` : ""}</td>
					<td class="mono" data-label="${__("Cell")}">${esc(r.source)}</td>
					<td data-label="${__("Color")}">${esc(r.color || r.color_text)}${!r.color ? ` <span class="muted">(${__("not linked")})</span>` : ""}</td>
					<td data-label="${__("Size")}">${esc(r.size || r.size_text)}${!r.size ? ` <span class="muted">(${__("not linked")})</span>` : ""}</td>
					<td data-label="${__("Team")}">${esc(r.team || r.team_text) || "<span class='muted'>—</span>"}</td>
					<td class="num" data-label="${__("Qty")}">${num(r.qty)}</td></tr>`
				)
				.join("")}</tbody></table></div>${this.pager({ total: d.rows_total, start: d.start, page_length: d.page_length })}`;
		const $el = $(`<div>
			<button class="os-back" data-back>← ${__("All styles")}</button>
			<section class="os-panel">
				<header><h3 class="mono">${esc(d.style_code)}</h3><div class="right">${d.linked ? pill(__("All rows linked"), "green") : pill(__("Needs matching"), "red")} ${pill(d.validation)}</div></header>
				<div class="os-dl">
					${field(__("Style Code in File"), `<span class="mono">${esc(d.original_style_code)}</span>`)}
					${field(__("Normalized Code"), d.normalized_style_code ? `<span class="mono">${esc(d.normalized_style_code)}</span>` : "")}
					${field(__("Internal Style"), d.styles.length ? d.styles.map((s) => `<a href="/app/style/${encodeURIComponent(s)}">${esc(s)}</a>`).join(", ") : `<span class="muted">${__("Not linked")}</span>`)}
					${field(__("Quantity"), num(d.qty))}
					${field(__("Description"), esc(d.description))}
					${field(__("Codes Read"), d.style_codes_read.map((c) => `<span class="mono">${esc(c)}</span>`).join(", "))}
					${field(__("Teams"), esc(d.teams.join(", ")))}
					${field(__("Rows"), num(d.rows_total))}
				</div>
			</section>
			<section class="os-panel"><header><h3>${__("Size Breakdown")}</h3><div class="right muted">${__("{0} colors × {1} sizes", [d.colors.length, d.sizes.length])}</div></header>${matrix}</section>
			<section class="os-panel"><header><h3>${__("Colors")}</h3></header>${colors}</section>
			${
				d.quantity_differences.length
					? `<section class="os-panel"><header><h3>${__("Quantity Differences")}</h3></header><div class="os-table-wrap"><table class="os-table stack"><thead><tr>
						<th>${__("Sheet")}</th><th class="num">${__("Row")}</th><th class="num">${__("File's Total")}</th><th class="num">${__("Sizes Read")}</th></tr></thead><tbody>
						${d.quantity_differences
							.map((x) => `<tr class="hl"><td data-label="${__("Sheet")}">${esc(x.sheet)}</td><td class="num" data-label="${__("Row")}">${x.row_no}</td><td class="num" data-label="${__("File's Total")}">${num(x.expected)}</td><td class="num" data-label="${__("Sizes Read")}">${num(x.actual)}</td></tr>`)
							.join("")}</tbody></table></div></section>`
					: ""
			}
			<section class="os-panel"><header><h3>${__("Matching")}</h3></header>${this.match_table(d.matches, { selectable: false })}</section>
			<section class="os-panel"><header><h3>${__("Checks")}</h3></header>${this.checks_table(d.checks, { style: false })}</section>
			<section class="os-panel"><header><h3>${__("Rows Read")}</h3><div class="right muted">${__("Highlighted rows: the file's TOTAL differs")}</div></header>${rows}</section>
		</div>`);
		this.$main.empty().append($el);
		$el.find("[data-back]").on("click", () => this.go("styles"));
		this.bind_pager($el, { total: d.rows_total, start: d.start, page_length: d.page_length }, (s) => this.render_style(d.style_code, s));
		const $focus = $el.find("tr.focus");
		if ($focus.length) {
			// opened from a check: the row it names is shown and marked
			setTimeout(() => $focus[0].scrollIntoView({ block: "center" }), 50);
		}
		this.bind_go($el);
	}

	// ------------------------------------------------------------ colors

	render_colors() {
		if (this.cache.colors) return this.draw_colors(this.cache.colors);
		this.$main.html(this.loading());
		this.call("review.get_colors")
			.then((d) => {
				this.cache.colors = d;
				if (this.section === "colors") this.draw_colors(d);
			})
			.catch(() => this.$main.html(this.error(__("Colors could not be loaded."), () => this.render_colors())));
	}

	draw_colors(d) {
		if (!d.colors.length) return this.$main.html(this.empty(__("No colors"), __("No rows were read from the file.")));
		const open = d.colors.filter((c) => !["Matched", "Confirmed"].includes(c.match_status)).length;
		this.$main.html(`<section class="os-panel">
			<header><h3>${__("Colors of the Order")}</h3><div class="right">${open ? pill(__("{0} not linked", [open]), "red") : pill(__("All linked"), "green")}</div></header>
			<div class="os-table-wrap"><table class="os-table os-matrix"><thead><tr>
				<th>${__("Color in File")}</th><th>${__("Normalized")}</th><th>${__("ERPNext Color")}</th><th>${__("Match Status")}</th><th class="num">${__("Styles")}</th>
				${d.sizes.map((s) => `<th class="num">${esc(s)}</th>`).join("")}<th class="num total">${__("Total")}</th></tr></thead>
			<tbody>${d.colors
				.map(
					(c) => `<tr><td>${esc(c.color_text) || "<span class='muted'>—</span>"}</td><td class="mono">${esc(c.normalized) || "<span class='muted'>—</span>"}</td>
					<td>${c.linked ? esc(c.linked) : `<span class="muted">${__("Not linked")}</span>`}</td>
					<td>${pill(c.match_status)}${c.alternatives && !c.linked ? `<span class="sub">${__("Could be")}: ${esc(c.alternatives)}</span>` : ""}</td>
					<td class="num">${num(c.styles)}</td>
					${d.sizes.map((s) => `<td class="num ${c.sizes[s] ? "" : "zero"}">${c.sizes[s] ? num(c.sizes[s]) : "–"}</td>`).join("")}
					<td class="num total">${num(c.qty)}</td></tr>`
				)
				.join("")}</tbody>
			<tfoot><tr><td colspan="5">${__("Total")}</td>${d.sizes.map((s) => `<td class="num">${num(d.size_totals[s])}</td>`).join("")}
				<td class="num total">${num(Object.values(d.size_totals).reduce((a, b) => a + b, 0))}</td></tr></tfoot></table></div>
			<p class="os-note">${__("Colors are linked or changed only in Matching, where each decision is saved by the server.")}</p>
		</section>`);
	}

	// ------------------------------------------------------------ quantities

	render_quantities() {
		if (this.cache.quantities) return this.draw_quantities(this.cache.quantities);
		this.$main.html(this.loading());
		this.call("review.get_quantities")
			.then((d) => {
				this.cache.quantities = d;
				if (this.section === "quantities") this.draw_quantities(d);
			})
			.catch(() => this.$main.html(this.error(__("Quantities could not be loaded."), () => this.render_quantities())));
	}

	draw_quantities(d) {
		const diff = (a, b) => (a == null || b == null ? null : a - b);
		const line = (label, value, note) => {
			const dv = diff(d.total, value); // what was read minus this measure, as in Differences
			return `<tr${dv ? ' class="hl"' : ""}><td data-label="${__("Measure")}">${label}${note ? `<span class="sub">${note}</span>` : ""}</td>
				<td class="num" data-label="${__("Quantity")}">${value == null ? `<span class="muted">${__("Not given")}</span>` : num(value)}</td>
				<td class="num" data-label="${__("Difference")}">${dv == null ? "<span class='muted'>—</span>" : dv ? `<strong>${dv > 0 ? "+" : ""}${num(dv)}</strong>` : "0"}</td></tr>`;
		};
		const stated_rows = d.sheets.reduce((a, s) => a + (s.rows_with_total || 0), 0);
		const row_stated = d.sheets.some((s) => s.row_totals_stated != null) ? d.sheets.reduce((a, s) => a + (s.row_totals_stated || 0), 0) : null;
		const row_read = d.sheets.reduce((a, s) => a + (s.row_totals_read || 0), 0);
		const ok = !d.differences.length;
		const $el = $(`<div>
			<div class="os-banner ${ok ? "green" : "red"}" role="status"><div class="grow">
				${ok ? `<strong>${__("Quantities agree with the file.")}</strong>` : `<strong>${__("{0} quantity differences with the file's own totals.", [d.differences.length])}</strong> ${__("They stop the Customer Order until the file or the mapping is corrected, or the difference is accepted with a reason in the import form.")}`}
				${d.accepted ? `<div class="muted">${__("Accepted by {0}: {1}", [esc(d.accepted.by), esc(d.accepted.reason)])}</div>` : ""}
			</div></div>
			<div class="os-cols">
				<section class="os-panel"><header><h3>${__("Totals")}</h3></header>
					<div class="os-table-wrap"><table class="os-table stack"><thead><tr><th>${__("Measure")}</th><th class="num">${__("Quantity")}</th><th class="num">${__("Read − This")}</th></tr></thead><tbody>
					${line(__("Ordered quantity (rows read)"), d.total)}
					${line(__("Sum of size quantities"), d.by_size_total)}
					${line(__("Sum of color quantities"), d.by_color_total)}
					${line(__("File's TOTAL rows"), d.file_total, d.file_total == null ? __("The file has no TOTAL row.") : __("{0} sheets", [d.file_total_sheets]))}
					${row_stated == null ? "" : `<tr${row_stated !== row_read ? ' class="hl"' : ""}><td data-label="${__("Measure")}">${__("File's TOTAL column")}<span class="sub">${__("{0} rows with a TOTAL; their sizes add up to {1}", [num(stated_rows), num(row_read)])}</span></td>
						<td class="num" data-label="${__("Quantity")}">${num(row_stated)}</td><td class="num" data-label="${__("Difference")}">${row_stated === row_read ? "0" : `<strong>${num(row_read - row_stated)}</strong>`}</td></tr>`}
					</tbody></table></div>
					<p class="os-note">${__("Read − This: the quantity read minus that measure. A minus sign means the file states more than was read.")}</p>
				</section>
				<section class="os-panel"><header><h3>${__("By Sheet")}</h3></header>
					<div class="os-table-wrap"><table class="os-table stack"><thead><tr><th>${__("Sheet")}</th><th class="num">${__("Read")}</th><th class="num">${__("File's Total")}</th><th>${__("Status")}</th></tr></thead><tbody>
					${d.sheets
						.map(
							(s) => `<tr><td data-label="${__("Sheet")}">${esc(s.sheet)}</td><td class="num" data-label="${__("Read")}">${num(s.read)}</td>
							<td class="num" data-label="${__("File's Total")}">${s.file_total == null ? `<span class="muted">${__("Not given")}</span>` : num(s.file_total)}</td>
							<td data-label="${__("Status")}">${s.file_total == null && !s.rows_with_total ? pill(__("No total to check"), "blue") : d.differences.some((x) => x.sheet === s.sheet) ? pill(__("Differs"), "red") : pill(__("Agrees"), "green")}</td></tr>`
						)
						.join("")}</tbody></table></div>
				</section>
			</div>
			${
				d.differences.length
					? `<section class="os-panel"><header><h3>${__("Differences")}</h3></header><div class="os-table-wrap"><table class="os-table stack"><thead><tr>
						<th>${__("Where")}</th><th>${__("Style")}</th><th>${__("Color")}</th><th class="num">${__("File's Total")}</th><th class="num">${__("Read")}</th><th class="num">${__("Difference")}</th></tr></thead><tbody>
						${d.differences
							.map(
								(x) => `<tr class="hl"><td data-label="${__("Where")}">${esc(x.sheet)} · ${x.kind === "total" ? __("TOTAL row {0}", [x.row_no]) : __("row {0}", [x.row_no])}</td>
								<td data-label="${__("Style")}">${x.style_code ? `<button class="btn btn-xs btn-default mono" data-style="${esc(x.style_code)}">${esc(x.style_code)}</button>` : "<span class='muted'>—</span>"}</td>
								<td data-label="${__("Color")}">${esc(x.color) || "<span class='muted'>—</span>"}</td>
								<td class="num" data-label="${__("File's Total")}">${num(x.expected)}</td><td class="num" data-label="${__("Read")}">${num(x.actual)}</td>
								<td class="num" data-label="${__("Difference")}"><strong>${x.difference == null ? "" : (x.difference > 0 ? "+" : "") + num(x.difference)}</strong></td></tr>`
							)
							.join("")}</tbody></table></div></section>`
					: ""
			}</div>`);
		this.$main.empty().append($el);
		this.bind_go($el);
	}

	// ------------------------------------------------------------ matching

	render_matching() {
		const f = this.matching_filter;
		const key = JSON.stringify(f);
		const $panel = $(`<section class="os-panel">
			<div class="os-toolbar">
				<div class="os-seg" role="group" aria-label="${__("Decision")}">
					${[["open", __("To Review")], ["", __("All")], ["Confirmed", __("Confirmed")], ["Rejected", __("Rejected")], ["Left Unmatched", __("Left Unmatched")]]
						.map(([v, l]) => `<button data-state="${v}" aria-pressed="${f.state === v}">${l}</button>`)
						.join("")}
				</div>
				<label class="sr-only" for="os-match-kind">${__("Kind")}</label>
				<select id="os-match-kind">${options(["", "Style", "Color", "Size", "Team"], f.match_for, __("All kinds"))}</select>
				<button class="btn btn-xs btn-default" data-match-again title="${__("Match the texts again with the records and aliases there are now; the file is read again only if it or its mapping changed")}">${__("Match Again")}</button>
				<div class="right" data-actions></div>
			</div>
			<div data-table>${this.loading()}</div></section>`);
		this.$main.empty().append($panel);
		$panel.find("[data-state]").on("click", (e) => {
			f.state = String($(e.currentTarget).data("state"));
			this.render_matching();
		});
		$panel.find("#os-match-kind").on("change", (e) => {
			f.match_for = e.target.value;
			this.render_matching();
		});
		const h = this.cache.overview.header;
		$panel.find("[data-match-again]").prop("disabled", h.locked || !h.can_write).on("click", () => this.run_action("match", __("Matching...")));
		const draw = (d) => this.draw_matching($panel, d);
		this.cache.matches = this.cache.matches || {};
		if (this.cache.matches[key]) return draw(this.cache.matches[key]);
		this.call("review.get_matches", f)
			.then((d) => {
				this.cache.matches[key] = d;
				if (this.section === "matching" && JSON.stringify(f) === key) draw(d);
			})
			.catch(() => $panel.find("[data-table]").html(this.error(__("Matches could not be loaded."), () => this.render_matching())));
	}

	draw_matching($panel, d) {
		const editable = !d.locked && d.can_write;
		if (!d.matches.length) {
			$panel.find("[data-table]").html(this.empty(__("Nothing here"), this.matching_filter.state === "open" ? __("Every text of the file is linked or decided.") : __("No lines fit this filter.")));
			return;
		}
		$panel.find("[data-table]").html(this.match_table(d.matches, { selectable: editable }) + (editable ? "" : `<p class="os-note">${d.locked ? __("The import is locked. Reopen it in the import form to change matches.") : __("You can't change this import.")}</p>`));
		if (!editable) return;
		const $actions = $panel.find("[data-actions]").html(`
			<span class="muted" data-selected>${__("{0} selected", [0])}</span>
			<button class="btn btn-xs btn-primary" data-decide="Confirmed" disabled>${__("Confirm")}</button>
			<button class="btn btn-xs btn-default" data-choose disabled>${__("Choose Record")}</button>
			<button class="btn btn-xs btn-default" data-decide="Rejected" disabled>${__("Reject")}</button>
			<button class="btn btn-xs btn-default" data-decide="Left Unmatched" disabled>${__("Leave Unmatched")}</button>`);
		const selected = () => $panel.find("input[data-match]:checked").map((_, el) => String($(el).data("match"))).get();
		const update = () => {
			const n = selected().length;
			$actions.find("[data-selected]").text(__("{0} selected", [n]));
			$actions.find("button").prop("disabled", !n || this.busy);
		};
		$panel.find("input[data-match]").on("change", update);
		$panel.find("input[data-all]").on("change", (e) => {
			$panel.find("input[data-match]").prop("checked", e.target.checked);
			update();
		});
		$actions.find("[data-decide]").on("click", (e) => this.decide(selected(), String($(e.currentTarget).data("decide"))));
		$actions.find("[data-choose]").on("click", () => {
			const names = selected();
			const lines = d.matches.filter((m) => names.includes(m.name));
			const kinds = [...new Set(lines.map((m) => m.match_for))];
			if (kinds.length > 1) {
				frappe.msgprint(__("Choose a record for lines of one kind at a time (Style, Team, Color or Size)."));
				return;
			}
			const choices = alternatives(lines[0]);
			const dialog = new frappe.ui.Dialog({
				title: __("Choose {0}", [__(kinds[0])]),
				fields: [
					{ fieldtype: "HTML", options: `<p>${__("Text in file")}: <b>${esc(lines.map((m) => m.text_in_file).join(", "))}</b></p>${lines[0].reason ? `<p class="text-muted">${esc(lines[0].reason)}</p>` : ""}
						${choices.length ? `<div class="os-choices" role="group" aria-label="${__("Suggested records")}"><span class="muted">${__("Suggested")}:</span>
							${choices.map((c) => `<button type="button" class="btn btn-xs btn-default" data-choice="${esc(c)}">${esc(c)}</button>`).join("")}</div>` : ""}` },
					{ fieldname: "link", fieldtype: "Link", options: kinds[0], label: __(kinds[0]), reqd: 1, default: lines[0].proposed },
				],
				primary_action_label: __("Confirm"),
				primary_action: (values) => {
					dialog.hide();
					this.decide(names, "Confirmed", values.link);
				},
			});
			dialog.show();
			dialog.$wrapper.find("[data-choice]").on("click", (e) => dialog.set_value("link", String($(e.currentTarget).data("choice"))));
		});
	}

	match_table(matches, { selectable }) {
		if (!matches.length) return `<div class="os-empty">${__("No matching lines.")}</div>`;
		return `<div class="os-table-wrap"><table class="os-table stack"><thead><tr>
			${selectable ? `<th style="width:28px"><input type="checkbox" data-all aria-label="${__("Select all")}"></th>` : ""}
			<th>${__("Kind")}</th><th>${__("Text in File")}</th><th>${__("Proposed Record")}</th><th>${__("Match")}</th><th>${__("Decision")}</th><th>${__("Why")}</th><th class="num">${__("Rows")}</th></tr></thead>
			<tbody>${matches
				.map(
					(m) => `<tr>
					${selectable ? `<td class="no-label"><input type="checkbox" data-match="${esc(m.name)}" aria-label="${__("Select {0}", [esc(m.text_in_file)])}"></td>` : ""}
					<td data-label="${__("Kind")}">${esc(__(m.match_for))}</td>
					<td class="code" data-label="${__("Text in File")}">${esc(m.text_in_file)}${m.normalized_text ? `<span class="sub mono">${esc(m.normalized_text)}</span>` : ""}</td>
					<td data-label="${__("Proposed Record")}">${m.proposed ? esc(m.proposed) : `<span class="muted">${__("None")}</span>`}${alternatives(m).length ? `<span class="sub">${__("Also")}: ${esc(alternatives(m).join(", "))}</span>` : ""}</td>
					<td data-label="${__("Match")}">${esc(__(m.category || ""))}${m.method ? `<span class="sub">${esc(m.method)}</span>` : ""}</td>
					<td data-label="${__("Decision")}">${pill(m.decision)}${m.decided_by ? `<span class="sub">${esc(m.decided_by)}</span>` : ""}</td>
					<td class="wrap" data-label="${__("Why")}">${esc(m.reason) || "<span class='muted'>—</span>"}</td>
					<td class="num" data-label="${__("Rows")}">${num(m.rows)}</td></tr>`
				)
				.join("")}</tbody></table></div>`;
	}

	decide(names, decision, link) {
		if (!names.length || this.busy) return;
		this.busy = true;
		frappe
			.call({
				method: "run_doc_method",
				args: { dt: "Customer Order Import", dn: this.name, method: "decide_matches", args: { names, decision, link: link || null } },
				freeze: true,
				freeze_message: __("Saving..."),
			})
			.then((r) => {
				const done = (r.message || {}).decided || 0;
				frappe.show_alert({ message: __("{0} lines: {1}.", [done, __(decision)]), indicator: "green" });
				return this.refresh_after_change();
			})
			.always(() => (this.busy = false));
	}

	// ------------------------------------------------------------ validation

	render_validation() {
		const f = this.validation_filter;
		f.start = f.start || 0;
		const $el = $(`<div>
			${this.checks_stale_note() ? `<div class="os-banner orange"><div class="grow">${__("These checks were worked out now and differ from the ones saved on the import.")}</div>
				<button class="btn btn-xs btn-default" data-refresh>${__("Refresh Validation")}</button></div>` : ""}
			<section class="os-panel">
				<div class="os-toolbar">
					<div class="os-seg" role="group" aria-label="${__("Severity")}" data-levels></div>
					<label class="sr-only" for="os-check-cat">${__("Category")}</label>
					<select id="os-check-cat">${options(["", "Reading", "Matching", "Checking the Order"], f.category, __("All categories"))}</select>
					<label class="sr-only" for="os-check-search">${__("Search checks")}</label>
					<input type="search" id="os-check-search" placeholder="${__("Search code, message or style")}" value="${esc(f.search)}">
					<div class="right muted" data-total></div>
				</div>
				<div data-list>${this.loading()}</div>
			</section></div>`);
		this.$main.empty().append($el);
		const load = () => {
			const key = JSON.stringify(f);
			this.cache.checks = this.cache.checks || {};
			const draw = (d) => {
				$el.find("[data-levels]").html(
					[["", __("All")], ["Critical", __("Critical")], ["Warning", __("Warnings")], ["Info", __("Info")]]
						.map(([v, l]) => `<button data-level="${v}" aria-pressed="${f.level === v}">${l} (${num(d.counts[v])})</button>`)
						.join("")
				);
				$el.find("[data-level]").on("click", (e) => {
					f.level = String($(e.currentTarget).data("level"));
					f.start = 0;
					load();
				});
				$el.find("[data-total]").text(d.total === d.counts[""] ? "" : __("{0} of {1}", [num(d.total), num(d.counts[""])]));
				$el.find("[data-list]").html(
					d.rows.length
						? this.checks_table(d.rows, { style: true }) + this.pager(d)
						: this.empty(__("No checks"), d.counts[""] ? __("No check fits these filters.") : __("Every check passed."))
				);
				this.bind_pager($el, d, (start) => {
					f.start = start;
					load();
				});
				this.bind_go($el.find("[data-list]"));
			};
			if (this.cache.checks[key]) return draw(this.cache.checks[key]);
			$el.find("[data-list]").html(this.loading());
			this.call("review.get_checks", { level: f.level, category: f.category, search: f.search, start: f.start, page_length: 100 })
				.then((d) => {
					this.cache.checks[key] = d;
					if (this.section === "validation" && JSON.stringify(f) === key) draw(d);
				})
				.catch(() => $el.find("[data-list]").html(this.error(__("Checks could not be loaded."), load)));
		};
		$el.find("#os-check-cat").on("change", (e) => {
			f.category = e.target.value;
			f.start = 0;
			load();
		});
		let timer;
		$el.find("#os-check-search").on("input", (e) => {
			clearTimeout(timer);
			timer = setTimeout(() => {
				f.search = e.target.value;
				f.start = 0;
				load();
			}, 250);
		});
		$el.find("[data-refresh]").on("click", () => this.refresh_validation());
		load();
	}

	checks_table(checks, { style }) {
		if (!checks.length) return `<div class="os-empty">${__("No checks.")}</div>`;
		return `<div class="os-table-wrap"><table class="os-table stack"><thead><tr>
			<th>${__("Severity")}</th><th>${__("Code")}</th><th>${__("Issue")}</th>${style ? `<th>${__("Style")}</th>` : ""}<th>${__("Where")}</th>
			<th class="num">${__("Expected")}</th><th class="num">${__("Actual")}</th></tr></thead>
			<tbody>${checks
				.map(
					(c) => `<tr>
					<td data-label="${__("Severity")}">${pill(level_word(c.level), OS_TONE[c.level])}</td>
					<td class="mono" data-label="${__("Code")}">${esc(c.issue_code)}</td>
					<td class="wrap" data-label="${__("Issue")}"><strong style="font-weight:500">${esc(c.area || "")}</strong>${c.area ? " · " : ""}${esc(c.message)}${c.action ? `<span class="sub">${__("Resolution")}: ${esc(c.action)}</span>` : ""}</td>
					${style ? `<td data-label="${__("Style")}">${c.style ? `<button class="btn btn-xs btn-default mono" data-style="${esc(c.style)}" data-row="${cint(c.item_row) || ""}" title="${__("Open the style at Row #{0}", [c.item_row || ""])}">${esc(c.style)}</button>` : "<span class='muted'>—</span>"}</td>` : ""}
					<td data-label="${__("Where")}">${[esc([c.sheet, c.cell].filter(Boolean).join(" ")), c.item_row ? `<span class="muted">${__("Row #{0}", [c.item_row])}</span>` : ""].filter(Boolean).join("<br>") || "<span class='muted'>—</span>"}</td>
					<td class="num" data-label="${__("Expected")}">${esc(c.expected) || "<span class='muted'>—</span>"}</td>
					<td class="num" data-label="${__("Actual")}">${esc(c.actual) || "<span class='muted'>—</span>"}</td></tr>`
				)
				.join("")}</tbody></table></div>`;
	}

	refresh_validation() {
		if (this.busy) return;
		this.busy = true;
		frappe
			.call({ method: "run_doc_method", args: { dt: "Customer Order Import", dn: this.name, method: "validate_import" }, freeze: true, freeze_message: __("Checking...") })
			.then((r) => {
				const m = r.message || {};
				frappe.show_alert({ message: __("Checked: {0} critical, {1} warnings.", [m.errors || 0, m.warnings || 0]), indicator: m.errors ? "red" : "green" });
				return this.refresh_after_change();
			})
			.always(() => (this.busy = false));
	}

	edit_order() {
		// Customer, PO and dates as read can be corrected here; the import saves them with its own rules.
		const h = this.cache.overview.header;
		const dialog = new frappe.ui.Dialog({
			title: __("Edit Order Details"),
			fields: [
				{ fieldname: "customer", fieldtype: "Link", options: "Customer", label: __("Customer"), reqd: 1, default: h.customer },
				{ fieldname: "customer_po_number", fieldtype: "Data", label: __("Customer PO Number"), reqd: 1, default: h.customer_po_number },
				{ fieldtype: "Column Break" },
				{ fieldname: "order_date", fieldtype: "Date", label: __("Order Date"), reqd: 1, default: h.order_date },
				{ fieldname: "ship_date", fieldtype: "Date", label: __("Delivery Date"), default: h.ship_date },
			],
			primary_action_label: __("Save"),
			primary_action: (values) => {
				const changed = {};
				["customer", "customer_po_number", "order_date", "ship_date"].forEach((k) => {
					if ((values[k] || null) !== (h[k] || null)) changed[k] = values[k] || null;
				});
				if (!Object.keys(changed).length) return dialog.hide();
				dialog.get_primary_btn().prop("disabled", true);
				frappe
					.xcall("frappe.client.set_value", { doctype: "Customer Order Import", name: this.name, fieldname: changed })
					.then(() => {
						dialog.hide();
						frappe.show_alert({ message: __("Saved. The checks below are worked out again."), indicator: "green" });
						return this.refresh_after_change();
					})
					.catch(() => dialog.get_primary_btn().prop("disabled", false));
			},
		});
		dialog.show();
	}

	run_action(action, message) {
		if (this.busy) return Promise.resolve();
		this.busy = true;
		return frappe
			.call({ method: OS_API + "customer_order_import.run_action", args: { name: this.name, action }, freeze: true, freeze_message: message })
			.then((r) => {
				const m = r.message || {};
				if (m.done) {
					frappe.show_alert({ message: action === "match" ? __("Matched again.") : __("The file was read again."), indicator: "green" });
					return this.refresh_after_change();
				}
				frappe.msgprint(m.message || __("The file is being read in the background."));
				frappe.realtime.on("customer_order_import", (data) => data && data.name === this.name && this.refresh_after_change());
			})
			.always(() => (this.busy = false));
	}

	reanalyze() {
		const h = this.cache.overview && this.cache.overview.header;
		if (!h || h.locked || !h.can_write) {
			frappe.msgprint(h && h.locked ? __("The import is {0}. Reopen it in the import form first.", [__(h.status)]) : __("You can't change this import."));
			return;
		}
		frappe.confirm(__("Read the Excel file again? Rows are read afresh; links and decisions you made on rows that are still the same are kept."), () =>
			this.run_action("analyze", __("Reading the file..."))
		);
	}

	// ------------------------------------------------------------ generation

	render_generation() {
		const o = this.cache.overview;
		const r = o.readiness;
		const tone = OS_TONE[r.state];
		const explain = {
			"Ready for Generation": __("Every check passed. A Draft Customer Order can be made."),
			"Review Required": r.can_generate ? __("No critical checks; {0} warnings should be reviewed before making the order.", [r.warnings]) : __("Approve the import in the import form first."),
			"Generation Blocked": __("The Customer Order can't be made until the items marked ✕ are solved."),
			"Already Generated": __("Customer Order {0} was made from this import.", [esc(r.customer_order)]),
		}[r.state];
		const failed = o.header.status === "Failed" && !r.customer_order && o.header.error;
		const $el = $(`<div>
			${failed ? `<div class="os-banner red" role="alert"><div class="grow"><div class="os-state">${__("The last Generate failed")}</div>
				<div>${esc(o.header.error)}</div><div class="muted">${__("Nothing was kept. Correct the cause, then generate again.")}</div></div></div>` : ""}
			<div class="os-banner ${tone}" role="status"><div class="grow"><div class="os-state">${esc(__(r.state))}</div><div>${explain}</div></div>
				${r.state === "Already Generated" ? `<a class="btn btn-sm btn-default" href="/app/customer-order/${encodeURIComponent(r.customer_order)}">${__("Open {0}", [esc(r.customer_order)])}</a>` : ""}
			</div>
			<div class="os-cols">
				<section class="os-panel"><header><h3>${__("Checks Before Generating")}</h3></header><div class="body">${this.checklist(r)}</div></section>
				<section class="os-panel"><header><h3>${r.customer_order ? __("Customer Order") : __("What Will Be Made")}</h3></header><div class="body os-confirm">
					<table><tbody>
						<tr><td>${__("Customer")}</td><td>${esc(o.header.customer_name || o.header.customer) || "—"}</td></tr>
						<tr><td>${__("Customer PO")}</td><td>${esc(o.header.customer_po_number) || "—"}</td></tr>
						<tr><td>${__("Styles")}</td><td>${num(o.metrics.styles)}</td></tr>
						<tr><td>${__("Rows")}</td><td>${num(o.metrics.rows)}</td></tr>
						<tr><td>${__("Total Quantity")}</td><td>${num(o.metrics.qty)}</td></tr>
						${r.customer_order ? "" : `<tr><td>${__("Status after making")}</td><td>${__("Draft (you confirm it in the Customer Order)")}</td></tr>`}
						${r.customer_order ? `<tr><td>${__("Customer Order")}</td><td><a href="/app/customer-order/${encodeURIComponent(r.customer_order)}">${esc(r.customer_order)}</a> · ${esc(__(r.customer_order_status || ""))}</td></tr>` : ""}
					</tbody></table>
					<div style="margin-top:12px">
						<button class="btn btn-primary btn-sm" data-generate ${r.can_generate ? "" : "disabled aria-disabled='true'"}>${failed ? __("Try Again") : __("Generate Draft Customer Order")}</button>
						${r.can_generate ? "" : `<div class="muted" style="margin-top:6px">${r.state === "Already Generated" ? __("Already made; it can't be made twice.") : __("Not available until the checks pass.")}</div>`}
					</div>
				</div></section>
			</div>
			<p class="os-note">${__("This page shows the server's checks; Generate checks everything again when it runs.")}</p></div>`);
		this.$main.empty().append($el);
		$el.find("[data-generate]").on("click", () => this.confirm_generate());
	}

	confirm_generate() {
		const o = this.cache.overview;
		if (!o || !o.readiness.can_generate || this.busy) return;
		const h = o.header;
		const dialog = new frappe.ui.Dialog({
			title: __("Generate Draft Customer Order"),
			fields: [
				{
					fieldtype: "HTML",
					options: `<div class="os os-confirm"><table><tbody>
						<tr><td>${__("Customer")}</td><td><b>${esc(h.customer_name || h.customer)}</b></td></tr>
						<tr><td>${__("Customer PO")}</td><td><b>${esc(h.customer_po_number)}</b></td></tr>
						<tr><td>${__("Styles")}</td><td>${num(o.metrics.styles)}</td></tr>
						<tr><td>${__("Total Quantity")}</td><td><b>${num(o.metrics.qty)}</b></td></tr>
						${o.metrics.warnings ? `<tr><td>${__("Warnings")}</td><td>${pill(__("{0} warnings", [o.metrics.warnings]), "orange")}</td></tr>` : ""}
					</tbody></table>
					<p style="margin-top:12px">${__("A Customer Order will be made as <b>Draft</b>. It is not confirmed or submitted; you check and confirm it yourself. Every check is run again on the server first.")}</p></div>`,
				},
				{ fieldname: "confirm", fieldtype: "Check", label: __("I have reviewed this order") },
			],
			primary_action_label: __("Create Draft Customer Order"),
			primary_action: (values) => {
				if (!values.confirm) {
					frappe.msgprint(__("Tick 'I have reviewed this order' to continue."));
					return;
				}
				dialog.get_primary_btn().prop("disabled", true);
				dialog.hide();
				this.generate();
			},
		});
		dialog.show();
	}

	generate() {
		if (this.busy) return; // a second click while the first runs does nothing
		this.busy = true;
		this.page.btn_primary.prop("disabled", true);
		this.$main.find("[data-generate]").prop("disabled", true).text(__("Generating..."));
		frappe
			.call({
				method: OS_API + "generation.generate",
				args: { name: this.name },
				freeze: true,
				freeze_message: __("Making the Draft Customer Order..."),
			})
			.then((r) => {
				const result = r.message;
				if (result && typeof result === "object" && result.blocked) {
					frappe.show_alert({ message: __("Not generated: {0}", [result.code]), indicator: "red" });
				} else if (result) {
					frappe.show_alert({ message: __("Customer Order {0} made as Draft.", [result]), indicator: "green" }, 10);
				}
			})
			.always(() => {
				this.busy = false;
				this.refresh_after_change().then(() => this.go("generation"));
			});
	}

	// ------------------------------------------------------------ states

	loading(text) {
		return `<div class="os-loading" role="status">${text || __("Loading...")}</div>`;
	}

	empty(title, text) {
		return `<div class="os-empty"><strong>${title}</strong>${text || ""}</div>`;
	}

	error(text, retry) {
		const id = "os-retry-" + Math.random().toString(36).slice(2);
		setTimeout(() => $("#" + id).on("click", retry));
		return `<div class="os-empty" role="alert"><strong>${text}</strong><button class="btn btn-xs btn-default" id="${id}" style="margin-top:8px">${__("Try Again")}</button></div>`;
	}
}

// ---------------------------------------------------------------- helpers

function esc(v) {
	return frappe.utils.escape_html(v == null ? "" : String(v));
}

function num(v) {
	return v == null || v === "" ? "" : format_number(v, null, Number.isInteger(+v) ? 0 : 2);
}

function fmt_date(v) {
	return v ? esc(frappe.datetime.str_to_user(v)) : "";
}

function pill(text, tone) {
	if (!text) return "";
	return `<span class="os-pill ${tone || OS_TONE[text] || "gray"}">${esc(__(text))}</span>`;
}

function is_critical(c) {
	return c.level === "Critical" || c.level === "Error";
}

function level_word(level) {
	return level === "Error" ? "Critical" : level;
}

function options(values, selected, blank) {
	return values.map((v) => `<option value="${esc(v)}" ${v === selected ? "selected" : ""}>${v ? esc(__(v)) : esc(blank)}</option>`).join("");
}

function alternatives(line) {
	// Records the matcher also found for this text, in its own order ("A (85), B (80)" or "A, B").
	return (line.alternatives || "")
		.split(/[,;\n]/)
		.map((t) => t.replace(/\s*\(.*?\)\s*$/, "").trim())
		.filter((t) => t && t !== line.proposed)
		.slice(0, 8);
}
