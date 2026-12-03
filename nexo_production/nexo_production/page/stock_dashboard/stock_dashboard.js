// Stock Dashboard: stock value and trend, stock in / out, money in each production store, warehouses,
// item groups, reorder alerts, material short for Work Orders, slow / dead stock and latest movements.
frappe.pages["stock-dashboard"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Stock Dashboard"), single_column: true });
	const C = { in: "#2a78d6", out: "#eb6834", value: "#25826b", bar: "#2a78d6" };
	const ST = { good: "#16a34a", warn: "#d97706", bad: "#dc2626" };
	const BLUE = "42, 120, 214"; // sequential ramp for stock age: light = moved recently, dark = old
	const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
	const num = (v, d = 0) => format_number(v || 0, null, d);
	let currency = frappe.defaults.get_default("currency");
	const money = (v) => format_currency(v || 0, currency, 0);
	const short_money = (v) => {
		const a = Math.abs(v || 0);
		if (a >= 1e7) return `${(v / 1e7).toFixed(2)} Cr`;
		if (a >= 1e5) return `${(v / 1e5).toFixed(1)} Lac`;
		return num(v);
	};
	const qty = (v, uom) => `${num(v, v % 1 ? (Math.abs(v) < 100 ? 2 : 1) : 0)} <span class="text-muted">${esc(uom || "")}</span>`;
	const day = (d) => (d ? frappe.datetime.str_to_user(d) : "");
	let state = { period: "30", from: null, to: null, company: "", warehouse: "", item_group: "" };

	const $root = $(`<div class="sdx">
		<style>
			.sdx { padding: 6px 0 40px; --gap: 14px; }
			.sdx-filters { display: flex; flex-wrap: wrap; gap: 10px; align-items: end; margin-bottom: 16px; }
			.sdx-filters label { display: block; font-size: 11px; color: var(--text-muted); margin-bottom: 3px; text-transform: uppercase; font-weight: 600; }
			.sdx-filters select, .sdx-filters input { height: 32px; padding: 4px 8px; border-radius: 6px; border: 1px solid var(--border-color);
				background: var(--control-bg, var(--card-bg)); color: var(--text-color); min-width: 140px; max-width: 220px; }
			.sdx-period { display: inline-flex; border: 1px solid var(--border-color); border-radius: 6px; overflow: hidden; }
			.sdx-period button { border: 0; background: var(--card-bg); color: var(--text-color); padding: 6px 12px; font-size: 13px; cursor: pointer; }
			.sdx-period button + button { border-left: 1px solid var(--border-color); }
			.sdx-period button.on { background: var(--primary); color: #fff; }
			.sdx-updated { margin-left: auto; color: var(--text-muted); font-size: 12px; }
			.sdx-row { display: grid; gap: var(--gap); margin-bottom: var(--gap); }
			.sdx-k4 { grid-template-columns: repeat(4, 1fr); }
			.sdx-2 { grid-template-columns: 3fr 2fr; }
			.sdx-2e { grid-template-columns: 1fr 1fr; }
			@media (max-width: 1100px) { .sdx-k4 { grid-template-columns: repeat(2, 1fr); } .sdx-2, .sdx-2e { grid-template-columns: 1fr; } }
			.sdx-card { background: var(--card-bg); border: 1px solid var(--border-color); border-radius: 12px; padding: 14px 16px; min-width: 0; }
			.sdx-card h4 { margin: 0; font-size: 15px; font-weight: 600; }
			.sdx-card .sub { color: var(--text-muted); font-size: 12px; margin: 2px 0 10px; }
			.sdx-kpi .lbl { color: var(--text-muted); font-size: 12px; font-weight: 600; text-transform: uppercase; letter-spacing: .3px; }
			.sdx-kpi .val { font-size: 28px; font-weight: 700; line-height: 1.15; margin-top: 4px; color: var(--text-color); }
			.sdx-kpi .foot { display: flex; justify-content: space-between; align-items: end; margin-top: 6px; font-size: 12px; color: var(--text-muted); gap: 6px; }
			.sdx-kpi.click { cursor: pointer; } .sdx-kpi.click:hover { border-color: var(--primary); }
			.sdx-delta.up { color: ${ST.good}; font-weight: 600; } .sdx-delta.down { color: ${ST.bad}; font-weight: 600; } .sdx-delta.flat { font-weight: 600; }
			.sdx-units { display: flex; flex-wrap: wrap; gap: 8px; margin: -4px 0 14px; }
			.sdx-units span { background: var(--card-bg); border: 1px solid var(--border-color); border-radius: 16px; padding: 4px 12px; font-size: 13px; }
			.sdx-t { width: 100%; border-collapse: collapse; font-size: 13px; }
			.sdx-t th { font-size: 11px; color: var(--text-muted); text-transform: uppercase; font-weight: 600; padding: 6px 8px;
				border-bottom: 1px solid var(--border-color); text-align: right; white-space: nowrap; }
			.sdx-t td { padding: 7px 8px; border-bottom: 1px solid var(--border-color); text-align: right; white-space: nowrap; color: var(--text-color); }
			.sdx-t .l { text-align: left; }
			.sdx-t tr.click { cursor: pointer; } .sdx-t tr.click:hover td { background: var(--subtle-fg, rgba(0,0,0,.03)); }
			.sdx-badge { display: inline-block; padding: 1px 8px; border-radius: 10px; font-size: 12px; font-weight: 600; border: 1px solid; }
			.sdx-bars .row { display: grid; grid-template-columns: minmax(110px, 1.2fr) 2fr auto; gap: 10px; align-items: center; padding: 5px 0; font-size: 13px; }
			.sdx-bars .name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
			.sdx-bars .track { height: 10px; border-radius: 0 4px 4px 0; overflow: hidden; }
			.sdx-bars .track span { display: block; height: 100%; border-radius: 0 4px 4px 0; }
			.sdx-bars .row.click { cursor: pointer; } .sdx-bars .row.click:hover .name { color: var(--primary); }
			.sdx-pipe { display: flex; align-items: stretch; gap: 6px; overflow-x: auto; padding-bottom: 4px; }
			.sdx-step { flex: 1 0 128px; border: 1px solid var(--border-color); border-radius: 10px; padding: 10px 12px; cursor: pointer; position: relative; }
			.sdx-step:hover { border-color: var(--primary); }
			.sdx-step .op { font-weight: 600; font-size: 13px; }
			.sdx-step .v { font-size: 20px; font-weight: 700; margin: 4px 0 2px; }
			.sdx-step .q { font-size: 12px; color: var(--text-muted); }
			.sdx-step .fill { height: 6px; border-radius: 3px; background: var(--border-color); margin-top: 8px; overflow: hidden; }
			.sdx-step .fill span { display: block; height: 100%; background: ${C.value}; }
			.sdx-arrow { align-self: center; color: var(--text-muted); font-size: 16px; }
			.sdx-age { display: flex; height: 22px; border-radius: 4px; overflow: hidden; gap: 2px; margin: 4px 0 6px; }
			.sdx-age span { display: block; height: 100%; }
			.sdx-legend { display: flex; flex-wrap: wrap; gap: 12px; font-size: 12px; color: var(--text-muted); margin-top: 8px; }
			.sdx-legend i { display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: 5px; vertical-align: -1px; }
			.sdx-thumb { width: 30px; height: 30px; border-radius: 6px; object-fit: cover; vertical-align: middle; margin-right: 8px; background: var(--border-color); display: inline-block; }
			.sdx-empty { color: var(--text-muted); text-align: center; padding: 22px 0; font-size: 13px; }
			.sdx-ok { color: ${ST.good}; text-align: center; padding: 22px 0; font-size: 13px; font-weight: 600; }
		</style>
		<div class="sdx-filters">
			<div><label>${__("Period")}</label><div class="sdx-period">
				<button data-p="7">7 ${__("days")}</button><button data-p="30">30 ${__("days")}</button><button data-p="90">90 ${__("days")}</button>
				<button data-p="month">${__("This month")}</button></div></div>
			<div><label>${__("From")}</label><input type="date" class="f-from"></div>
			<div><label>${__("To")}</label><input type="date" class="f-to"></div>
			<div><label>${__("Company")}</label><select class="f-company"></select></div>
			<div><label>${__("Warehouse")}</label><select class="f-warehouse"><option value="">${__("All warehouses")}</option></select></div>
			<div><label>${__("Item Group")}</label><select class="f-group"><option value="">${__("All item groups")}</option></select></div>
			<div class="sdx-updated"></div>
		</div>
		<div class="sdx-row sdx-k4 k1"></div>
		<div class="sdx-row sdx-k4 k2"></div>
		<div class="sdx-units"></div>
		<div class="sdx-card" style="margin-bottom:14px"><h4>${__("Money in Production")}</h4>
			<div class="sub">${__("Stock value sitting in each operation's store, in route order. Click a step to see its stock.")}</div><div class="b-pipe"></div></div>
		<div class="sdx-row sdx-2">
			<div class="sdx-card"><h4>${__("Stock Value")}</h4><div class="sub">${__("Total stock value at the end of each day")}</div><div class="b-trend"></div></div>
			<div class="sdx-card"><h4>${__("By Item Group")}</h4><div class="sub">${__("Where the stock value is")}</div><div class="b-groups"></div></div>
		</div>
		<div class="sdx-row sdx-2">
			<div class="sdx-card"><h4>${__("Stock In and Out")}</h4><div class="sub">${__("Value received and issued per day")}</div><div class="b-inout"></div></div>
			<div class="sdx-card"><h4>${__("By Warehouse")}</h4><div class="sub">${__("Stock value per warehouse. Click to open its stock.")}</div><div class="b-wh"></div></div>
		</div>
		<div class="sdx-row sdx-2e">
			<div class="sdx-card"><h4>${__("Reorder Alerts")}</h4><div class="sub">${__("At or below the reorder level set on the Item")}</div><div class="b-reorder"></div></div>
			<div class="sdx-card"><h4>${__("Short for Work Orders")}</h4><div class="sub">${__("Material open Work Orders still need, more than what is in stock")}</div><div class="b-short"></div></div>
		</div>
		<div class="sdx-row sdx-2e">
			<div class="sdx-card"><h4>${__("Stock Age")}</h4><div class="sub">${__("Stock value by days since it last moved, and the biggest slow items (no movement for 60+ days)")}</div><div class="b-age"></div></div>
			<div class="sdx-card"><h4>${__("Top 10 Items by Value")}</h4><div class="sub">${__("Where most of the money is")}</div><div class="b-top"></div></div>
		</div>
		<div class="sdx-card"><div style="display:flex;justify-content:space-between;align-items:start;gap:10px;flex-wrap:wrap">
			<div><h4>${__("Latest Stock Movements")}</h4><div class="sub">${__("Item wise: the last 25 times stock went in or out. Pick an item to see only its movements.")}</div></div>
			<div class="sdx-filters" style="margin:0"><div><label>${__("Item")}</label><input class="f-item" list="sdx-items" placeholder="${__("All items")}" style="min-width:220px"><datalist id="sdx-items"></datalist></div></div>
			</div><div class="b-recent"></div></div>
	</div>`).appendTo(page.body);

	page.set_primary_action(__("Refresh"), () => load(), "refresh");
	page.add_inner_button(__("Stock Balance"), () => frappe.set_route("query-report", "Stock Balance", filter_args()));
	page.add_inner_button(__("Stock Ledger"), () => frappe.set_route("query-report", "Stock Ledger", Object.assign(filter_args(), { from_date: state.from, to_date: state.to })));
	const filter_args = () => {
		const a = { company: state.company };
		if (state.warehouse) a.warehouse = state.warehouse;
		if (state.item_group) a.item_group = state.item_group;
		return a;
	};

	// ---------- filters
	function set_period(p) {
		state.period = p;
		state.to = frappe.datetime.get_today();
		state.from = p === "month" ? frappe.datetime.month_start() : frappe.datetime.add_days(state.to, -(cint(p) - 1));
		$root.find(".f-from").val(state.from);
		$root.find(".f-to").val(state.to);
		$root.find(".sdx-period button").removeClass("on").filter(`[data-p="${p}"]`).addClass("on");
		load();
	}
	$root.find(".sdx-period button").on("click", function () { set_period($(this).attr("data-p")); });
	$root.find(".f-from, .f-to").on("change", () => {
		state.from = $root.find(".f-from").val();
		state.to = $root.find(".f-to").val();
		$root.find(".sdx-period button").removeClass("on");
		load();
	});
	$root.find(".f-company").on("change", function () { state.company = $(this).val(); state.warehouse = ""; load_options(); });
	$root.find(".f-warehouse").on("change", function () { state.warehouse = $(this).val(); load(); });
	$root.find(".f-group").on("change", function () { state.item_group = $(this).val(); load(); });
	$root.find(".f-item").on("change", function () {
		frappe.call({
			method: "nexo_production.nexo_production.page.stock_dashboard.stock_dashboard.get_movements",
			args: { company: state.company, warehouse: state.warehouse, item_group: state.item_group, item_code: $(this).val() },
		}).then((r) => render_recent(r.message || []));
	});

	function load_options(first) {
		frappe.call("nexo_production.nexo_production.page.stock_dashboard.stock_dashboard.get_filter_options").then((r) => {
			const d = r.message;
			if (!state.company) state.company = d.company;
			$root.find(".f-company").html(d.companies.map((c) => `<option ${c === state.company ? "selected" : ""}>${esc(c)}</option>`).join(""));
			$root.find(".f-warehouse").html(`<option value="">${__("All warehouses")}</option>` + d.warehouses.map((w) => `<option value="${esc(w)}">${esc(w)}</option>`).join(""));
			if (first) $root.find(".f-group").append(d.item_groups.map((g) => `<option value="${esc(g)}">${esc(g)}</option>`).join(""));
			first ? set_period("30") : load();
		});
	}

	// ---------- data
	function load() {
		if (!state.company) return;
		frappe.call({
			method: "nexo_production.nexo_production.page.stock_dashboard.stock_dashboard.get_data",
			args: { company: state.company, warehouse: state.warehouse, item_group: state.item_group, from_date: state.from, to_date: state.to },
		}).then((r) => {
			const d = r.message;
			currency = d.currency || currency;
			render_kpis(d);
			render_units(d.units);
			render_pipeline(d.pipeline);
			render_trend(d.trend);
			render_bars(".b-groups", d.groups.map((g) => ({ name: g.group, value: g.value })), (n) => frappe.set_route("query-report", "Stock Balance", Object.assign(filter_args(), { item_group: n })));
			render_inout(d.trend);
			render_bars(".b-wh", d.warehouses.map((w) => ({ name: w.warehouse, value: w.value, note: `${w.items} ${__("items")}` })), (n) => frappe.set_route("query-report", "Stock Balance", Object.assign(filter_args(), { warehouse: n })));
			render_reorder(d.reorder);
			render_short(d.shortage);
			render_age(d.ageing, d.slow);
			render_top(d.top_items);
			render_recent(d.recent);
			$root.find("#sdx-items").html((d.item_list || []).map((i) => `<option value="${esc(i.code)}">${esc(i.name)}</option>`).join(""));
			$root.find(".sdx-updated").text(__("Updated {0}", [frappe.datetime.now_time().slice(0, 5)]));
		});
	}

	function delta(now, prev, good_when_up = true) {
		if (!prev) return now ? `<span class="sdx-delta flat">${__("new")}</span>` : `<span>–</span>`;
		const p = Math.round(((now - prev) * 100) / prev);
		const cls = p === 0 || good_when_up === null ? "flat" : (p > 0) === good_when_up ? "up" : "down";
		return `<span class="sdx-delta ${cls}">${p >= 0 ? "▲" : "▼"} ${Math.abs(p)}%</span>`;
	}

	function spark(values, color) {
		if (!values || values.length < 2) return "";
		const w = 90, h = 26, max = Math.max(...values), min = Math.min(...values), span = max - min || 1;
		const pts = values.map((v, i) => `${(i * w) / (values.length - 1)},${h - 2 - ((v - min) / span) * (h - 4)}`).join(" ");
		return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}"><polyline points="${pts}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/></svg>`;
	}

	function kpi(label, value, foot, extra = "", cls = "", attrs = "") {
		return `<div class="sdx-card sdx-kpi ${cls}" ${attrs}><div class="lbl">${label}</div><div class="val">${value}</div><div class="foot"><span>${foot}</span>${extra}</div></div>`;
	}

	function render_kpis(d) {
		const k = d.kpis, t = d.trend;
		const start = t.value[0] || 0, change = (t.value[t.value.length - 1] || 0) - start;
		const prev = __("vs previous {0} days", [d.period.days]);
		$root.find(".k1").html(
			kpi(__("Stock Value"), short_money(k.value), `<span class="sdx-delta flat">${change >= 0 ? "▲" : "▼"} ${short_money(Math.abs(change))}</span> ${__("in the period")}`, spark(t.value, C.value)) +
			kpi(__("Stock In"), short_money(k.in_value), `${delta(k.in_value, k.prev_in)} ${prev}`, spark(t.in, C.in)) +
			kpi(__("Stock Out"), short_money(k.out_value), `${delta(k.out_value, k.prev_out, null)} ${prev}`, spark(t.out, C.out)) +
			kpi(__("Money in Production"), short_money(k.wip_value), `${k.value ? Math.round((k.wip_value * 100) / k.value) : 0}% ${__("of all stock is in the operation stores")}`)
		);
		const flag = (n, c) => `<span style="color:${n ? c : ST.good}">${n ? "⚠ " : "✔ "}${num(n)}</span>`;
		$root.find(".k2").html(
			kpi(__("Items in Stock"), num(k.items), __("in {0} warehouses", [k.warehouses]) + (k.negative ? ` · <b style="color:${ST.bad}">${k.negative} ${__("negative")}</b>` : "")) +
			kpi(__("Reorder Alerts"), flag(k.reorder, ST.warn), k.out_of_stock ? `<b style="color:${ST.bad}">✖ ${k.out_of_stock} ${__("out of stock")}</b>` : __("none out of stock"), "", "click", `data-go=".b-reorder"`) +
			kpi(__("Short for Work Orders"), flag(k.shortage, ST.bad), __("items open Work Orders can't get"), "", "click", `data-go=".b-short"`) +
			kpi(__("Dead Stock"), short_money(k.dead_value), __("not moved for over 90 days"), "", "click", `data-go=".b-age"`)
		);
		$root.find(".sdx-kpi.click").on("click", function () {
			const el = $root.find($(this).attr("data-go"))[0];
			el && el.scrollIntoView({ behavior: "smooth", block: "center" });
		});
	}

	function render_units(units) {
		$root.find(".sdx-units").html(units.length ? `<span class="text-muted" style="border:0;padding-left:0">${__("In stock")}:</span>` +
			units.map((u) => `<span><b>${num(u.qty, u.qty % 1 ? 2 : 0)}</b> ${esc(u.uom)}</span>`).join("") : "");
	}

	function render_pipeline(rows) {
		const $el = $root.find(".b-pipe");
		if (!rows.length) return $el.html(`<div class="sdx-empty">${__("No stock in the operation stores.")}</div>`);
		const max = Math.max(...rows.map((r) => r.value), 1);
		$el.html(`<div class="sdx-pipe">${rows.map((r, i) => `${i ? `<div class="sdx-arrow">›</div>` : ""}
			<div class="sdx-step" data-wh="${esc(r.warehouse)}" title="${esc(r.warehouse)}">
				<div class="op">${esc(r.operation)}</div>
				<div class="v">${short_money(r.value)}</div>
				<div class="q">${r.qty.map((q) => qty(q.qty, q.uom)).join(" · ") || "–"}</div>
				<div class="fill"><span style="width:${(Math.max(r.value, 0) * 100) / max}%"></span></div>
			</div>`).join("")}</div>`);
		$el.find(".sdx-step").on("click", function () {
			frappe.set_route("query-report", "Stock Balance", Object.assign(filter_args(), { warehouse: $(this).attr("data-wh") }));
		});
	}

	function labels(t) {
		return t.labels.map((d) => frappe.datetime.str_to_user(d).slice(0, 5));
	}

	function render_trend(t) {
		const $el = $root.find(".b-trend").empty();
		if (!t.value.some((v) => v)) return $el.html(`<div class="sdx-empty">${__("No stock value yet.")}</div>`);
		new frappe.Chart($el[0], {
			type: "line",
			height: 250,
			colors: [C.value],
			data: { labels: labels(t), datasets: [{ name: __("Stock Value"), values: t.value }] },
			lineOptions: { regionFill: 1, hideDots: t.labels.length > 31 ? 1 : 0, dotSize: 3 },
			axisOptions: { xIsSeries: 1, xAxisMode: "tick" },
			tooltipOptions: { formatTooltipY: (v) => money(v) },
		});
	}

	function render_inout(t) {
		const $el = $root.find(".b-inout").empty();
		if (!t.in.some((v) => v) && !t.out.some((v) => v)) return $el.html(`<div class="sdx-empty">${__("No stock moved in this period.")}</div>`);
		new frappe.Chart($el[0], {
			type: "bar",
			height: 250,
			colors: [C.in, C.out],
			data: { labels: labels(t), datasets: [{ name: __("In"), values: t.in }, { name: __("Out"), values: t.out }] },
			barOptions: { spaceRatio: 0.35 },
			axisOptions: { xIsSeries: 1, xAxisMode: "tick" },
			tooltipOptions: { formatTooltipY: (v) => money(v) },
		});
	}

	function render_bars(sel, rows, on_click) {
		const $el = $root.find(sel);
		if (!rows.length) return $el.html(`<div class="sdx-empty">${__("No stock.")}</div>`);
		const max = Math.max(...rows.map((r) => r.value), 1);
		$el.html(`<div class="sdx-bars">${rows.map((r) => `<div class="row click" data-name="${esc(r.name)}" title="${esc(r.name)}: ${money(r.value)}">
			<div class="name">${esc(r.name)}${r.note ? `<div class="small text-muted">${esc(r.note)}</div>` : ""}</div>
			<div class="track"><span style="width:${Math.max((r.value * 100) / max, 1)}%; background:${C.bar}"></span></div>
			<div><b>${short_money(r.value)}</b></div></div>`).join("")}</div>`);
		$el.find(".row.click").on("click", function () { on_click($(this).attr("data-name")); });
	}

	function item_link(code, name) {
		return `<a href="/app/item/${encodeURIComponent(code)}"><b>${esc(code)}</b></a>${name && name !== code ? `<div class="small text-muted" style="max-width:220px;overflow:hidden;text-overflow:ellipsis">${esc(name)}</div>` : ""}`;
	}

	function render_reorder(rows) {
		const $el = $root.find(".b-reorder");
		if (!rows.length) return $el.html(`<div class="sdx-ok">✔ ${__("Nothing below its reorder level.")}</div>`);
		$el.html(`<div style="overflow-x:auto"><table class="sdx-t"><thead><tr><th class="l">${__("Item")}</th><th class="l">${__("Warehouse")}</th>
			<th>${__("In Stock")}</th><th>${__("Reorder Level")}</th><th>${__("Reorder Qty")}</th><th class="l">${__("Status")}</th></tr></thead><tbody>
			${rows.map((r) => {
				const out = r.qty <= 0;
				const c = out ? ST.bad : ST.warn;
				return `<tr><td class="l">${item_link(r.item_code, r.item_name)}</td><td class="l">${esc(r.warehouse)}</td>
					<td>${qty(r.qty, r.stock_uom)}</td><td>${num(r.level)}</td><td>${num(r.reorder_qty)}</td>
					<td class="l"><span class="sdx-badge" style="color:${c};border-color:${c}">${out ? "✖ " + __("Out of stock") : "⚠ " + __("Reorder")}</span></td></tr>`;
			}).join("")}</tbody></table></div>`);
	}

	function render_short(rows) {
		const $el = $root.find(".b-short");
		if (!rows.length) return $el.html(`<div class="sdx-ok">✔ ${__("Open Work Orders have all the material they need.")}</div>`);
		$el.html(`<div style="overflow-x:auto"><table class="sdx-t"><thead><tr><th class="l">${__("Item")}</th><th>${__("Needed")}</th>
			<th>${__("In Stock")}</th><th>${__("Short")}</th><th>${__("Work Orders")}</th></tr></thead><tbody>
			${rows.map((r) => `<tr><td class="l">${item_link(r.item_code, r.item_name)}</td><td>${qty(r.needed, r.stock_uom)}</td>
				<td>${qty(r.available, r.stock_uom)}</td><td><b style="color:${ST.bad}">${qty(r.short, r.stock_uom)}</b></td>
				<td><a href="#" class="wo" data-item="${esc(r.item_code)}">${num(r.work_orders)}</a></td></tr>`).join("")}</tbody></table></div>`);
		$el.find("a.wo").on("click", function (e) {
			e.preventDefault();
			frappe.set_route("List", "Work Order", { docstatus: 1, status: ["not in", ["Completed", "Stopped", "Closed"]] });
		});
	}

	function render_age(buckets, slow) {
		const $el = $root.find(".b-age");
		const total = buckets.reduce((s, b) => s + b.value, 0);
		if (!total) return $el.html(`<div class="sdx-empty">${__("No stock.")}</div>`);
		const shades = [0.25, 0.5, 0.75, 1];
		let html = `<div class="sdx-age">${buckets.map((b, i) => b.value > 0 ? `<span title="${esc(__(b.bucket))}: ${money(b.value)} · ${b.items} ${__("items")}" style="flex:${b.value}; background: rgba(${BLUE}, ${shades[i]})"></span>` : "").join("")}</div>
			<div class="sdx-legend">${buckets.map((b, i) => `<span><i style="background: rgba(${BLUE}, ${shades[i]})"></i>${esc(__(b.bucket))}: <b>${short_money(b.value)}</b> (${Math.round((b.value * 100) / total)}%)</span>`).join("")}</div>`;
		html += slow.length ? `<div style="overflow-x:auto;margin-top:12px"><table class="sdx-t"><thead><tr><th class="l">${__("Item")}</th><th class="l">${__("Warehouse")}</th>
			<th>${__("Qty")}</th><th>${__("Value")}</th><th>${__("Last Moved")}</th></tr></thead><tbody>
			${slow.map((r) => `<tr><td class="l">${item_link(r.item_code, r.item_name)}</td><td class="l">${esc(r.warehouse)}</td><td>${qty(r.qty, r.uom)}</td>
				<td>${money(r.value)}</td><td>${r.last_on ? `${day(r.last_on)}<div class="small" style="color:${r.age > 90 ? ST.bad : ST.warn}">${__("{0} days ago", [r.age])}</div>` : "–"}</td></tr>`).join("")}
			</tbody></table></div>` : `<div class="sdx-ok">✔ ${__("No slow stock: everything moved in the last 60 days.")}</div>`;
		$el.html(html);
	}

	function render_top(rows) {
		const $el = $root.find(".b-top");
		if (!rows.length) return $el.html(`<div class="sdx-empty">${__("No stock.")}</div>`);
		const total = rows.reduce((s, r) => s + r.value, 0);
		$el.html(`<div style="overflow-x:auto"><table class="sdx-t"><thead><tr><th class="l">${__("Item")}</th><th>${__("Qty")}</th>
			<th>${__("Value")}</th><th>${__("Share")}</th></tr></thead><tbody>
			${rows.map((r) => `<tr><td class="l" style="display:flex;align-items:center">${r.image ? `<img class="sdx-thumb" src="${esc(r.image)}">` : `<span class="sdx-thumb"></span>`}<div>${item_link(r.item_code, r.item_name)}</div></td>
				<td>${qty(r.qty, r.uom)}</td><td><b>${money(r.value)}</b></td><td>${Math.round((r.value * 100) / total)}%</td></tr>`).join("")}
			</tbody></table></div>`);
	}

	function render_recent(rows) {
		const $el = $root.find(".b-recent");
		if (!rows.length) return $el.html(`<div class="sdx-empty">${__("No stock movements.")}</div>`);
		$el.html(`<div style="overflow-x:auto"><table class="sdx-t"><thead><tr><th class="l">${__("Date")}</th><th class="l">${__("Item")}</th>
			<th class="l">${__("Warehouse")}</th><th class="l">${__("Type")}</th><th>${__("In")}</th><th>${__("Out")}</th><th>${__("Balance")}</th>
			<th>${__("Value")}</th><th class="l">${__("Entry")}</th></tr></thead><tbody>
			${rows.map((r) => {
				const inn = r.actual_qty > 0, c = inn ? C.in : C.out;
				return `<tr><td class="l">${day(r.posting_date)} <span class="text-muted">${esc(r.posting_time)}</span></td>
				<td class="l">${item_link(r.item_code, r.item_name)}</td><td class="l">${esc(r.warehouse)}</td><td class="l">${esc(__(r.purpose))}</td>
				<td>${inn ? `<b style="color:${c}">▲ ${qty(r.actual_qty, r.uom)}</b>` : "–"}</td>
				<td>${!inn ? `<b style="color:${c}">▼ ${qty(-r.actual_qty, r.uom)}</b>` : "–"}</td>
				<td>${qty(r.balance, r.uom)}</td>
				<td>${r.value >= 0 ? "" : "-"}${money(Math.abs(r.value))}</td>
				<td class="l"><a href="/app/${frappe.router.slug(r.voucher_type)}/${encodeURIComponent(r.voucher_no)}">${esc(r.voucher_no)}</a></td></tr>`;
			}).join("")}</tbody></table></div>`);
	}

	load_options(true);
};
