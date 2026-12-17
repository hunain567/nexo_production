frappe.pages["production-entry"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Production Entry"), single_column: true });
	wrapper.production_entry = new ProductionEntry(page);
};

frappe.pages["production-entry"].on_page_show = function (wrapper) {
	if (wrapper.production_entry) wrapper.production_entry.load_waiting();
};

const PE_METHOD = "nexo_production.nexo_production.page.production_entry.production_entry.";
const pe_esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
const pe_num = (n, d) => format_number(n || 0, null, d || 0);

// One screen for every department: pick it on top, the orders waiting for it are listed on the left, and
// the entry for the chosen order opens on the right. Saving books it the same way the old documents did.
class ProductionEntry {
	constructor(page) {
		this.page = page;
		this.ops = [];
		page.set_secondary_action(__("Refresh"), () => this.load_waiting());
		this.$body = $(`<div class="pe">${PE_STYLE}
			<div class="pe-ops" role="tablist" aria-label="${__("Department")}"></div>
			<div class="pe-scan"></div>
			<div class="pe-main">
				<div class="pe-list" aria-label="${__("Orders waiting")}">
					<div class="pe-list-head"><span class="pe-list-title"></span><span class="pe-count"></span></div>
					<div class="pe-search"><input type="search" class="form-control input-xs" placeholder="${__("Search PO, style or customer")}" aria-label="${__("Search")}"></div>
					<div class="pe-orders"></div>
				</div>
				<div class="pe-detail"></div>
			</div>
		</div>`).appendTo(page.main);
		this.$body.on("click", ".pe-op", (e) => this.select_op(e.currentTarget.dataset.op));
		this.$body.on("input", ".pe-search input", (e) => {
			this.search = e.target.value;
			this.draw_list();
		});
		this.$body.on("click", ".pe-order", (e) => this.open_order(this.waiting[+e.currentTarget.dataset.i]));
		frappe.realtime.on("nexo_bg_submit", (d) => {
			frappe.show_alert({ message: d.message, indicator: d.ok ? "green" : "red" }, 8);
			this.load_waiting();
		});
		frappe.call(PE_METHOD + "operations").then((r) => {
			this.ops = r.message || [];
			const saved = localStorage.getItem("pe_operation");
			this.select_op(this.ops.find((o) => o.operation === saved) ? saved : (this.ops[0] || {}).operation);
		});
	}

	get op() {
		return this.ops.find((o) => o.operation === this.operation) || {};
	}

	select_op(name) {
		if (!name) {
			this.$body.find(".pe-ops").html(`<div class="text-muted">${__("You are not set up for any department. Ask your manager to add you in Operation > Scan Users.")}</div>`);
			return;
		}
		this.operation = name;
		try { localStorage.setItem("pe_operation", name); } catch (e) {}
		this.$body.find(".pe-ops").html(
			this.ops.map((o) => `<button type="button" role="tab" class="pe-op ${o.operation === name ? "on" : ""}" aria-selected="${o.operation === name}"
				data-op="${pe_esc(o.operation)}">${pe_esc(o.operation)}</button>`).join("")
		);
		this.draw_scan();
		this.$body.find(".pe-list-title").text(__("Waiting for {0}", [name]));
		this.current = null;
		this.$body.find(".pe-detail").html(`<div class="pe-empty text-muted">${__("Pick an order on the left.")}</div>`);
		this.load_waiting();
	}

	// Pieces departments: a scan box books a bundle at once, wherever it is in the list.
	draw_scan() {
		const $s = this.$body.find(".pe-scan").empty();
		if (this.op.kind !== "pieces") return;
		$s.html(`<label class="pe-scan-box"><span>${__("Scan bundle tag")}</span>
			<input type="text" class="form-control" placeholder="${__("Scan or type the bundle number, then Enter")}" autocomplete="off"></label>
			<div class="pe-scan-result"></div>`);
		const $in = $s.find("input").trigger("focus");
		$in.on("keydown", (e) => {
			if (e.key !== "Enter") return;
			const code = ($in.val() || "").trim();
			if (!code) return;
			$in.val("");
			this.book_bundles([code], true);
		});
	}

