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
// the entry for the chosen order opens on the right as a color x size grid. Each cell shows done/planned and
// takes what was done now; nothing can be entered beyond what the step before has finished.
// Orders cut into bundles (Production Settings > Bundle Scanning) are booked only by scanning.
class ProductionEntry {
	constructor(page) {
		this.page = page;
		this.ops = [];
		page.set_secondary_action(__("Refresh"), () => this.load_waiting());
		if (frappe.user.has_role(["System Manager", "Manufacturing Manager"])) {
			page.add_menu_item(__("Production Settings"), () => frappe.set_route("Form", "Production Settings"));
			page.add_menu_item(__("Pending Stock Entries"), () => frappe.set_route("List", "Pending Stock Entry", { status: "Pending" }));
		}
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
		this.$body.on("click", ".pe-order", (e) => this.open_order(this.waiting[+e.currentTarget.dataset.i]));
		this.$body.on("input", ".pe-search input", (e) => {
			this.search = e.target.value;
			this.draw_list();
		});
		frappe.realtime.on("nexo_bg_submit", (d) => {
			frappe.show_alert({ message: d.message, indicator: d.ok ? "green" : "red" }, 8);
			this.load_waiting();
		});
		frappe.call(PE_METHOD + "operations").then((r) => {
			const m = r.message || {};
			this.ops = m.operations || [];
			this.mode = m.mode;
			let saved = null;
			try { saved = localStorage.getItem("pe_operation"); } catch (e) {}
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
		this.$body.find(".pe-detail").off().html(`<div class="pe-empty text-muted">${__("Pick an order on the left.")}</div>`);
		this.load_waiting();
	}

	// Pieces departments of orders cut into bundles: a scan box books a bundle at once.
	draw_scan() {
		const $s = this.$body.find(".pe-scan").empty();
		if (this.op.kind !== "pieces") return;
		$s.html(`<label class="pe-scan-box"><span>${__("Scan bundle tag")}</span>
			<input type="text" class="form-control" placeholder="${__("For orders cut into bundles: scan, or type the bundle number and press Enter")}" autocomplete="off"></label>
			<div class="pe-scan-result"></div>`);
		const $in = $s.find("input");
		if (this.mode === "Bundle Scanning") $in.trigger("focus");
		$in.on("keydown", (e) => {
			if (e.key !== "Enter") return;
			const code = ($in.val() || "").trim();
			if (!code) return;
			$in.val("");
			this.book_bundles([code]);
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
				again ? this.open_order(again) : this.$body.find(".pe-detail").off().html(`<div class="pe-empty text-muted">${__("Done. Pick the next order.")}</div>`);
			}
		});
	}

	// The list, filtered by the search box: PO, Customer Order, customer or style.
	draw_list() {
		const text = (this.search || "").trim().toLowerCase();
		const match = (w) => !text || [w.po, w.customer_order, w.customer, w.style].some((v) => (v || "").toLowerCase().includes(text));
		const shown = (this.waiting || []).map((w, i) => [w, i]).filter(([w]) => match(w));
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
		this.draw_list();
		const $d = this.$body.find(".pe-detail").off().html(`<div class="pe-empty text-muted">${__("Loading...")}</div>`);
		frappe.call(PE_METHOD + "detail", { operation: this.operation, kind: this.op.kind, customer_order: w.customer_order, plm: w.plm })
			.then((r) => {
				if (w !== this.current) return;
				const d = (this.data = r.message || {});
				const bundles = d.mode === "Bundle Scanning";
				const body = this.op.kind === "pieces" && bundles ? this.bundle_list(d) : this.grid(d, this.op.kind === "cutting" && bundles);
				$d.html(this.header(w, d) + body);
				this.bind_grid($d);
			});
	}

	header(w, d) {
		const rows = d.rows || [];
		const done = rows.reduce((s, r) => s + flt(r.done), 0);
		const planned = rows.reduce((s, r) => s + flt(r.planned), 0);
		const ready = rows.reduce((s, r) => s + flt(r.pending), 0);
		const pct = planned ? Math.min(Math.round((done * 100) / planned), 100) : 0;
		const dec = rows.some((r) => r.per_piece === false) ? 2 : 0;
		const tag = d.mode === "Bundle Scanning" ? __("Bundles") : __("Quantity");
		return `<div class="pe-head">
			<div><div class="pe-po">${pe_esc(w.po || w.customer_order)} <span class="pe-mode">${tag}</span></div>
				<div class="text-muted small">${pe_esc(w.customer)} · ${pe_esc(w.style)} ·
				<a href="/app/customer-order/${encodeURIComponent(w.customer_order)}" target="_blank">${pe_esc(w.customer_order)}</a>
				${w.ship_date ? " · " + __("Ship {0}", [moment(w.ship_date).format("DD MMM YY")]) : ""}</div></div>
			${rows.length ? `<div class="pe-sum">
				<div><span>${__("Done")}</span><b>${pe_num(done, dec)}<small> / ${pe_num(planned, dec)}</small></b></div>
				<div><span>${__("Ready Now")}</span><b class="pe-ready">${pe_num(ready, dec)}</b></div>
				<div class="pe-sum-bar"><span style="width:${pct}%"></span></div></div>` : ""}
		</div>`;
	}

	// Color (and team) down, sizes across. Each cell: done/planned, and an input for what was done now,
	// limited to what is ready. Cutting into bundles also asks how many bundles each size was tied into.
	grid(d, with_bundles) {
		const rows = (this.rows = d.rows || []);
		if (!rows.length) return `<div class="pe-empty text-muted">${__("Nothing left to book.")}</div>`;
		const sizes = [...new Set(rows.map((r) => r.size || ""))];
		const lines = [...new Set(rows.map((r) => `${r.color}|${r.team || ""}`))];
		const at = {};
		rows.forEach((r, i) => (at[`${r.color}|${r.team || ""}|${r.size || ""}`] = i));
		const dec = (r) => (r.per_piece === false ? 2 : 0);
		this.bundle_size = d.bundle_size || 25;
		const cell = (i) => {
			if (i === undefined) return `<td class="pe-cell pe-none"></td>`;
			const r = rows[i];
			const pct = r.planned ? Math.min(Math.round((r.done * 100) / r.planned), 100) : 0;
			const full = r.planned && r.done >= r.planned;
			return `<td class="pe-cell ${full ? "pe-full" : ""}">
				<div class="pe-fig"><b>${pe_num(r.done, dec(r))}</b>/${pe_num(r.planned, dec(r))}</div>
				<div class="pe-bar"><span style="width:${pct}%"></span></div>
				${r.pending > 0
					? `<input type="number" min="0" max="${r.pending}" step="${dec(r) ? 0.01 : 1}" class="pe-in" data-i="${i}"
						placeholder="${__("ready {0}", [pe_num(r.pending, dec(r))])}" aria-label="${pe_esc(r.color)} ${pe_esc(r.size)}">
						${with_bundles ? `<input type="number" min="0" step="1" class="pe-bin" data-i="${i}" placeholder="${__("bundles")}" aria-label="${__("Bundles")}">` : ""}`
					: `<div class="pe-nothing">${full ? __("Complete") : __("Not ready")}</div>`}
			</td>`;
		};
		const head = sizes.map((s) => `<th>${pe_esc(s || "-")}</th>`).join("");
		const body = lines.map((l) => {
			const [color, team] = l.split("|");
			return `<tr><th class="pe-line">${pe_esc(color)}${team ? `<small>${pe_esc(team)}</small>` : ""}</th>
				${sizes.map((s) => cell(at[`${l}|${s}`])).join("")}
				<td class="pe-rowsum" data-line="${pe_esc(l)}"></td></tr>`;
		}).join("");
		const unit = rows.every((r) => r.per_piece !== false) ? __("pcs") : pe_esc(rows[0].uom || "");
		return `<div class="pe-gridwrap"><table class="pe-grid">
				<thead><tr><th class="pe-line">${__("Color")}</th>${head}<th class="pe-rowsum">${__("Now")}</th></tr></thead>
				<tbody>${body}</tbody></table></div>
			<div class="pe-actions">
				<button type="button" class="btn btn-primary btn-sm pe-save">${__("Book {0}", [pe_esc(this.operation)])}</button>
				<button type="button" class="btn btn-default btn-sm pe-fill">${__("Fill Ready")}</button>
				<button type="button" class="btn btn-default btn-sm pe-clear">${__("Clear")}</button>
				<span class="pe-total"></span> <span class="text-muted small">${unit}</span>
			</div>
			${d.before ? `<div class="pe-note">${__("Ready = what {0} has finished and {1} has not.", [pe_esc(d.before), pe_esc(this.operation)])}</div>` : ""}
			${with_bundles ? `<div class="pe-note">${__("Bundles fill in at {0} pcs each; change them if tied differently. Tickets print after saving.", [this.bundle_size])}</div>` : ""}`;
	}

	// Pieces departments of orders cut into bundles: the bundles waiting, booked only by scanning.
	bundle_list(d) {
		const bundles = d.bundles || [];
		if (!bundles.length) return `<div class="pe-empty text-muted">${__("No bundles waiting.")}</div>`;
		const total = bundles.reduce((s, b) => s + b.qty, 0);
		return `<div class="pe-note pe-scan-note">${__("This order is cut into bundles: scan each bundle ticket in the box above as it is handed in.")}</div>
			<table class="pe-table"><thead><tr><th>${__("Bundle")}</th><th>${__("Color")}</th><th>${__("Team")}</th><th>${__("Size")}</th>
			<th class="r">${__("Qty")}</th><th>${__("Last Operation")}</th></tr></thead>
			<tbody>${bundles.map((b) => `<tr><td>${pe_esc(b.name)}</td><td>${pe_esc(b.color)}</td><td>${pe_esc(b.team || "")}</td>
				<td>${pe_esc(b.size)}</td><td class="r">${pe_num(b.qty)}</td><td class="text-muted">${pe_esc(b.last_operation || "")}</td></tr>`).join("")}</tbody>
			<tfoot><tr><td colspan="4">${__("{0} bundles waiting", [bundles.length])}</td><td class="r">${pe_num(total)}</td><td></td></tr></tfoot></table>`;
	}

	bind_grid($d) {
		const rows = this.rows || [];
		const clean = (n) => pe_num(n, 2).replace(/\.00$/, "");
		const totals = () => {
			let all = 0;
			const per = {};
			$d.find(".pe-in").each((i, el) => {
				const r = rows[+el.dataset.i];
				const v = flt(el.value);
				$(el).toggleClass("pe-over", v > r.pending + 0.0001);
				all += v;
				const l = `${r.color}|${r.team || ""}`;
				per[l] = (per[l] || 0) + v;
			});
			$d.find("td.pe-rowsum").each((i, el) => $(el).text(per[el.dataset.line] ? clean(per[el.dataset.line]) : ""));
			$d.find(".pe-total").text(all ? __("{0} now", [clean(all)]) : "");
		};
		$d.on("input", ".pe-in", (e) => {
			const $b = $d.find(`.pe-bin[data-i=${e.target.dataset.i}]`);
			if ($b.length && !$b.data("touched")) $b.val(e.target.value ? Math.ceil(cint(e.target.value) / this.bundle_size) : "");
			totals();
		});
		$d.on("input", ".pe-bin", (e) => $(e.target).data("touched", 1));
		$d.on("keydown", ".pe-in, .pe-bin", (e) => {
			if (e.key !== "Enter") return;
			e.preventDefault();
			const $all = $d.find(".pe-in, .pe-bin");
			$all.eq($all.index(e.target) + 1).trigger("focus").trigger("select");
		});
		$d.find(".pe-fill").on("click", () => {
			$d.find(".pe-in").each((i, el) => (el.value = rows[+el.dataset.i].pending)).trigger("input");
		});
		$d.find(".pe-clear").on("click", () => {
			$d.find(".pe-in, .pe-bin").val("").data("touched", 0);
			totals();
		});
		$d.find(".pe-save").on("click", () => this.save($d));
		totals();
	}

	save($d) {
		const w = this.current;
		const kind = this.op.kind;
		const bundles = this.data.mode === "Bundle Scanning";
		const rows = this.rows || [];
		const entered = [];
		let over = false;
		$d.find(".pe-in").each((i, el) => {
			const v = flt(el.value);
			if (!v) return;
			const r = rows[+el.dataset.i];
			if (v > r.pending + 0.0001) over = true;
			entered.push({ r, v, bundles: cint($d.find(`.pe-bin[data-i=${el.dataset.i}]`).val()) });
		});
		if (over) return frappe.msgprint(__("Some cells are more than what is ready (shown in red)."));
		if (!entered.length) return frappe.msgprint(__("Enter the pieces done in at least one cell, or click Fill Ready."));
		let call;
		if (kind === "fabric") {
			call = { method: "book_fabric", args: { operation: this.operation, customer_order: w.customer_order,
				rows: JSON.stringify(entered.map((e) => ({ key: e.r.key, qty: e.v }))) } };
		} else if (kind === "cutting" && bundles) {
			call = { method: "book_cutting", args: { customer_order: w.customer_order, plm: w.plm,
				rows: JSON.stringify(entered.map((e) => ({ color: e.r.color, team: e.r.team, size: e.r.size, pcs: e.v, bundles: e.bundles }))) } };
		} else {
			call = { method: "book_pieces", args: { operation: this.operation, customer_order: w.customer_order, plm: w.plm,
				rows: JSON.stringify(entered.map((e) => ({ color: e.r.color, team: e.r.team, size: e.r.size, qty: e.v }))) } };
		}
		const $btn = $d.find(".pe-save").prop("disabled", true);
		frappe.call({ method: PE_METHOD + call.method, args: call.args, freeze: true, freeze_message: __("Saving...") }).then(
			(r) => {
				const m = r.message || {};
				if (m.background) frappe.show_alert({ message: m.message, indicator: "blue" }, 8);
				else frappe.show_alert({ message: __("{0} saved.", [m.name]), indicator: "green" });
				if (m.held && frappe.user.has_role(["Manufacturing Manager", "System Manager"])) {
					frappe.show_alert({ message: __("Stock entries waiting for material: {0}. They will post by themselves (see Pending Stock Entry).", [m.held]), indicator: "orange" }, 10);
				}
				if (call.method === "book_cutting" && m.name) {
					window.open(`/printview?doctype=${encodeURIComponent("Cutting Entry")}&name=${encodeURIComponent(m.name)}&trigger_print=1&no_letterhead=1`, "_blank");
				}
				this.load_waiting();
			},
			() => $btn.prop("disabled", false)
		);
	}

	book_bundles(names) {
		return frappe.call({ method: PE_METHOD + "book_bundles", args: { operation: this.operation, bundles: JSON.stringify(names) } })
			.then((r) => {
				const m = r.message || {};
				const $res = this.$body.find(".pe-scan-result");
				if (m.failed && m.failed.length) {
					$res.html(`<div class="pe-bad">${m.failed.map((f) => `${pe_esc(f.bundle)}: ${pe_esc(f.message)}`).join("<br>")}</div>`);
				} else {
					$res.html(`<div class="pe-good">${__("{0} booked for {1}.", [pe_esc(names[0]), pe_esc(this.operation)])}</div>`);
				}
				this.load_waiting();
			});
	}
}

const PE_STYLE = `<style>
.pe { padding: 8px 0 32px; font-size: 13px; }
.pe-ops { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 12px; }
.pe-op { border: 1px solid var(--border-color); background: var(--fg-color); border-radius: 6px; padding: 6px 14px; font-weight: 500; color: var(--text-muted); }
.pe-op:hover { border-color: var(--gray-400, #9ca3af); color: var(--text-color); }
.pe-op.on { background: var(--primary); border-color: var(--primary); color: #fff; }
.pe-scan-box { display: flex; align-items: center; gap: 10px; margin: 0 0 6px; font-weight: 500; }
.pe-scan-box input { max-width: 520px; }
.pe-scan-result { min-height: 18px; margin-bottom: 8px; font-size: 12px; }
.pe-good { color: #15803d; } .pe-bad { color: #dc2626; }
.pe-main { display: grid; grid-template-columns: 290px 1fr; gap: 14px; align-items: start; }
.pe-list { border: 1px solid var(--border-color); border-radius: 8px; background: var(--fg-color); max-height: calc(100vh - 230px); overflow-y: auto; }
.pe-list-head { display: flex; justify-content: space-between; padding: 8px 12px; font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: .03em; color: var(--text-muted); border-bottom: 1px solid var(--border-color); }
.pe-search { padding: 8px 10px; border-bottom: 1px solid var(--border-color); position: sticky; top: 0; background: var(--fg-color); z-index: 1; }
.pe-order { display: block; width: 100%; text-align: left; border: 0; border-bottom: 1px solid var(--border-color); background: none; padding: 8px 12px; border-left: 3px solid transparent; }
.pe-order:hover { background: var(--subtle-fg, rgba(0,0,0,.03)); }
.pe-order.on { border-left-color: var(--primary); background: var(--subtle-fg, rgba(0,0,0,.04)); }
.pe-order b { font-size: 13px; } .pe-ship { float: right; font-size: 11px; color: var(--text-muted); }
.pe-order small { display: block; color: var(--text-muted); font-size: 12px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.pe-order .pe-what { color: var(--text-color); font-weight: 500; }
.pe-detail { border: 1px solid var(--border-color); border-radius: 8px; background: var(--fg-color); padding: 14px 16px; min-height: 200px; }
.pe-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; padding-bottom: 12px; margin-bottom: 12px; border-bottom: 1px solid var(--border-color); }
.pe-po { font-size: 16px; font-weight: 600; }
.pe-mode { font-size: 11px; font-weight: 500; padding: 1px 8px; border-radius: 10px; background: var(--gray-100, #f3f4f6); color: var(--text-muted); vertical-align: middle; }
.pe-sum { display: grid; grid-template-columns: auto auto; gap: 2px 20px; text-align: right; min-width: 210px; }
.pe-sum span { display: block; font-size: 11px; color: var(--text-muted); text-transform: uppercase; letter-spacing: .03em; }
.pe-sum b { font-size: 18px; } .pe-sum small { font-size: 12px; color: var(--text-muted); font-weight: 400; }
.pe-sum .pe-ready { color: #1d4ed8; }
.pe-sum-bar { grid-column: 1 / -1; height: 5px; border-radius: 3px; background: var(--gray-200, #e5e7eb); overflow: hidden; margin-top: 4px; }
.pe-sum-bar span, .pe-bar span { display: block; height: 100%; background: #16a34a; }
.pe-gridwrap { overflow-x: auto; }
.pe-grid { border-collapse: separate; border-spacing: 0; min-width: 100%; }
.pe-grid th { font-size: 11px; font-weight: 600; color: var(--text-muted); text-transform: uppercase; letter-spacing: .03em; padding: 6px 8px; text-align: center; border-bottom: 1px solid var(--border-color); white-space: nowrap; }
.pe-grid th.pe-line { text-align: left; text-transform: none; letter-spacing: 0; font-size: 13px; color: var(--text-color); font-weight: 600; min-width: 140px; border-right: 1px solid var(--border-color); }
.pe-grid thead th.pe-line { font-size: 11px; text-transform: uppercase; color: var(--text-muted); }
.pe-grid th.pe-line small { display: block; font-weight: 400; color: var(--text-muted); font-size: 12px; }
.pe-grid td { border-bottom: 1px solid var(--border-color); }
.pe-cell { padding: 8px 6px; text-align: center; min-width: 92px; vertical-align: top; }
.pe-fig { font-size: 12px; color: var(--text-muted); } .pe-fig b { font-size: 14px; color: var(--text-color); }
.pe-bar { height: 3px; margin: 3px 6px 6px; border-radius: 2px; background: var(--gray-200, #e5e7eb); overflow: hidden; }
.pe-full .pe-fig b { color: #15803d; }
.pe-in, .pe-bin { width: 80px; text-align: center; padding: 3px 4px; border: 1px solid var(--border-color); border-radius: 5px; background: var(--control-bg, #f4f5f6); font-weight: 600; }
.pe-bin { margin-top: 4px; font-weight: 400; font-size: 12px; }
.pe-in:focus, .pe-bin:focus { outline: 2px solid var(--primary); outline-offset: 0; background: var(--fg-color); }
.pe-in.pe-over { border-color: #dc2626; color: #dc2626; background: #fef2f2; }
.pe-in::placeholder, .pe-bin::placeholder { font-weight: 400; color: var(--text-light, #9ca3af); font-size: 11px; }
.pe-nothing { font-size: 11px; color: var(--text-muted); padding-top: 4px; }
.pe-none { background: var(--subtle-fg, #fafafa); }
.pe-rowsum { text-align: right; font-weight: 600; padding: 0 10px; min-width: 60px; white-space: nowrap; }
.pe-actions { display: flex; align-items: center; gap: 8px; margin-top: 14px; }
.pe-total { margin-left: 8px; font-weight: 600; }
.pe-note { margin-top: 8px; font-size: 12px; color: var(--text-muted); }
.pe-scan-note { margin: 0 0 10px; color: #1d4ed8; }
.pe-table { width: 100%; border-collapse: collapse; }
.pe-table th { font-size: 11px; font-weight: 600; color: var(--text-muted); text-transform: uppercase; letter-spacing: .03em; padding: 6px 8px; border-bottom: 1px solid var(--border-color); text-align: left; }
.pe-table td { padding: 5px 8px; border-bottom: 1px solid var(--border-color); }
.pe-table .r { text-align: right; } .pe-table tfoot td { font-weight: 600; border-bottom: 0; }
.pe-empty { padding: 30px 0; text-align: center; }
[data-theme="dark"] .pe-in.pe-over { background: #450a0a; } [data-theme="dark"] .pe-mode { background: #374151; }
@media (max-width: 900px) { .pe-main { grid-template-columns: 1fr; } .pe-list { max-height: 260px; } .pe-head { flex-direction: column; } .pe-sum { text-align: left; } }
</style>`;
