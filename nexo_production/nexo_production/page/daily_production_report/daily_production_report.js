// Daily Production Report: one day per department (vs yesterday and the 7-day average), hour by hour,
// per order and style with picture, per operator, the fabric steps in kg and a 14-day trend.
frappe.pages["daily-production-report"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Daily Production Report"), single_column: true });
	const COLORS = ["#2a78d6", "#eb6834", "#1baf7a", "#8b5cf6", "#e3a008", "#e5487a", "#0ea5b7", "#6b7280"];
	const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
	const num = (v) => format_number(v || 0, null, v % 1 ? 1 : 0);
	let color_of = {};

	const date = page.add_field({
		fieldname: "date", label: __("Date"), fieldtype: "Date", default: frappe.datetime.get_today(),
		change: () => load(),
	});
	const customer = page.add_field({
		fieldname: "customer", label: __("Customer"), fieldtype: "Link", options: "Customer", change: () => load(),
	});
	const shift = (n) => date.set_value(frappe.datetime.add_days(date.get_value() || frappe.datetime.get_today(), n));
	page.add_inner_button("◀ " + __("Previous Day"), () => shift(-1));
	page.add_inner_button(__("Today"), () => date.set_value(frappe.datetime.get_today()));
	page.add_inner_button(__("Next Day") + " ▶", () => shift(1));
	page.set_primary_action(__("Print"), () => window.print(), "printer");
	page.set_secondary_action(__("Refresh"), () => load());

	const $root = $(`<div class="dpr">
		<style>
			.dpr { padding: 6px 0 40px; }
			.dpr-hero { display: flex; align-items: baseline; gap: 14px; flex-wrap: wrap; margin-bottom: 14px; }
			.dpr-hero h2 { margin: 0; font-size: 22px; font-weight: 700; }
			.dpr-hero .big { font-size: 15px; color: var(--text-muted); }
			.dpr-hero .big b { font-size: 26px; color: var(--text-color); }
			.dpr-cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); gap: 12px; margin-bottom: 16px; }
			.dpr-card { background: var(--card-bg); border: 1px solid var(--border-color); border-radius: 12px; padding: 12px 14px; border-top: 4px solid; }
			.dpr-card .op { font-size: 13px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
			.dpr-card .val { font-size: 30px; font-weight: 700; line-height: 1.15; margin-top: 4px; }
			.dpr-card .val span { font-size: 13px; font-weight: 400; color: var(--text-muted); }
			.dpr-card .cmp { font-size: 12px; margin-top: 2px; }
			.dpr-card .sub { font-size: 12px; color: var(--text-muted); margin-top: 6px; }
			.dpr-card .gauge { height: 5px; border-radius: 3px; background: var(--gray-200, #e5e7eb); margin-top: 8px; position: relative; }
			.dpr-card .gauge > div { height: 100%; border-radius: 3px; }
			.dpr-card .gauge > i { position: absolute; top: -3px; width: 2px; height: 11px; background: var(--text-color); }
			.up { color: #16a34a; } .down { color: #dc2626; } .flat { color: var(--text-muted); }
			.dpr-row { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; margin-bottom: 14px; }
			.dpr-box { background: var(--card-bg); border: 1px solid var(--border-color); border-radius: 12px; padding: 14px 16px; margin-bottom: 14px; overflow-x: auto; }
			.dpr-box h5 { margin: 0 0 4px; font-size: 15px; font-weight: 700; }
			.dpr-box .hint { font-size: 12px; color: var(--text-muted); margin-bottom: 8px; }
			.dpr-legend { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: 12px; margin-bottom: 4px; }
			.dpr-legend i { display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: 5px; vertical-align: -1px; }
			.dpr-t { width: 100%; border-collapse: collapse; font-size: 13px; }
			.dpr-t th { text-align: left; font-size: 11px; font-weight: 600; text-transform: uppercase; color: var(--text-muted);
				padding: 6px 8px; border-bottom: 1px solid var(--border-color); white-space: nowrap; }
			.dpr-t td { padding: 7px 8px; border-bottom: 1px solid var(--border-color); vertical-align: middle; }
			.dpr-t .r { text-align: right; }
			.dpr-thumb { width: 46px; height: 46px; border-radius: 8px; object-fit: cover; background: var(--subtle-fg, #f3f4f6);
				display: inline-flex; align-items: center; justify-content: center; font-weight: 700; color: var(--text-muted); font-size: 13px; }
			.dpr-cell { min-width: 92px; }
			.dpr-cell .t { font-size: 15px; font-weight: 700; } .dpr-cell .t.zero { color: var(--text-muted); font-weight: 400; font-size: 13px; }
			.dpr-cell .o { font-size: 11px; color: var(--text-muted); }
			.dpr-cell .mini, .dpr-bar { height: 4px; border-radius: 3px; background: var(--gray-200, #e5e7eb); margin-top: 3px; }
			.dpr-cell .mini > div, .dpr-bar > div { height: 100%; border-radius: 3px; }
			.dpr-bar { height: 8px; min-width: 120px; }
			.dpr-dot { display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 6px; }
			.dpr-empty { padding: 30px; text-align: center; color: var(--text-muted); }
			@media (max-width: 900px) { .dpr-row { grid-template-columns: 1fr; } }
			@media print { .page-head, .page-form, .navbar { display: none !important; } .dpr-box, .dpr-card { break-inside: avoid; } }
		</style>
		<div class="dpr-body"><div class="dpr-empty">${__("Loading…")}</div></div>
	</div>`).appendTo(page.body);

	function load() {
		frappe
			.call({
				method: "nexo_production.nexo_production.page.daily_production_report.daily_production_report.get_data",
				args: { date: date.get_value(), customer: customer.get_value() },
			})
			.then((r) => render(r.message));
	}

	function render(d) {
		color_of = {};
		d.operations.forEach((op, i) => (color_of[op] = COLORS[i % COLORS.length]));
		const day = frappe.datetime.str_to_user(d.date);
		const weekday = moment(d.date).format("dddd");
		const $b = $root.find(".dpr-body").empty();
		$b.append(`<div class="dpr-hero"><h2>${weekday}, ${day}</h2>
			<div class="big"><b>${num(d.total_today)}</b> ${__("pieces scanned in all departments")}</div></div>`);
		if (!d.operations.length && !d.fabric_cards.length) {
			$b.append(`<div class="dpr-box dpr-empty">${__("No production in the last 14 days.")}</div>`);
			return;
		}
		$b.append(`<div class="dpr-cards">${d.fabric_cards.map(fabric_card).join("")}${d.departments.map(card).join("")}</div>`);
		if (!d.operations.length) {
			$b.append(orders_box(d));
			return;
		}
		const legend = `<div class="dpr-legend">${d.operations.map((op) => `<span><i style="background:${color_of[op]}"></i>${esc(op)}</span>`).join("")}</div>`;
		$b.append(`<div class="dpr-row">
			<div class="dpr-box"><h5>${__("Hour by Hour")}</h5><div class="hint">${__("Pieces scanned in each hour of the day")}</div>${legend}<div class="ch-hour"></div></div>
			<div class="dpr-box"><h5>${__("Last 14 Days")}</h5><div class="hint">${__("Pieces per department per day")}</div>${legend}<div class="ch-trend"></div></div>
		</div>`);
		chart($b.find(".ch-hour")[0], "bar", d.hourly.hours.map((h) => `${String(h).padStart(2, "0")}:00`), d.hourly.series, true);
		chart($b.find(".ch-trend")[0], "line", d.trend.labels, d.trend.series, false);
		$b.append(orders_box(d));
		$b.append(operators_box(d));
	}

	// fabric steps before cutting: no pieces or kg, only which styles got the step done today
	function fabric_card(c) {
		const list = c.styles.map((s) => `<div style="margin-top:4px"><b>${esc(s.style)}</b>
			<span class="flat">· ${s.colors.map(esc).join(", ")}${s.po ? " · PO " + esc(s.po) : ""}</span></div>`).join("");
		return `<div class="dpr-card" style="border-top-color:#16a34a">
			<div class="op">${esc(c.operation)}</div>
			<div class="val" style="font-size:20px; color:#16a34a">✔ ${__("Done today")}</div>
			<div class="sub" style="color:var(--text-color); font-size:13px">${list}</div>
		</div>`;
	}

	function card(c) {
		const color = color_of[c.operation];
		const diff = c.today - c.yesterday;
		const pct = c.yesterday ? Math.round((diff * 100) / c.yesterday) : null;
		const cls = diff > 0 ? "up" : diff < 0 ? "down" : "flat";
		const cmp = c.yesterday || c.today
			? `<span class="${cls}">${diff > 0 ? "▲" : diff < 0 ? "▼" : "•"} ${num(Math.abs(diff))}${pct !== null ? ` (${Math.abs(pct)}%)` : ""}</span> <span class="flat">${__("vs yesterday {0}", [num(c.yesterday)])}</span>`
			: `<span class="flat">${__("No work yesterday or today")}</span>`;
		const max = Math.max(c.today, c.avg7 * 1.5, 1);
		return `<div class="dpr-card" style="border-top-color:${color}">
			<div class="op">${esc(c.operation)}</div>
			<div class="val">${num(c.today)} <span>pcs</span></div>
			<div class="cmp">${cmp}</div>
			<div class="gauge" title="${__("Today vs 7-day average")}">
				<div style="width:${Math.min((c.today * 100) / max, 100)}%; background:${color}"></div>
				<i style="left:${Math.min((c.avg7 * 100) / max, 100)}%"></i>
			</div>
			<div class="sub">${__("7-day avg {0}", [num(c.avg7)])} · ${__("{0} bundles", [c.bundles])} · ${__("{0} operators", [c.operators])} · ${__("{0} orders", [c.orders])}</div>
		</div>`;
	}

	function chart(el, type, labels, series, stacked) {
		new frappe.Chart(el, {
			type,
			height: 240,
			data: { labels, datasets: series.map((s) => ({ name: s.name, values: s.values })) },
			colors: series.map((s) => color_of[s.name]),
			barOptions: { stacked: stacked ? 1 : 0, spaceRatio: 0.35 },
			lineOptions: { regionFill: 0, hideDots: 0, dotSize: 3 },
			axisOptions: { xIsSeries: type === "line" ? 1 : 0, xAxisMode: "tick" },
			tooltipOptions: { formatTooltipY: (v) => `${num(v)} pcs` },
		});
		$(el).find(".chart-legend, .graph-svg-tip + .legend").remove();
	}

	function orders_box(d) {
		if (!d.orders.length) return `<div class="dpr-box"><h5>${__("Orders and Styles")}</h5><div class="dpr-empty">${__("No order was worked on this day.")}</div></div>`;
		const fabric_ops = [];
		d.orders.forEach((o) => (o.fabric || []).forEach((f) => !fabric_ops.includes(f.operation) && fabric_ops.push(f.operation)));
		const fabric_head = fabric_ops.map((op) => `<th>${esc(op)}</th>`).join("");
		const head = d.operations.map((op) => `<th class="r"><span class="dpr-dot" style="background:${color_of[op]}"></span>${esc(op)}</th>`).join("");
		const rows = d.orders.map((o) => {
			const img = o.image
				? `<img class="dpr-thumb" src="${encodeURI(o.image)}" loading="lazy">`
				: `<span class="dpr-thumb">${esc((o.style || "?").slice(0, 2).toUpperCase())}</span>`;
			const fabric_cells = fabric_ops.map((op) => {
				const f = (o.fabric || []).find((x) => x.operation === op);
				if (!f) return `<td class="flat">–</td>`;
				const color = f.status === "Done" ? "#16a34a" : f.status === "In Progress" ? "#2a78d6" : "var(--text-muted)";
				return `<td style="white-space:nowrap"><b style="color:${color}">${f.status === "Done" ? "✔ " : ""}${__(f.status)}</b>
					<div class="o flat" style="font-size:11px">${f.today ? `<b style="color:#16a34a">${__("today")}</b>` : f.on ? frappe.datetime.str_to_user(f.on) : ""}</div></td>`;
			}).join("");
			const cells = d.operations.map((op) => {
				const c = o.cells[op];
				return `<td class="dpr-cell r">
					<div class="t ${c.today ? "" : "zero"}">${c.today ? "+" + num(c.today) : "–"}</div>
					<div class="o">${num(c.done)} / ${num(o.qty)}</div>
					<div class="mini"><div style="width:${c.pct}%; background:${color_of[op]}"></div></div>
				</td>`;
			}).join("");
			return `<tr>
				<td><a href="/app/style/${encodeURIComponent(o.style)}">${img}</a></td>
				<td><a href="/app/customer-order/${encodeURIComponent(o.customer_order)}"><b>PO ${esc(o.po || o.customer_order)}</b></a>
					<div class="flat" style="font-size:12px">${esc(o.customer || "")}</div></td>
				<td><b>${esc(o.style)}</b><div class="flat" style="font-size:12px">${esc(o.style_name || "")}</div></td>
				<td class="r"><b style="font-size:16px">${num(o.today)}</b><div class="o flat" style="font-size:11px">${__("pcs today")}</div></td>
				${fabric_cells}${cells}
				<td class="r"><b>${o.finished_pct}%</b><div class="o flat" style="font-size:11px">${__("of {0} pcs", [num(o.qty)])}</div></td>
			</tr>`;
		}).join("");
		return `<div class="dpr-box"><h5>${__("Orders and Styles")}</h5>
			<div class="hint">${__("Fabric steps show whether they are done. For the other departments the big number is pieces done today, below it done so far / order qty.")}</div>
			<table class="dpr-t"><thead><tr><th></th><th>${__("Order")}</th><th>${__("Style")}</th><th class="r">${__("Today")}</th>${fabric_head}${head}<th class="r">${__("Finished")}</th></tr></thead>
			<tbody>${rows}</tbody></table></div>`;
	}

	function operators_box(d) {
		if (!d.operators.length) return "";
		const max = Math.max(...d.operators.map((o) => o.qty), 1);
		const rows = d.operators.map((o, i) => `<tr>
			<td class="r flat">${i + 1}</td>
			<td><b>${esc(o.user)}</b></td>
			<td><span class="dpr-dot" style="background:${color_of[o.operation]}"></span>${esc(o.operation)}</td>
			<td class="r">${o.bundles}</td>
			<td class="r"><b>${num(o.qty)}</b></td>
			<td><div class="dpr-bar"><div style="width:${(o.qty * 100) / max}%; background:${color_of[o.operation]}"></div></div></td>
			<td class="flat">${o.from} – ${o.to}</td>
		</tr>`).join("");
		return `<div class="dpr-box"><h5>${__("Operators")}</h5><div class="hint">${__("Who scanned how much today, first and last scan time")}</div>
			<table class="dpr-t"><thead><tr><th class="r">#</th><th>${__("Operator")}</th><th>${__("Department")}</th><th class="r">${__("Bundles")}</th>
			<th class="r">${__("Pcs")}</th><th></th><th>${__("Time")}</th></tr></thead><tbody>${rows}</tbody></table></div>`;
	}

	load();
};
