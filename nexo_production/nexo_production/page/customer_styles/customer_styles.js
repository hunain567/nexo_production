// Customer Styles: the style book. Every style customers have given us, grouped by customer, with its
// picture and whether it is New (one order) or Repeat (more than one). Filter by customer, New / Repeat, or search.
frappe.pages["customer-styles"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Customer Styles"), single_column: true });
	const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
	const num = (v) => format_number(v || 0, null, 0);
	const STATE = { New: "#2a78d6", Repeat: "#16a34a" };

	const customer = page.add_field({
		fieldname: "customer", label: __("Customer"), fieldtype: "Link", options: "Customer",
		change: () => load(),
	});
	const status = page.add_field({
		fieldname: "status", label: __("Status"), fieldtype: "Select", options: ["All", "New", "Repeat"].join("\n"),
		default: "All", change: () => load(),
	});
	const search = page.add_field({
		fieldname: "search", label: __("Style or PO"), fieldtype: "Data",
		change: () => load(),
	});
	page.set_primary_action(__("Print"), () => window.print(), "printer");
	page.set_secondary_action(__("Refresh"), () => load());

	const $root = $(`<div class="cst">
		<style>
			.cst { padding: 6px 0 40px; }
			.cst-sum { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 16px; }
			.cst-chip { background: var(--card-bg); border: 1px solid var(--border-color); border-radius: 8px; padding: 8px 14px; }
			.cst-chip b { font-size: 20px; display: block; line-height: 1.2; } .cst-chip span { font-size: 12px; color: var(--text-muted); }
			.cst-cust { margin: 22px 0 10px; display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap;
				border-bottom: 1px solid var(--border-color); padding-bottom: 6px; }
			.cst-cust h4 { margin: 0; font-size: 17px; font-weight: 700; } .cst-cust span { color: var(--text-muted); font-size: 13px; }
			.cst-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 14px; }
			.cst-card { background: var(--card-bg); border: 1px solid var(--border-color); border-radius: 12px; overflow: hidden;
				display: flex; flex-direction: column; break-inside: avoid; }
			.cst-img { aspect-ratio: 1 / 1; background: var(--subtle-fg, #f3f4f6); display: flex; align-items: center; justify-content: center;
				cursor: pointer; overflow: hidden; }
			.cst-img img { width: 100%; height: 100%; object-fit: contain; }
			.cst-img .ph { font-size: 34px; font-weight: 700; color: var(--text-muted); }
			.cst-body { padding: 10px 12px 12px; display: flex; flex-direction: column; gap: 6px; flex: 1; }
			.cst-top { display: flex; align-items: center; gap: 6px; }
			.cst-code { font-weight: 700; font-size: 15px; } .cst-code a { color: var(--text-color); }
			.cst-state { margin-left: auto; font-size: 11px; font-weight: 600; padding: 2px 8px; border-radius: 10px; color: #fff; white-space: nowrap; }
			.cst-name { font-size: 13px; } .cst-meta { font-size: 12px; color: var(--text-muted); }
			.cst-nums { display: flex; justify-content: space-between; font-size: 12px; color: var(--text-muted); }
			.cst-nums b { color: var(--text-color); font-size: 14px; }
			.cst-orders { display: flex; flex-wrap: wrap; gap: 4px; margin-top: auto; padding-top: 4px; }
			.cst-orders a { font-size: 11px; padding: 2px 7px; border-radius: 6px; background: var(--subtle-fg, #f3f4f6); color: var(--text-color); }
			.cst-empty { padding: 40px; text-align: center; color: var(--text-muted); }
			@media print {
				.page-head, .page-form, .navbar, .sidebar-column { display: none !important; }
				.cst-grid { grid-template-columns: repeat(4, 1fr); }
				.cst-card { border-color: #ccc; }
			}
		</style>
		<div class="cst-sum"></div>
		<div class="cst-list"><div class="cst-empty">${__("Loading…")}</div></div>
	</div>`).appendTo(page.body);

	function load() {
		frappe
			.call({
				method: "nexo_production.nexo_production.page.customer_styles.customer_styles.get_data",
				args: { customer: customer.get_value(), status: status.get_value(), search: search.get_value() },
			})
			.then((r) => render(r.message || { styles: [] }));
	}

	function render(d) {
		const styles = d.styles;
		const customers = new Set(styles.map((s) => s.customer)).size;
		const repeat = styles.filter((s) => s.status === "Repeat").length;
		$root.find(".cst-sum").html(
			[
				[customers, __("Customers")],
				[styles.length, __("Styles")],
				[styles.length - repeat, __("New")],
				[repeat, __("Repeat")],
			].map(([v, l]) => `<div class="cst-chip"><b>${v}</b><span>${l}</span></div>`).join("")
		);
		if (!styles.length) {
			$root.find(".cst-list").html(`<div class="cst-empty">${__("No styles for these filters.")}</div>`);
			return;
		}
		const by = {};
		styles.forEach((s) => (by[s.customer] = by[s.customer] || []).push(s));
		$root.find(".cst-list").html(
			Object.keys(by).map((c) => {
				const list = by[c];
				const rep = list.filter((s) => s.status === "Repeat").length;
				return `<div class="cst-cust"><h4>${esc(list[0].customer_name)}</h4>
					<span>${__("{0} style(s) · {1} repeat", [list.length, rep])}</span></div>
					<div class="cst-grid">${list.map(card).join("")}</div>`;
			}).join("")
		);
	}

	function card(s) {
		const img = s.image
			? `<img src="${encodeURI(s.image)}" loading="lazy" alt="${esc(s.style)}">`
			: `<div class="ph">${esc((s.style || "?").slice(0, 2).toUpperCase())}</div>`;
		const orders = s.orders
			.map((o) => `<a href="/app/customer-order/${encodeURIComponent(o.name)}" title="${esc(o.name)}${o.date ? " · " + esc(frappe.datetime.str_to_user(o.date)) : ""}">PO ${esc(o.po || o.name)}</a>`)
			.join("");
		const meta = [s.dress_category, s.gender].filter(Boolean).map(esc).join(" · ");
		return `<div class="cst-card">
			<div class="cst-img" data-style="${esc(s.style)}">${img}</div>
			<div class="cst-body">
				<div class="cst-top">
					<span class="cst-code"><a href="/app/style/${encodeURIComponent(s.style)}">${esc(s.style)}</a></span>
					<span class="cst-state" style="background:${STATE[s.status]}">${s.status === "Repeat" ? "↻ " : ""}${__(s.status)}</span>
				</div>
				${s.style_name ? `<div class="cst-name">${esc(s.style_name)}</div>` : ""}
				${meta ? `<div class="cst-meta">${meta}</div>` : ""}
				<div class="cst-nums">
					<span>${__("Orders")} <b>${s.times}</b></span>
					<span>${__("Total Qty")} <b>${num(s.qty)}</b></span>
				</div>
				<div class="cst-meta">${s.times > 1
					? __("First {0} · Last {1}", [frappe.datetime.str_to_user(s.first_order), frappe.datetime.str_to_user(s.last_order)])
					: __("Ordered {0}", [frappe.datetime.str_to_user(s.first_order)])}</div>
				<div class="cst-orders">${orders}</div>
			</div>
		</div>`;
	}

	$root.on("click", ".cst-img", function () {
		frappe.set_route("Form", "Style", $(this).attr("data-style"));
	});
	load();
};