	load_waiting() {
		if (!this.operation) return;
		const ask = (this.ask = {});
		frappe.call(PE_METHOD + "waiting", { operation: this.operation, kind: this.op.kind }).then((r) => {
			if (ask !== this.ask) return;
			this.waiting = r.message || [];
			this.draw_list();
			if (this.current) {
				const again = this.waiting.find((w) => this.is_current(w));
				again ? this.open_order(again) : this.$body.find(".pe-detail").html(`<div class="pe-empty text-muted">${__("Done. Pick the next order.")}</div>`);
			}
		});
	}

	// The list, filtered by the search box: PO, Customer Order, customer or style.
	draw_list() {
		const text = (this.search || "").trim().toLowerCase();
		const match = (w) => !text || [w.po, w.customer_order, w.customer, w.style].some((v) => (v || "").toLowerCase().includes(text));
		const shown = this.waiting.map((w, i) => [w, i]).filter(([w]) => match(w));
		this.$body.find(".pe-count").text(text ? `${shown.length} / ${this.waiting.length}` : this.waiting.length);
		this.$body.find(".pe-orders").html(
			shown.length
				? shown.map(([w, i]) => `<button type="button" class="pe-order ${this.is_current(w) ? "on" : ""}" data-i="${i}">
					<b>${pe_esc(w.po || w.customer_order)}</b><span class="pe-ship">${w.ship_date ? moment(w.ship_date).format("DD MMM") : ""}</span>
					<small>${pe_esc(w.customer)} · ${pe_esc(w.style)}</small>
					<small class="pe-what">${pe_esc(w.detail)}</small></button>`).join("")
				: `<div class="pe-empty text-muted">${text ? __("No order matches.") : __("Nothing waiting.")}</div>`
		);
	}

	is_current(w) {
		return this.current && w.customer_order === this.current.customer_order && (w.plm || "") === (this.current.plm || "");
	}

	open_order(w) {
		this.current = w;
		this.$body.find(".pe-order").each((i, el) => $(el).toggleClass("on", this.is_current(this.waiting[i])));
		const $d = this.$body.find(".pe-detail").off().html(`<div class="pe-empty text-muted">${__("Loading...")}</div>`);
		frappe.call(PE_METHOD + "detail", { operation: this.operation, kind: this.op.kind, customer_order: w.customer_order, plm: w.plm })
			.then((r) => {
				if (w !== this.current) return;
				const head = `<div class="pe-head"><div><b>${pe_esc(w.po || w.customer_order)}</b> · ${pe_esc(w.customer)}
					<div class="text-muted small"><a href="/app/customer-order/${encodeURIComponent(w.customer_order)}" target="_blank">${pe_esc(w.customer_order)}</a>
					· ${pe_esc(w.style)}${w.ship_date ? " · " + __("Ship {0}", [moment(w.ship_date).format("DD MMM YY")]) : ""}</div></div></div>`;
				const kind = this.op.kind;
				$d.html(head + (kind === "fabric" ? this.fabric(r.message) : kind === "cutting" ? this.cutting(r.message) : this.pieces(r.message)));
				this.bind_detail($d, r.message);
			});
	}

	// Fabric departments: one line per color and size with the pieces still to do, filled in.
	fabric(d) {
		this.rows = d.rows || [];
		if (!this.rows.length) return `<div class="pe-empty text-muted">${__("Nothing left to book.")}</div>`;
		const body = this.rows.map((r, i) => `<tr class="${r.pending ? "" : "pe-done"}"><td>${pe_esc(r.color)}</td><td>${pe_esc(r.size || "")}</td>
			<td class="r">${pe_num(r.planned, r.per_piece ? 0 : 2)}</td><td class="r">${pe_num(r.done, r.per_piece ? 0 : 2)}</td>
			<td class="r"><input type="number" min="0" step="${r.per_piece ? 1 : 0.01}" class="pe-qty" data-i="${i}" value="${r.pending}" aria-label="${__("Qty done")}"></td>
			<td>${pe_esc(r.per_piece ? __("Pcs") : r.uom)}</td></tr>`).join("");
		return `<table class="pe-table"><thead><tr><th>${__("Color")}</th><th>${__("Size")}</th><th class="r">${__("Planned")}</th>
			<th class="r">${__("Done")}</th><th class="r">${__("Done Now")}</th><th></th></tr></thead><tbody>${body}</tbody>
			<tfoot><tr><td colspan="4">${__("Total")}</td><td class="r pe-total"></td><td></td></tr></tfoot></table>
			<div class="pe-actions"><button type="button" class="btn btn-primary btn-sm pe-save">${__("Book {0}", [pe_esc(this.operation)])}</button>
			<span class="text-muted small">${__("Clear a line or set it to 0 to leave it for later.")}</span></div>${pe_before(d.before)}`;
	}

