// Scanning station: pick the operation once, then scan bundle tickets one after another.
// The last scan shows big (green booked / red not booked), with this session's scans listed below.
frappe.pages["bundle-scan"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Bundle Scan"), single_column: true });
	let operation = null;
	let ok_count = 0;
	let ok_pcs = 0;
	let bad_count = 0;

	const $root = $(`
		<div class="bs">
			<style>
				.bs { max-width: 1100px; margin: 0 auto; padding: 10px 0 40px; }
				.bs-label { font-size: 13px; font-weight: 600; color: var(--text-muted); text-transform: uppercase; margin-bottom: 8px; }
				.bs-ops { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 20px; }
				.bs-op { padding: 12px 22px; font-size: 16px; font-weight: 600; border-radius: 8px; border: 2px solid var(--border-color);
					background: var(--card-bg); color: var(--text-color); cursor: pointer; }
				.bs-op.active { background: var(--primary); border-color: var(--primary); color: #fff; }
				.bs-input { width: 100%; font-size: 30px; font-weight: 600; padding: 14px 18px; border-radius: 10px;
					border: 3px solid var(--primary); background: var(--card-bg); color: var(--text-color); letter-spacing: 1px; }
				.bs-input:disabled { border-color: var(--border-color); }
				.bs-stats { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin: 16px 0; }
				.bs-stat { background: var(--card-bg); border: 1px solid var(--border-color); border-radius: 10px; padding: 12px 16px; }
				.bs-stat .n { font-size: 30px; font-weight: 700; line-height: 1.1; }
				.bs-stat .t { color: var(--text-muted); font-size: 13px; }
				.bs-last { border-radius: 12px; padding: 18px 22px; margin-bottom: 18px; min-height: 120px; border: 2px solid var(--border-color);
					background: var(--card-bg); }
				.bs-last.ok { border-color: #16a34a; background: rgba(22, 163, 74, 0.08); }
				.bs-last.bad { border-color: #dc2626; background: rgba(220, 38, 38, 0.08); }
				.bs-last .head { font-size: 26px; font-weight: 700; }
				.bs-last.ok .head { color: #16a34a; }
				.bs-last.bad .head { color: #dc2626; }
				.bs-last .grid { display: flex; flex-wrap: wrap; gap: 8px 28px; margin-top: 10px; font-size: 18px; }
				.bs-last .grid b { font-size: 20px; }
				.bs-last .msg { margin-top: 8px; font-size: 17px; }
				.bs-table { width: 100%; border-collapse: collapse; background: var(--card-bg); }
				.bs-table th { text-align: left; font-size: 12px; color: var(--text-muted); padding: 8px 10px; border-bottom: 1px solid var(--border-color); }
				.bs-table td { padding: 8px 10px; border-bottom: 1px solid var(--border-color); font-size: 14px; }
				.bs-dot { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 6px; }
			</style>
			<div class="bs-label">${__("1. Operation")}</div>
			<div class="bs-ops"><span class="text-muted">${__("Loading…")}</span></div>
			<div class="bs-label">${__("2. Scan bundle ticket")}</div>
			<input class="bs-input" autocomplete="off" placeholder="${__("Select the operation first")}" disabled>
			<div class="bs-stats">
				<div class="bs-stat"><div class="n ok-count">0</div><div class="t">${__("Bundles booked")}</div></div>
				<div class="bs-stat"><div class="n ok-pcs">0</div><div class="t">${__("Pieces booked")}</div></div>
				<div class="bs-stat"><div class="n bad-count">0</div><div class="t">${__("Not booked")}</div></div>
			</div>
			<div class="bs-last"><div class="text-muted" style="font-size:17px">${__("The last scan shows here.")}</div></div>
			<div class="bs-label">${__("Scanned now")}</div>
			<table class="bs-table">
				<thead><tr><th>${__("Time")}</th><th>${__("Bundle")}</th><th>${__("Style")}</th><th>${__("Color")}</th>
					<th>${__("Size")}</th><th>${__("Pcs")}</th><th>${__("Result")}</th></tr></thead>
				<tbody><tr class="empty"><td colspan="7" class="text-muted">${__("Nothing scanned yet.")}</td></tr></tbody>
			</table>
		</div>`).appendTo(page.body);

	const $input = $root.find(".bs-input");
	const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));

	frappe.call("nexo_production.nexo_production.doctype.bundle.bundle.scan_operations").then((r) => {
		const ops = r.message || [];
		if (!ops.length) {
			$root.find(".bs-ops").html(`<span style="font-size:16px; color:#dc2626">${__(
				"You are not a Scan User of any operation. Ask your manager to add you in Operation > Scan Users."
			)}</span>`);
			return;
		}
		if (ops.length === 1) {
			// a department user: their operation is fixed
			$root.find(".bs-ops").html(`<div class="bs-op active" style="cursor:default">${esc(ops[0])}</div>`);
			$root.find(".bs-label").first().text(__("Department"));
			set_operation(ops[0]);
			return;
		}
		$root.find(".bs-ops").html(ops.map((o) => `<button class="bs-op" data-op="${esc(o)}">${esc(o)}</button>`).join(""));
		$root.find(".bs-op").on("click", function () {
			set_operation($(this).attr("data-op"));
		});
		let saved = null;
		try { saved = localStorage.getItem("bundle_scan_operation"); } catch (e) {}
		if (saved && ops.includes(saved)) set_operation(saved);
	});

	function set_operation(op) {
		operation = op;
		try { localStorage.setItem("bundle_scan_operation", op); } catch (e) {}
		$root.find(".bs-op[data-op]").removeClass("active").filter((_, el) => $(el).attr("data-op") === op).addClass("active");
		$input.prop("disabled", false).attr("placeholder", __("Scan for {0}…", [op])).focus();
		page.set_title(__("Bundle Scan: {0}", [op]));
	}

	// keep the cursor in the scan box so the scanner always types into it
	$root.on("click", (e) => {
		if (!$(e.target).is("button, a, input")) $input.focus();
	});

	$input.on("keydown", (e) => {
		if (e.key !== "Enter") return;
		e.preventDefault();
		const code = ($input.val() || "").trim();
		$input.val("");
		if (!code || !operation) return;
		frappe
			.call({
				method: "nexo_production.nexo_production.doctype.bundle.bundle.scan_bundle",
				args: { bundle: code, operation: operation },
			})
			.then((r) => show(r.message || { ok: false, bundle: code, message: __("No answer from the server.") }))
			.always(() => $input.focus());
	});

	function show(d) {
		if (d.ok) {
			ok_count += 1;
			ok_pcs += d.qty;
		} else {
			bad_count += 1;
			frappe.utils.play_sound("error");
		}
		$root.find(".ok-count").text(ok_count);
		$root.find(".ok-pcs").text(ok_pcs);
		$root.find(".bad-count").text(bad_count);

		const next = d.ok ? (d.next_operation ? __("Next: {0}", [d.next_operation]) : __("All operations done")) : "";
		$root.find(".bs-last").attr("class", "bs-last " + (d.ok ? "ok" : "bad")).html(`
			<div class="head">${d.ok ? "✔ " + __("Booked in {0}", [esc(operation)]) : "✖ " + __("Not booked")} &nbsp; ${esc(d.bundle)}</div>
			${d.ok ? `<div class="grid">
				<div>${__("Style")}: <b>${esc(d.style)}</b></div>
				<div>${__("Color")}: <b>${esc(d.color)}</b></div>
				<div>${__("Size")}: <b>${esc(d.size)}</b></div>
				${d.team ? `<div>${__("Team")}: <b>${esc(d.team)}</b></div>` : ""}
				<div>${__("Pcs")}: <b>${d.qty}</b></div>
			</div>
			<div class="msg">${esc(next)}</div>` : `<div class="msg">${d.message || ""}</div>`}`);

		const time = frappe.datetime.now_time().slice(0, 5);
		const reason = d.ok ? __("Booked") : esc($("<div>").html(d.message || "").text());
		$root.find(".bs-table tbody .empty").remove();
		$root.find(".bs-table tbody").prepend(`<tr>
			<td>${time}</td>
			<td><a href="/app/bundle/${encodeURIComponent(d.bundle)}">${esc(d.bundle)}</a></td>
			<td>${esc(d.style)}</td><td>${esc(d.color)}</td><td>${esc(d.size)}</td><td>${d.ok ? d.qty : ""}</td>
			<td><span class="bs-dot" style="background:${d.ok ? "#16a34a" : "#dc2626"}"></span>${reason}</td></tr>`);
	}
};
