// Owner Dashboard: production, money and risk, with filters, period-over-period trends,
// order health forecast, operation pipeline, bottleneck aging, operators and working hours.
frappe.pages["owner-dashboard"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Owner Dashboard"), single_column: true });
	const STAGE_COLORS = { Cut: "#2a78d6", Stitched: "#eb6834", Packed: "#1baf7a" };
	const HEALTH = {
		"On track": { color: "#16a34a", icon: "✓" },
		"At risk": { color: "#d97706", icon: "⚠" },
		Late: { color: "#dc2626", icon: "✖" },
		Done: { color: "#2a78d6", icon: "✔" },
	};
	const BLUE = "42, 120, 214"; // sequential ramp: one hue, light to dark
	const currency = frappe.defaults.get_default("currency");
	const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
	const num = (v) => format_number(v || 0, null, 0);
	const money = (v) => format_currency(v || 0, currency, 0);
	const short_money = (v) => {
		const a = Math.abs(v || 0);
		if (a >= 1e7) return `${(v / 1e7).toFixed(1)} Cr`;
		if (a >= 1e5) return `${(v / 1e5).toFixed(1)} Lac`;
		return num(v);
	};
	let state = { period: "14", from: null, to: null, customer: "", order: "" };
	let timer = null;

	const $root = $(`<div class="odx">
		<style>
			.odx { padding: 6px 0 40px; --odx-gap: 14px; }
			.odx-filters { display: flex; flex-wrap: wrap; gap: 10px; align-items: end; margin-bottom: 16px; }
			.odx-filters label { display: block; font-size: 11px; color: var(--text-muted); margin-bottom: 3px; text-transform: uppercase; font-weight: 600; }
			.odx-filters select, .odx-filters input { height: 32px; padding: 4px 8px; border-radius: 6px; border: 1px solid var(--border-color);
				background: var(--control-bg, var(--card-bg)); color: var(--text-color); min-width: 140px; }
			.odx-period { display: inline-flex; border: 1px solid var(--border-color); border-radius: 6px; overflow: hidden; }
			.odx-period button { border: 0; background: var(--card-bg); color: var(--text-color); padding: 6px 12px; font-size: 13px; cursor: pointer; }
			.odx-period button + button { border-left: 1px solid var(--border-color); }
			.odx-period button.on { background: var(--primary); color: #fff; }
			.odx-updated { margin-left: auto; color: var(--text-muted); font-size: 12px; }
			.odx-row { display: grid; gap: var(--odx-gap); margin-bottom: var(--odx-gap); }
			.odx-k4 { grid-template-columns: repeat(4, 1fr); }
			.odx-2 { grid-template-columns: 3fr 2fr; }
			.odx-2e { grid-template-columns: 1fr 1fr; }
			@media (max-width: 1100px) { .odx-k4 { grid-template-columns: repeat(2, 1fr); } .odx-2, .odx-2e { grid-template-columns: 1fr; } }
			.odx-card { background: var(--card-bg); border: 1px solid var(--border-color); border-radius: 12px; padding: 14px 16px; min-width: 0; }
			.odx-card h4 { margin: 0; font-size: 15px; font-weight: 600; }
			.odx-card .sub { color: var(--text-muted); font-size: 12px; margin: 2px 0 10px; }
			.odx-kpi { cursor: default; }
			.odx-kpi .lbl { color: var(--text-muted); font-size: 12px; font-weight: 600; text-transform: uppercase; letter-spacing: .3px; }
			.odx-kpi .val { font-size: 28px; font-weight: 700; line-height: 1.15; margin-top: 4px; color: var(--text-color); }
			.odx-kpi .foot { display: flex; justify-content: space-between; align-items: end; margin-top: 6px; font-size: 12px; color: var(--text-muted); }
			.odx-delta.up { color: #16a34a; font-weight: 600; } .odx-delta.down { color: #dc2626; font-weight: 600; }
			.odx-risk { display: flex; gap: 18px; margin-top: 4px; }
			.odx-risk div { font-size: 26px; font-weight: 700; }
			.odx-risk span { display: block; font-size: 11px; color: var(--text-muted); font-weight: 600; text-transform: uppercase; }
			.odx-t { width: 100%; border-collapse: collapse; font-size: 13px; }
			.odx-t th { font-size: 11px; color: var(--text-muted); text-transform: uppercase; font-weight: 600; padding: 6px 8px;
				border-bottom: 1px solid var(--border-color); text-align: right; white-space: nowrap; }
			.odx-t td { padding: 8px; border-bottom: 1px solid var(--border-color); text-align: right; white-space: nowrap; color: var(--text-color); }
			.odx-t .l { text-align: left; }
			.odx-t tr.click { cursor: pointer; } .odx-t tr.click:hover td { background: var(--subtle-fg, rgba(0,0,0,.03)); }
			.odx-badge { display: inline-block; padding: 2px 8px; border-radius: 10px; font-size: 12px; font-weight: 600; border: 1px solid; }
			.odx-stack { display: inline-flex; width: 140px; height: 10px; border-radius: 5px; overflow: hidden; background: var(--border-color); gap: 2px; vertical-align: middle; }
			.odx-stack span { display: block; height: 100%; }
			.odx-hm td.c { width: 1%; min-width: 46px; text-align: center; font-size: 12px; border: 2px solid var(--card-bg); border-radius: 4px; }
			.odx-aging { display: flex; flex-direction: column; gap: 10px; }
			.odx-aging .name { display: flex; justify-content: space-between; font-size: 13px; margin-bottom: 3px; }
			.odx-aging .bar { display: flex; height: 16px; border-radius: 4px; overflow: hidden; gap: 2px; }
			.odx-legend { display: flex; flex-wrap: wrap; gap: 12px; font-size: 12px; color: var(--text-muted); margin-top: 10px; }
			.odx-legend i { display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: 5px; vertical-align: -1px; }
			.odx-ops .row { display: grid; grid-template-columns: 1fr 2fr auto; gap: 8px; align-items: center; padding: 5px 0; font-size: 13px; }
			.odx-ops .track { height: 8px; border-radius: 4px; background: var(--border-color); overflow: hidden; }
			.odx-ops .track span { display: block; height: 100%; background: #2a78d6; border-radius: 4px; }
			.odx-hours { display: grid; grid-template-columns: 36px repeat(24, 1fr); gap: 2px; font-size: 10px; color: var(--text-muted); }
			.odx-hours .cell { height: 18px; border-radius: 3px; }
			.odx-empty { color: var(--text-muted); text-align: center; padding: 24px 0; font-size: 13px; }
		</style>
		<div class="odx-filters">
			<div><label>${__("Period")}</label><div class="odx-period">
				<button data-p="1">${__("Today")}</button><button data-p="7">7 ${__("days")}</button><button data-p="14">14 ${__("days")}</button>
				<button data-p="30">30 ${__("days")}</button><button data-p="month">${__("This month")}</button></div></div>
			<div><label>${__("From")}</label><input type="date" class="f-from"></div>
			<div><label>${__("To")}</label><input type="date" class="f-to"></div>
			<div><label>${__("Customer")}</label><select class="f-customer"><option value="">${__("All customers")}</option></select></div>
			<div><label>${__("Order")}</label><select class="f-order"><option value="">${__("All open orders")}</option></select></div>
			<div class="odx-updated"></div>
		</div>
		<div class="odx-row odx-k4 k-prod"></div>
		<div class="odx-row odx-k4 k-money"></div>
		<div class="odx-card" style="margin-bottom:14px">
			<h4>${__("Order Health")}</h4>
			<div class="sub">${__("Forecast finish = pieces left ÷ last 7 days' packing per day. At risk = forecast after ship date, or nothing packed this week with a week to go.")}</div>
			<div class="b-orders"></div>
		</div>
		<div class="odx-row odx-2">
			<div class="odx-card"><h4>${__("Daily Output")}</h4><div class="sub">${__("Pieces cut, stitched and packed per day")}</div><div class="b-daily"></div></div>
			<div class="odx-card"><h4>${__("Bottleneck: Work Waiting")}</h4>
				<div class="sub">${__("Pieces waiting for each operation, by time since their last scan. Dark = waiting long. Click to see the bundles.")}</div><div class="b-aging"></div></div>
		</div>
		<div class="odx-card" style="margin-bottom:14px">
			<h4>${__("Operation Pipeline")}</h4>
			<div class="sub">${__("% of each order's Work Order quantity done at every operation, fabric steps included")}</div>
			<div class="b-pipe"></div>
		</div>
		<div class="odx-row odx-2e">
			<div class="odx-card"><h4>${__("Top Operators")}</h4><div class="sub">${__("Pieces scanned in the period")}</div><div class="b-ops"></div></div>
			<div class="odx-card"><h4>${__("Working Hours")}</h4><div class="sub">${__("Pieces scanned by day and hour: shows when the floor is busy or idle")}</div><div class="b-hours"></div></div>
		</div>
		<div class="odx-card"><h4>${__("Customers")}</h4><div class="sub">${__("Open order value and how much of it is packed")}</div><div class="b-cust"></div></div>
	</div>`).appendTo(page.body);

	page.set_primary_action(__("Refresh"), () => load(), "refresh");
	page.add_menu_item(__("Auto refresh every 5 minutes"), () => {
		if (timer) {
			clearInterval(timer);
			timer = null;
			frappe.show_alert(__("Auto refresh off"));
		} else {
			timer = setInterval(load, 5 * 60 * 1000);
			frappe.show_alert(__("Auto refresh on"));
		}
	});

	// ---------- filters
	const today = () => frappe.datetime.get_today();
	function set_period(p) {
		state.period = p;
		state.to = today();
		state.from = p === "month" ? frappe.datetime.month_start() : frappe.datetime.add_days(state.to, -(cint(p) - 1));
		$root.find(".f-from").val(state.from);
		$root.find(".f-to").val(state.to);
		$root.find(".odx-period button").removeClass("on").filter(`[data-p="${p}"]`).addClass("on");
		load();
	}
	$root.find(".odx-period button").on("click", function () { set_period($(this).attr("data-p")); });
	$root.find(".f-from, .f-to").on("change", () => {
		state.from = $root.find(".f-from").val();
		state.to = $root.find(".f-to").val();
		$root.find(".odx-period button").removeClass("on");
		load();
	});
	let all_orders = [];
	$root.find(".f-customer").on("change", function () {
		state.customer = $(this).val();
		state.order = "";
		fill_orders();
		load();
	});
	$root.find(".f-order").on("change", function () { state.order = $(this).val(); load(); });
	function fill_orders() {
		const list = all_orders.filter((o) => !state.customer || o.customer === state.customer);
		$root.find(".f-order").html(`<option value="">${__("All open orders")}</option>` +
			list.map((o) => `<option value="${esc(o.name)}">${esc(o.customer_po_number || o.name)} · ${esc(o.customer)}</option>`).join(""));
	}
	frappe.call("nexo_production.nexo_production.page.owner_dashboard.owner_dashboard.get_filter_options").then((r) => {
		const d = r.message || { customers: [], orders: [] };
		all_orders = d.orders;
		$root.find(".f-customer").append(d.customers.map((c) => `<option value="${esc(c)}">${esc(c)}</option>`).join(""));
		fill_orders();
	});

	// ---------- data
	function load() {
		frappe.call({
			method: "nexo_production.nexo_production.page.owner_dashboard.owner_dashboard.get_data",
			args: { from_date: state.from, to_date: state.to, customer: state.customer, customer_order: state.order },
		}).then((r) => {
			const d = r.message;
			render_kpis(d);
			render_orders(d.orders);
			render_daily(d.daily);
			render_aging(d.aging);
			render_pipeline(d.operations, d.orders);
			render_operators(d.operators);
			render_hours(d.heatmap);
			render_customers(d.customers);
			$root.find(".odx-updated").text(__("Updated {0}", [frappe.datetime.now_time().slice(0, 5)]));
		});
	}

	function delta(now, prev) {
		if (!prev) return now ? `<span class="odx-delta up">▲ ${__("new")}</span>` : `<span>–</span>`;
		const p = Math.round(((now - prev) * 100) / prev);
		return `<span class="odx-delta ${p >= 0 ? "up" : "down"}">${p >= 0 ? "▲" : "▼"} ${Math.abs(p)}%</span>`;
	}

	function spark(values, color) {
		if (!values || !values.length) return "";
		const w = 90, h = 26, max = Math.max(...values, 1);
		const pts = values.map((v, i) => `${(i * w) / Math.max(values.length - 1, 1)},${h - 2 - (v / max) * (h - 4)}`).join(" ");
		return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}"><polyline points="${pts}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/></svg>`;
	}

	function kpi(label, value, foot, extra = "") {
		return `<div class="odx-card odx-kpi"><div class="lbl">${label}</div><div class="val">${value}</div><div class="foot">${foot}${extra}</div></div>`;
	}

	function render_kpis(d) {
		const k = d.kpis;
		const series = Object.fromEntries(d.daily.series.map((s) => [s.name, s.values]));
		const prev_txt = __("vs previous {0} days", [d.period.days]);
		$root.find(".k-prod").html(
			["cut", "stitched", "packed"].map((s) => {
				const name = s.charAt(0).toUpperCase() + s.slice(1);
				return kpi(__("Pieces {0}", [__(name)]), num(k[s].now),
					`<span>${delta(k[s].now, k[s].prev)} ${prev_txt}</span>`, spark(series[name], STAGE_COLORS[name]));
			}).join("") +
			kpi(__("Packed Value"), short_money(k.packed_value.now), `<span>${delta(k.packed_value.now, k.packed_value.prev)} ${prev_txt}</span>`)
		);
		const packed_pct = k.order_value ? Math.round(((k.order_value - k.open_value) * 100) / k.order_value) : 0;
		$root.find(".k-money").html(
			kpi(__("Open Order Value"), short_money(k.order_value), `<span>${packed_pct}% ${__("packed")} · ${short_money(k.open_value)} ${__("to go")}</span>`) +
			kpi(__("Money in Production (WIP)"), short_money(k.wip_value), `<span>${__("stock value in the operation stores")}</span>`) +
			kpi(__("Open Orders"), num(k.open_orders), `<span>${__("Confirmed or in production")}</span>`) +
			`<div class="odx-card odx-kpi"><div class="lbl">${__("Delivery Risk")}</div><div class="odx-risk">
				<div style="color:${HEALTH["At risk"].color}">${HEALTH["At risk"].icon} ${k.at_risk}<span>${__("At risk")}</span></div>
				<div style="color:${HEALTH.Late.color}">${HEALTH.Late.icon} ${k.late}<span>${__("Late")}</span></div></div></div>`
		);
	}

	function badge(h) {
		const s = HEALTH[h] || HEALTH["On track"];
		return `<span class="odx-badge" style="color:${s.color}; border-color:${s.color}">${s.icon} ${__(h)}</span>`;
	}

	function render_orders(orders) {
		if (!orders.length) return $root.find(".b-orders").html(`<div class="odx-empty">${__("No open orders for these filters.")}</div>`);
		const order = { Late: 0, "At risk": 1, "On track": 2, Done: 3 };
		const rows = [...orders].sort((a, b) => order[a.health] - order[b.health]).map((o) => {
			const seg = (v, c) => `<span title="${num(v)}" style="width:${o.qty ? Math.min((v * 100) / o.qty, 100) : 0}%; background:${c}"></span>`;
			const ship = o.ship_date ? frappe.datetime.str_to_user(o.ship_date) : "";
			const left = o.days_left == null ? "" : o.days_left < 0 ? `<b style="color:${HEALTH.Late.color}">${__("{0}d late", [-o.days_left])}</b>` : __("{0}d", [o.days_left]);
			const fc = o.forecast ? frappe.datetime.str_to_user(o.forecast) : o.health === "Done" ? "" : `<span class="text-muted">${__("no packing yet")}</span>`;
			return `<tr class="click" data-name="${esc(o.name)}">
				<td class="l"><b>${esc(o.po || o.name)}</b><div class="text-muted small">${esc(o.customer)}</div></td>
				<td>${num(o.qty)}</td>
				<td class="l"><span class="odx-stack" title="${__("Cut")} ${num(o.cut)} · ${__("Stitched")} ${num(o.stitched)} · ${__("Packed")} ${num(o.packed)}">
					${seg(o.packed, STAGE_COLORS.Packed)}${seg(Math.max(o.stitched - o.packed, 0), STAGE_COLORS.Stitched)}${seg(Math.max(o.cut - o.stitched, 0), STAGE_COLORS.Cut)}</span>
					<span class="small text-muted" style="margin-left:6px">${num(o.cut)} / ${num(o.stitched)} / ${num(o.packed)}</span></td>
				<td><b>${o.complete}%</b></td>
				<td>${short_money(o.value)}</td>
				<td>${num(o.daily_rate)}</td>
				<td>${ship}<div class="small">${left}</div></td>
				<td>${fc}</td>
				<td>${badge(o.health)}</td></tr>`;
		}).join("");
		$root.find(".b-orders").html(`<div style="overflow-x:auto"><table class="odx-t"><thead><tr>
			<th class="l">${__("PO / Customer")}</th><th>${__("Qty")}</th><th class="l">${__("Cut / Stitched / Packed")}</th><th>${__("Done")}</th>
			<th>${__("Value")}</th><th>${__("Packed / day")}</th><th>${__("Ship Date")}</th><th>${__("Forecast Finish")}</th><th>${__("Health")}</th>
			</tr></thead><tbody>${rows}</tbody></table></div>
			<div class="odx-legend">${Object.entries(STAGE_COLORS).map(([n, c]) => `<span><i style="background:${c}"></i>${__(n)}</span>`).join("")}</div>`);
		$root.find(".b-orders tr.click").on("click", function () { frappe.set_route("Form", "Customer Order", $(this).attr("data-name")); });
	}

	function render_daily(daily) {
		const $el = $root.find(".b-daily").empty();
		if (!daily.series.some((s) => s.values.some((v) => v))) return $el.html(`<div class="odx-empty">${__("No pieces scanned in this period.")}</div>`);
		new frappe.Chart($el[0], {
			type: daily.labels.length > 1 ? "line" : "bar",
			height: 270,
			colors: daily.series.map((s) => STAGE_COLORS[s.name]),
			data: { labels: daily.labels, datasets: daily.series },
			lineOptions: { regionFill: 0, dotSize: 4 },
			axisOptions: { xIsSeries: 1, xAxisMode: "tick" },
			tooltipOptions: { formatTooltipY: (v) => `${num(v)} ${__("pcs")}` },
		});
	}

	function render_aging(aging) {
		const $el = $root.find(".b-aging");
		if (!aging.rows.length) return $el.html(`<div class="odx-empty">${__("Nothing waiting. The floor is clear.")}</div>`);
		const shades = [0.25, 0.5, 0.75, 1];
		const max = Math.max(...aging.rows.map((r) => r.qty), 1);
		$el.html(`<div class="odx-aging">${aging.rows.map((r) => `
			<div class="click-op" data-op="${esc(r.operation)}" style="cursor:pointer">
				<div class="name"><b>${esc(r.operation)}</b><span class="text-muted">${num(r.qty)} ${__("pcs")} · ${num(r.bundles)} ${__("bundles")}</span></div>
				<div class="bar" style="width:${Math.max((r.qty * 100) / max, 4)}%">${aging.buckets.map((b, i) => r[b] ? `<span title="${esc(b)}: ${num(r[b])} ${__("pcs")}" style="flex:${r[b]}; background: rgba(${BLUE}, ${shades[i]})"></span>` : "").join("")}</div>
			</div>`).join("")}</div>
			<div class="odx-legend">${aging.buckets.map((b, i) => `<span><i style="background: rgba(${BLUE}, ${shades[i]})"></i>${esc(b)}</span>`).join("")}</div>`);
		$el.find(".click-op").on("click", function () {
			frappe.set_route("List", "Bundle", { next_operation: $(this).attr("data-op"), status: ["in", ["Cut", "In Production"]] });
		});
	}

	function render_pipeline(ops, orders) {
		const $el = $root.find(".b-pipe");
		if (!ops.operations.length || !orders.length) return $el.html(`<div class="odx-empty">${__("No submitted Work Orders for these orders.")}</div>`);
		const cell = (v) => {
			if (v == null) return `<td class="c" style="color:var(--text-muted)">–</td>`;
			const a = 0.08 + (v / 100) * 0.82;
			return `<td class="c" title="${v}%" style="background: rgba(${BLUE}, ${a}); color:${v > 55 ? "#fff" : "var(--text-color)"}">${v}%</td>`;
		};
		$el.html(`<div style="overflow-x:auto"><table class="odx-t odx-hm"><thead><tr><th class="l">${__("Order")}</th>
			${ops.operations.map((o) => `<th style="text-align:center">${esc(o)}</th>`).join("")}</tr></thead><tbody>
			${orders.map((o) => `<tr><td class="l"><b>${esc(o.po || o.name)}</b></td>${ops.operations.map((op) => cell((ops.cells[o.name] || {})[op])).join("")}</tr>`).join("")}
			</tbody></table></div>`);
	}

	function render_operators(list) {
		const $el = $root.find(".b-ops");
		if (!list.length) return $el.html(`<div class="odx-empty">${__("No scans in this period.")}</div>`);
		const max = Math.max(...list.map((o) => o.qty), 1);
		$el.html(`<div class="odx-ops">${list.map((o, i) => `<div class="row">
			<div><b>${i + 1}. ${esc(o.user)}</b><div class="small text-muted">${esc(o.operation)}</div></div>
			<div class="track"><span style="width:${(o.qty * 100) / max}%"></span></div>
			<div><b>${num(o.qty)}</b> ${__("pcs")}</div></div>`).join("")}</div>`);
	}

	function render_hours(grid) {
		const $el = $root.find(".b-hours");
		const max = Math.max(...grid.flat(), 0);
		if (!max) return $el.html(`<div class="odx-empty">${__("No scans in this period.")}</div>`);
		const days = [__("Mon"), __("Tue"), __("Wed"), __("Thu"), __("Fri"), __("Sat"), __("Sun")];
		let html = `<div class="odx-hours"><div></div>${[...Array(24).keys()].map((h) => `<div style="text-align:center">${h % 3 === 0 ? h : ""}</div>`).join("")}`;
		grid.forEach((row, d) => {
			html += `<div>${days[d]}</div>` + row.map((v, h) => `<div class="cell" title="${days[d]} ${h}:00 · ${num(v)} ${__("pcs")}" style="background:${v ? `rgba(${BLUE}, ${0.12 + (v / max) * 0.88})` : "var(--border-color)"}"></div>`).join("");
		});
		$el.html(html + `</div><div class="odx-legend"><span><i style="background:rgba(${BLUE},.15)"></i>${__("few")}</span><span><i style="background:rgba(${BLUE},1)"></i>${__("many pieces")}</span></div>`);
	}

	function render_customers(list) {
		const $el = $root.find(".b-cust");
		if (!list.length) return $el.html(`<div class="odx-empty">${__("No open orders.")}</div>`);
		$el.html(`<div style="overflow-x:auto"><table class="odx-t"><thead><tr><th class="l">${__("Customer")}</th><th>${__("Open Orders")}</th>
			<th>${__("Order Value")}</th><th>${__("Packed Value")}</th><th class="l">${__("Packed")}</th><th>${__("Late")}</th></tr></thead><tbody>
			${list.map((c) => {
				const p = c.value ? Math.round((c.packed_value * 100) / c.value) : 0;
				return `<tr><td class="l"><b>${esc(c.customer)}</b></td><td>${num(c.orders)}</td><td>${money(c.value)}</td><td>${money(c.packed_value)}</td>
					<td class="l"><span class="odx-stack" style="width:120px"><span style="width:${p}%; background:${STAGE_COLORS.Packed}"></span></span> ${p}%</td>
					<td>${c.late ? `<b style="color:${HEALTH.Late.color}">${HEALTH.Late.icon} ${c.late}</b>` : "0"}</td></tr>`;
			}).join("")}</tbody></table></div>`);
	}

	set_period("14");
};