	// Cutting: per color and size the pieces cut and how many bundles they were tied into.
	cutting(d) {
		this.rows = d.rows || [];
		this.bundle_size = d.bundle_size || 25;
		const body = this.rows.map((r, i) => `<tr class="${r.pending ? "" : "pe-done"}"><td>${pe_esc(r.color)}</td><td>${pe_esc(r.team || "")}</td><td>${pe_esc(r.size)}</td>
			<td class="r">${pe_num(r.planned)}</td><td class="r">${pe_num(r.done)}</td>
			<td class="r"><input type="number" min="0" step="1" class="pe-qty" data-i="${i}" value="${r.pending}" aria-label="${__("Pieces cut")}"></td>
			<td class="r"><input type="number" min="0" step="1" class="pe-bundles" data-i="${i}" value="${r.pending ? Math.ceil(r.pending / this.bundle_size) : 0}" aria-label="${__("Bundles")}"></td></tr>`).join("");
		return `<table class="pe-table"><thead><tr><th>${__("Color")}</th><th>${__("Team")}</th><th>${__("Size")}</th><th class="r">${__("Planned")}</th>
			<th class="r">${__("Cut Before")}</th><th class="r">${__("Cut Now")}</th><th class="r">${__("Bundles")}</th></tr></thead><tbody>${body}</tbody>
			<tfoot><tr><td colspan="5">${__("Total")}</td><td class="r pe-total"></td><td class="r pe-total-b"></td></tr></tfoot></table>
			<div class="pe-actions"><button type="button" class="btn btn-primary btn-sm pe-save">${__("Save Cutting and Print Tickets")}</button>
			<span class="text-muted small">${__("Pieces are split evenly over the bundles: 50 in 2 = 25 + 25.")}</span></div>${pe_before(d.before)}`;
	}

	// Pieces departments: the bundles waiting, all ticked; untick what has not come back yet.
	pieces(d) {
		this.bundles = d.bundles || [];
		if (!this.bundles.length) return `<div class="pe-empty text-muted">${__("No bundles waiting.")}</div>`;
		const body = this.bundles.map((b, i) => `<tr><td><input type="checkbox" class="pe-tick" data-i="${i}" checked aria-label="${pe_esc(b.name)}"></td>
			<td>${pe_esc(b.name)}</td><td>${pe_esc(b.color)}</td><td>${pe_esc(b.team || "")}</td><td>${pe_esc(b.size)}</td>
			<td class="r">${pe_num(b.qty)}</td><td class="text-muted">${pe_esc(b.last_operation || "")}</td></tr>`).join("");
		return `<table class="pe-table"><thead><tr><th><input type="checkbox" class="pe-all" checked aria-label="${__("All")}"></th><th>${__("Bundle")}</th>
			<th>${__("Color")}</th><th>${__("Team")}</th><th>${__("Size")}</th><th class="r">${__("Qty")}</th><th>${__("Last Operation")}</th></tr></thead>
			<tbody>${body}</tbody><tfoot><tr><td colspan="5">${__("Selected")}</td><td class="r pe-total"></td><td></td></tr></tfoot></table>
			<div class="pe-actions"><button type="button" class="btn btn-primary btn-sm pe-save">${__("Book Selected Bundles")}</button></div>`;
	}

	bind_detail($d) {
		const kind = this.op.kind;
		const totals = () => {
			if (kind === "pieces") {
				const picked = this.bundles.filter((b, i) => $d.find(`.pe-tick[data-i=${i}]`).prop("checked"));
				$d.find(".pe-total").text(`${picked.length} / ${pe_num(picked.reduce((s, b) => s + b.qty, 0))} ${__("pcs")}`);
				return;
			}
			let q = 0, b = 0;
			$d.find(".pe-qty").each((i, el) => (q += flt(el.value)));
			$d.find(".pe-bundles").each((i, el) => (b += cint(el.value)));
			$d.find(".pe-total").text(pe_num(q, kind === "fabric" && this.rows.some((r) => !r.per_piece) ? 2 : 0));
			$d.find(".pe-total-b").text(pe_num(b));
		};
		$d.on("input", ".pe-qty", (e) => {
			if (kind === "cutting") {
				const i = +e.target.dataset.i;
				$d.find(`.pe-bundles[data-i=${i}]`).val(Math.ceil(cint(e.target.value) / this.bundle_size));
			}
			totals();
		});
		$d.on("input change", ".pe-bundles, .pe-tick", totals);
		$d.on("change", ".pe-all", (e) => { $d.find(".pe-tick").prop("checked", e.target.checked); totals(); });
		$d.on("keydown", "input[type=number]", (e) => {
			if (e.key !== "Enter") return;
			e.preventDefault();
			const $all = $d.find("input[type=number]");
			$all.eq($all.index(e.target) + 1).trigger("focus").trigger("select");
		});
		$d.find(".pe-save").on("click", () => this.save($d));
		totals();
	}

	save($d) {
		const w = this.current;
		const kind = this.op.kind;
		const $btn = $d.find(".pe-save").prop("disabled", true);
		const done = (r) => {
			const m = r.message || {};
			if (m.background) frappe.show_alert({ message: m.message, indicator: "blue" }, 8);
			else frappe.show_alert({ message: __("{0} saved.", [m.name]), indicator: "green" });
			if (kind === "cutting" && m.name) {
				window.open(`/printview?doctype=${encodeURIComponent("Cutting Entry")}&name=${encodeURIComponent(m.name)}&trigger_print=1&no_letterhead=1`, "_blank");
			}
			this.load_waiting();
		};
		const fail = () => $btn.prop("disabled", false);
		if (kind === "pieces") {
			const names = this.bundles.filter((b, i) => $d.find(`.pe-tick[data-i=${i}]`).prop("checked")).map((b) => b.name);
			if (!names.length) return fail();
			return this.book_bundles(names).then(fail, fail);
		}
		const rows = this.rows.map((r, i) => kind === "fabric"
			? { key: r.key, qty: flt($d.find(`.pe-qty[data-i=${i}]`).val()) }
			: { color: r.color, team: r.team, size: r.size, pcs: cint($d.find(`.pe-qty[data-i=${i}]`).val()), bundles: cint($d.find(`.pe-bundles[data-i=${i}]`).val()) });
		const args = kind === "fabric"
			? { method: PE_METHOD + "book_fabric", args: { operation: this.operation, customer_order: w.customer_order, rows: JSON.stringify(rows) } }
			: { method: PE_METHOD + "book_cutting", args: { customer_order: w.customer_order, plm: w.plm, rows: JSON.stringify(rows) } };
		frappe.call({ ...args, freeze: true, freeze_message: __("Saving...") }).then(done, fail);
	}

	book_bundles(names, from_scan) {
		return frappe.call({ method: PE_METHOD + "book_bundles", args: { operation: this.operation, bundles: JSON.stringify(names) }, freeze: !from_scan })
			.then((r) => {
				const m = r.message || {};
				const $res = this.$body.find(".pe-scan-result");
				if (m.ok && !from_scan) frappe.show_alert({ message: __("{0} bundles booked for {1}.", [m.ok, this.operation]), indicator: "green" });
				if (m.failed && m.failed.length) {
					const text = m.failed.map((f) => `${pe_esc(f.bundle)}: ${pe_esc(f.message)}`).join("<br>");
					from_scan ? $res.html(`<div class="pe-bad">${text}</div>`) : frappe.msgprint({ title: __("Not booked"), message: text, indicator: "red" });
				} else if (from_scan) {
					$res.html(`<div class="pe-good">${__("{0} booked for {1}.", [pe_esc(names[0]), pe_esc(this.operation)])}</div>`);
				}
				this.load_waiting();
			});
	}
}

// Under a fabric step or Cutting: only what the step before has booked can be entered.
const pe_before = (before) => (before ? `<div class="pe-note">${__("Filled in with what {0} has finished; the rest becomes ready as {0} books it.", [pe_esc(before)])}</div>` : "");

const PE_STYLE = `<style>
.pe-note { margin-top: 8px; font-size: 12px; color: var(--text-muted); }
.pe { padding: 8px 0 32px; font-size: 13px; }
.pe-ops { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 12px; }
.pe-op { border: 1px solid var(--border-color); background: var(--fg-color); border-radius: 6px; padding: 6px 14px; font-weight: 500; color: var(--text-muted); }
.pe-op:hover { border-color: var(--gray-400, #9ca3af); color: var(--text-color); }
.pe-op.on { background: var(--primary); border-color: var(--primary); color: #fff; }
.pe-scan-box { display: flex; align-items: center; gap: 10px; margin: 0 0 6px; font-weight: 500; }
.pe-scan-box input { max-width: 380px; }
.pe-scan-result { min-height: 18px; margin-bottom: 8px; font-size: 12px; }
.pe-good { color: #15803d; } .pe-bad { color: #dc2626; }
.pe-main { display: grid; grid-template-columns: 300px 1fr; gap: 14px; align-items: start; }
.pe-list { border: 1px solid var(--border-color); border-radius: 8px; background: var(--fg-color); max-height: calc(100vh - 230px); overflow-y: auto; }
.pe-list-head { padding: 8px 12px; font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: .03em; color: var(--text-muted); border-bottom: 1px solid var(--border-color); }
.pe-list-head { display: flex; justify-content: space-between; }
.pe-search { padding: 8px 10px; border-bottom: 1px solid var(--border-color); position: sticky; top: 0; background: var(--fg-color); z-index: 1; }
.pe-order { display: block; width: 100%; text-align: left; border: 0; border-bottom: 1px solid var(--border-color); background: none; padding: 8px 12px; border-left: 3px solid transparent; }
.pe-order:hover { background: var(--subtle-fg, rgba(0,0,0,.03)); }
.pe-order.on { border-left-color: var(--primary); background: var(--subtle-fg, rgba(0,0,0,.04)); }
.pe-order b { font-size: 13px; } .pe-ship { float: right; font-size: 11px; color: var(--text-muted); }
.pe-order small { display: block; color: var(--text-muted); font-size: 12px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.pe-order .pe-what { color: var(--text-color); }
.pe-detail { border: 1px solid var(--border-color); border-radius: 8px; background: var(--fg-color); padding: 12px 14px; min-height: 200px; }
.pe-head { display: flex; justify-content: space-between; margin-bottom: 10px; }
.pe-table { width: 100%; border-collapse: collapse; }
.pe-table th { font-size: 11px; font-weight: 600; color: var(--text-muted); text-transform: uppercase; letter-spacing: .03em; padding: 6px 8px; border-bottom: 1px solid var(--border-color); text-align: left; }
.pe-table td { padding: 4px 8px; border-bottom: 1px solid var(--border-color); }
.pe-table .r { text-align: right; }
.pe-table input[type=number] { width: 90px; text-align: right; padding: 2px 6px; border: 1px solid var(--border-color); border-radius: 4px; background: var(--control-bg, #f4f5f6); }
.pe-table tfoot td { font-weight: 600; border-bottom: 0; }
.pe-table tr.pe-done td { color: var(--text-muted); }
.pe-actions { display: flex; align-items: center; gap: 12px; margin-top: 12px; }
.pe-empty { padding: 30px 0; text-align: center; }
@media (max-width: 900px) { .pe-main { grid-template-columns: 1fr; } .pe-list { max-height: 260px; } }
</style>`;
