// Import Learning: what the Customer Order Import learned from users' decisions, and where it came from.
// Route: /app/import-learning?section=<section>
//
// Every figure is read from the stored data by learning.get_overview; nothing is estimated. Changes to a
// mapping (Disable, Enable, Correct) go to learning.py, which checks the user's role and the mapping again
// on the server and records each change as a learning event.

const IL_API = "nexo_production.nexo_production.doctype.customer_order_import.learning.";
const IL_SECTIONS = [
	["overview", __("Overview")],
	["mappings", __("Mappings")],
	["conflicts", __("Conflicts")],
	["pending", __("Pending Decisions")],
	["templates", __("Templates")],
	["history", __("History")],
];
const IL_TONE = {
	"Approved for Learning": "green", "Not Approved": "red", "Recorded Only": "blue",
	Approved: "green", Disabled: "gray",
	Unresolved: "red", "Overrides General": "orange", Duplicate: "red",
};

frappe.pages["import-learning"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Import Learning"), single_column: true });
	wrapper.import_learning = new ImportLearning(page);
};

frappe.pages["import-learning"].on_page_show = function (wrapper) {
	wrapper.import_learning && wrapper.import_learning.show();
};

const il_esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));

class ImportLearning {
	constructor(page) {
		this.page = page;
		this.data = null;
		this.section = "overview";
		this.$root = $(`<div class="il" aria-live="polite"></div>`).appendTo(page.body);
		this.customer = page.add_field({
			fieldname: "customer", label: __("Customer"), fieldtype: "Link", options: "Customer",
			change: () => this.load(),
		});
		this.mapping_type = page.add_field({
			fieldname: "mapping_type", label: __("Mapping Type"), fieldtype: "Select",
			options: ["", "Style", "Team", "Color", "Size", "Item", "Customer", "Column", "Date Format", "Worksheet", "Order Details"],
			change: () => this.load(),
		});
		page.set_secondary_action(__("Refresh"), () => this.load());
		$(window).on("popstate.import_learning", () => frappe.get_route()[0] === "import-learning" && this.from_url());
	}

	show() {
		this.from_url(true);
		this.load();
	}

	from_url(quiet) {
		const section = new URLSearchParams(window.location.search).get("section");
		this.section = IL_SECTIONS.some(([k]) => k === section) ? section : "overview";
		if (!quiet && this.data) this.render();
	}

	go(section) {
		this.section = section;
		const url = new URL(window.location.href);
		url.searchParams.set("section", section);
		window.history.pushState({}, "", url.pathname + url.search);
		this.render();
	}

	load() {
		this.$root.html(`<div class="il-loading">${__("Loading...")}</div>`);
		return frappe
			.call({
				method: IL_API + "get_overview",
				args: { customer: this.customer.get_value() || null, mapping_type: this.mapping_type.get_value() || null },
			})
			.then((r) => {
				this.data = r.message;
				this.render();
			});
	}

	// ------------------------------------------------------------ rendering

	render() {
		const d = this.data;
		if (!d) return;
		const counts = { conflicts: d.metrics.conflicts, pending: d.metrics.pending };
		const tabs = IL_SECTIONS.map(([key, label]) => {
			const n = counts[key];
			const badge = n ? `<span class="count ${key === "conflicts" ? "red" : ""}">${n}</span>` : "";
			return `<button class="il-tab" role="tab" aria-selected="${key === this.section}" data-section="${key}">${label}${badge}</button>`;
		}).join("");
		this.$root.html(`
			<p class="il-intro">${__("What the import learned from users' decisions: aliases of styles, teams, colors, sizes, items and customers, and each customer's template. Only a user's explicit decision is learned; every figure here is counted from the stored records.")}</p>
			<div class="il-tabs" role="tablist" aria-label="${__("Sections")}">${tabs}</div>
			<div class="il-main"></div>`);
		this.$root.find(".il-tab").on("click", (e) => this.go($(e.currentTarget).data("section")));
		const $main = this.$root.find(".il-main");
		$main.html(this["render_" + this.section]());
		$main.find("[data-alias]")
			.on("click", (e) => {
				if ($(e.target).closest("a").length) return; // a link inside the row opens its own page
				e.preventDefault();
				this.open_mapping($(e.currentTarget).data("alias"));
			})
			.on("keydown", (e) => e.key === "Enter" && $(e.currentTarget).trigger("click"));
		$main.find("[data-go]").on("click", (e) => this.go($(e.currentTarget).data("go")));
	}

	metric(label, value, opts = {}) {
		const tag = opts.go ? "button" : "div";
		return `<${tag} class="il-metric${opts.alert && value ? " alert" : ""}" ${opts.go ? `data-go="${opts.go}"` : ""}>
			<span class="lbl">${label}</span><span class="val">${format_number(value || 0, null, 0)}</span>
			${opts.sub ? `<span class="sub">${opts.sub}</span>` : ""}</${tag}>`;
	}

	panel(title, body, right) {
		return `<section class="il-panel"><header><h3>${title}</h3>${right ? `<span class="right">${right}</span>` : ""}</header>${body}</section>`;
	}

	empty(title, text) {
		return `<div class="il-empty"><strong>${title}</strong>${text || ""}</div>`;
	}

	pill(text) {
		return `<span class="il-pill ${IL_TONE[text] || ""}">${il_esc(__(text))}</span>`;
	}

	when(value) {
		return value ? il_esc(frappe.datetime.str_to_user(value)) : "";
	}

	table(head, rows, empty) {
		if (!rows.length) return empty;
		const th = head.map(([label, cls]) => `<th class="${cls || ""}">${label}</th>`).join("");
		return `<div class="il-table-wrap"><table class="il-table stack"><thead><tr>${th}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
	}

	change_text(e) {
		// "suggested -> chosen" only when they differ; one value when the user kept the suggestion.
		if (e.suggested && e.chosen && e.suggested !== e.chosen) return `${il_esc(e.suggested)} &rarr; ${il_esc(e.chosen)}`;
		return il_esc(e.chosen || e.suggested || "");
	}

	td(label, html, cls) {
		// One child, so a phone's labelled list keeps the value and its second line together.
		return `<td data-label="${il_esc(label)}" class="${cls || ""}"><div>${html}</div></td>`;
	}

	mapping_rows(list, opts = {}) {
		return list.map((a) => `<tr class="clickable" data-alias="${il_esc(a.name)}" tabindex="0">
			${this.td(__("Text in File"), `<span class="code">${il_esc(a.text_in_file)}</span><span class="sub">${il_esc(__(a.alias_for))}</span>`)}
			${this.td(__("Links To"), il_esc(a.link_name))}
			${this.td(__("Customer"), a.customer ? il_esc(a.customer) : `<span class="muted">${__("All customers")}</span>`)}
			${opts.status ? this.td(__("Status"), this.pill(a.status)) : ""}
			${this.td(__("Confidence"), il_esc(__(a.confidence || "")))}
			${this.td(__("Times Used"), format_number(a.usage_count || 0, null, 0), "num")}
			${this.td(__("Confirmed"), `${this.when(a.confirmed_on)}<span class="sub">${il_esc(a.confirmed_by || "")}</span>`)}
		</tr>`);
	}

	mapping_head(opts = {}) {
		return [[__("Text in File")], [__("Links To")], [__("Customer")]]
			.concat(opts.status ? [[__("Status")]] : [])
			.concat([[__("Confidence")], [__("Times Used"), "num"], [__("Confirmed")]]);
	}

	render_overview() {
		const d = this.data;
		const m = d.metrics;
		const metrics = `<div class="il-metrics" role="group" aria-label="${__("Learning figures")}">
			${this.metric(__("Learning Events"), m.events, { go: "history", sub: __("{0} approved, {1} not approved", [m.approved_events, m.not_approved_events]) })}
			${this.metric(__("Approved Mappings"), m.approved, { go: "mappings", sub: __("{0} for one customer, {1} for all", [m.customer_specific, m.general]) })}
			${this.metric(__("Pending Decisions"), m.pending, { go: "pending", alert: true })}
			${this.metric(__("Conflicts"), m.conflicts, { go: "conflicts", alert: true })}
			${this.metric(__("Disabled Mappings"), m.disabled, { go: "mappings" })}
			${this.metric(__("Times Mappings Used"), m.uses, { sub: __("Imports in which an alias linked rows") })}
		</div>`;
		const customers = this.table(
			[[__("Customer")], [__("Approved Mappings"), "num"]],
			d.customers.map((c) => `<tr>${this.td(__("Customer"), il_esc(c.customer))}${this.td(__("Approved Mappings"), format_number(c.count, null, 0), "num")}</tr>`),
			this.empty(__("No customer-specific mappings yet"), __("They are saved when a user confirms a match in an import."))
		);
		const recent = this.table(this.mapping_head(), this.mapping_rows(d.recent.slice(0, 10)),
			this.empty(__("Nothing learned yet"), __("Confirm matches in an import's Order Summary to teach the import.")));
		const frequent = this.table(this.mapping_head(), this.mapping_rows(d.frequent.slice(0, 10)),
			this.empty(__("No mapping used yet"), __("A mapping is counted when it links rows of an import on its own.")));
		return `${metrics}
			<div class="il-cols">
				<div>${this.panel(__("Recently Learned"), recent)}</div>
				<div>${this.panel(__("Frequently Used"), frequent)}</div>
			</div>
			${this.panel(__("Customer-Specific Mappings"), customers, __("Approved, by customer"))}`;
	}

	render_mappings() {
		const d = this.data;
		return this.panel(__("Recently Learned"), this.table(this.mapping_head(), this.mapping_rows(d.recent), this.empty(__("Nothing learned yet"))))
			+ this.panel(__("Frequently Used"), this.table(this.mapping_head(), this.mapping_rows(d.frequent), this.empty(__("No mapping used yet"))))
			+ this.panel(__("Disabled Mappings"), this.table(this.mapping_head({ status: true }), this.mapping_rows(d.disabled, { status: true }),
				this.empty(__("No disabled mappings"))), __("Kept with their history, never used"));
	}

	render_conflicts() {
		const rows = this.data.conflicts.map((c) => `<tr class="clickable" data-alias="${il_esc(c.alias)}" tabindex="0">
			${this.td(__("Kind"), this.pill(c.kind))}
			${this.td(__("Text in File"), `<span class="code">${il_esc(c.text)}</span><span class="sub">${il_esc(__(c.mapping_type || ""))}</span>`)}
			${this.td(__("Customer"), c.customer ? il_esc(c.customer) : `<span class="muted">${__("All customers")}</span>`)}
			${this.td(__("Approved Mapping"), il_esc(c.approved))}
			${this.td(__("Other"), il_esc(c.other) + (c.import ? `<span class="sub">${il_esc(c.import)} &middot; ${il_esc(c.user || "")}</span>` : ""))}
		</tr>`);
		const note = `<p class="il-note">${__("Unresolved: a user chose another record than an approved mapping says; the mapping was not changed. Overrides General: this customer's mapping differs from the one for all customers (the customer's is used). Duplicate: two approved mappings for one text. Open a mapping to disable or correct it.")}</p>`;
		return this.panel(__("Conflicting Mappings"), note + this.table(
			[[__("Kind")], [__("Text in File")], [__("Customer")], [__("Approved Mapping")], [__("Other")]], rows,
			this.empty(__("No conflicts"), __("No decision disagrees with an approved mapping."))));
	}

	render_pending() {
		const rows = this.data.pending.map((p) => `<tr>
			${this.td(__("Text in File"), `<span class="code">${il_esc(p.text_in_file)}</span><span class="sub">${il_esc(__(p.match_for))}</span>`)}
			${this.td(__("Suggested"), il_esc(p.proposed || "") + `<span class="sub">${il_esc(__(p.category || ""))}</span>`)}
			${this.td(__("Rows"), format_number(p.rows || 0, null, 0), "num")}
			${this.td(__("Customer"), il_esc(p.customer || ""))}
			${this.td(__("Import"), `<a href="/app/order-summary/${encodeURIComponent(p.parent)}?section=matching">${il_esc(p.parent)}</a>`)}
		</tr>`);
		const note = `<p class="il-note">${__("Suggestions in open imports that no user confirmed or rejected yet. Nothing is learned from them until a user decides in the import's Order Summary.")}</p>`;
		return this.panel(__("Pending Decisions"), note + this.table(
			[[__("Text in File")], [__("Suggested")], [__("Rows"), "num"], [__("Customer")], [__("Import")]], rows,
			this.empty(__("Nothing waiting"), __("Every suggestion in open imports has a decision."))));
	}

	render_templates() {
		const rows = this.data.templates.map((t) => `<tr>
			${this.td(__("Template"), `<a href="/app/customer-order-import-template/${encodeURIComponent(t.name)}">${il_esc(t.name)}</a>${t.disabled ? `<span class="sub">${__("Disabled")}</span>` : ""}`)}
			${this.td(__("Customer"), t.customer ? il_esc(t.customer) : `<span class="muted">${__("All customers")}</span>`)}
			${this.td(__("Column Mappings"), format_number(t.columns || 0, null, 0), "num")}
			${this.td(__("Sheets Left Out"), format_number(t.skip_sheets || 0, null, 0), "num")}
			${this.td(__("Date Order"), il_esc(__(t.date_order || "")) || `<span class="muted">${__("Not set")}</span>`)}
			${this.td(__("Last Changed"), this.when(t.modified))}
		</tr>`);
		const note = `<p class="il-note">${__("Column mappings, the sheets to leave out and the date order of each customer's files. Learned when a user saves a template or makes a Customer Order; every change is in History.")}</p>`;
		return this.panel(__("Customer Templates"), note + this.table(
			[[__("Template")], [__("Customer")], [__("Column Mappings"), "num"], [__("Sheets Left Out"), "num"], [__("Date Order")], [__("Last Changed")]],
			rows, this.empty(__("No templates yet"))));
	}

	render_history() {
		const rows = this.data.events.map((e) => `<tr ${e.alias ? `class="clickable" data-alias="${il_esc(e.alias)}" tabindex="0"` : ""}>
			${this.td(__("Event"), `${il_esc(__(e.event_type))}<span class="sub">${il_esc(__(e.mapping_type || ""))}</span>`)}
			${this.td(__("Learning Status"), this.pill(e.learning_status))}
			${this.td(__("Text in File"), `<span class="wrap">${il_esc(e.text_in_file || "")}</span>`)}
			${this.td(__("Change"), this.change_text(e))}
			${this.td(__("Customer"), il_esc(e.customer || ""))}
			${this.td(__("Import"), e.customer_order_import ? `<a href="/app/customer-order-import/${encodeURIComponent(e.customer_order_import)}">${il_esc(e.customer_order_import)}</a>` : "")}
			${this.td(__("User"), `${il_esc(e.user || "")}<span class="sub">${this.when(e.event_time)}</span>`)}
		</tr>`);
		const link = `<a href="/app/customer-order-import-learning-event">${__("All learning events")}</a>`;
		return this.panel(__("Latest Learning Events"), this.table(
			[[__("Event")], [__("Learning Status")], [__("Text in File")], [__("Change")], [__("Customer")], [__("Import")], [__("User")]],
			rows, this.empty(__("No learning events yet"))), link);
	}

	// ------------------------------------------------------------ one mapping

	open_mapping(name) {
		frappe.call({ method: IL_API + "get_mapping", args: { name } }).then((r) => this.mapping_dialog(r.message));
	}

	mapping_dialog(d) {
		const a = d.mapping;
		const field = (label, value) => `<div><span class="lbl">${label}</span><span class="val">${value || `<span class="muted">-</span>`}</span></div>`;
		const details = `<div class="il-dl">
			${field(__("Text in File"), `<span class="code">${il_esc(a.text_in_file)}</span>`)}
			${field(__("Links To"), `${il_esc(__(a.alias_for))} ${il_esc(a.link_name)}`)}
			${field(__("Customer"), a.customer ? il_esc(a.customer) : __("All customers"))}
			${field(__("Status"), this.pill(a.status))}
			${field(__("Source"), il_esc(__(a.source || "")))}
			${field(__("Confidence"), il_esc(__(a.confidence || "")))}
			${field(__("Times Confirmed"), format_number(a.times_confirmed || 0, null, 0))}
			${field(__("Times Used"), format_number(a.usage_count || 0, null, 0))}
			${field(__("Last Used On"), this.when(a.last_used_on))}
			${field(__("Confirmed By"), `${il_esc(a.confirmed_by || "")} <span class="muted">${this.when(a.confirmed_on)}</span>`)}
			${field(__("Customer Order Import"), a.source_import ? `<a href="/app/customer-order-import/${encodeURIComponent(a.source_import)}">${il_esc(a.source_import)}</a>` : "")}
			${field(__("Replaces / Replaced By"), [a.replaces, a.replaced_by].filter(Boolean).map(il_esc).join(" / "))}
		</div>`;
		const events = this.table(
			[[__("Event")], [__("Change")], [__("Import")], [__("User")]],
			d.events.map((e) => `<tr>
				${this.td(__("Event"), `${il_esc(__(e.event_type))}<span class="sub">${this.pill(e.learning_status)}</span>`)}
				${this.td(__("Change"), this.change_text(e) + (e.note ? `<span class="sub">${il_esc(e.note)}</span>` : ""))}
				${this.td(__("Import"), il_esc(e.customer_order_import || ""))}
				${this.td(__("User"), `${il_esc(e.user || "")}<span class="sub">${this.when(e.event_time)}</span>`)}
			</tr>`),
			`<p class="il-note">${__("No learning events for this mapping.")}</p>`
		);
		const versions = this.table(
			[[__("Changed")], [__("Field")], [__("From")], [__("To")]],
			d.versions.flatMap((v) => v.changes.map((c) => `<tr>
				${this.td(__("Changed"), `${this.when(v.when)}<span class="sub">${il_esc(v.user)}${v.alias !== a.name ? " &middot; " + il_esc(v.alias) : ""}</span>`)}
				${this.td(__("Field"), il_esc(c.field))}${this.td(__("From"), il_esc(c.from))}${this.td(__("To"), il_esc(c.to))}
			</tr>`)),
			`<p class="il-note">${__("No changes since it was saved.")}</p>`
		);
		const dialog = new frappe.ui.Dialog({
			title: __("Mapping {0}", [a.name]),
			size: "extra-large",
			fields: [{ fieldtype: "HTML", fieldname: "body" }],
		});
		dialog.fields_dict.body.$wrapper.html(`<div class="il il-dialog">${details}<h4>${__("Learning History")}</h4>${events}<h4>${__("Versions")}</h4>${versions}</div>`);
		if (d.can_manage) {
			if (a.status === "Approved") {
				dialog.set_primary_action(__("Correct"), () => this.correct(a, dialog));
				dialog.set_secondary_action_label(__("Disable"));
				dialog.set_secondary_action(() => this.change(a, "disable_mapping", __("Disable Mapping"), dialog));
			} else if (!a.replaced_by) {
				dialog.set_primary_action(__("Enable"), () => this.change(a, "enable_mapping", __("Enable Mapping"), dialog));
			}
		}
		dialog.show();
	}

	change(a, method, title, parent) {
		frappe.prompt(
			[{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 }],
			(v) => {
				frappe.call({ method: IL_API + method, args: { name: a.name, reason: v.reason }, freeze: true }).then(() => {
					parent.hide();
					frappe.show_alert({ message: __("Saved"), indicator: "green" });
					this.load();
				});
			},
			title,
			__("Save")
		);
	}

	correct(a, parent) {
		const d = new frappe.ui.Dialog({
			title: __("Correct Mapping"),
			fields: [
				{ fieldtype: "HTML", options: `<p class="text-muted">${__("'{0}' links to {1} now. The old mapping is disabled and kept; a new one replaces it.", [il_esc(a.text_in_file), il_esc(a.link_name)])}</p>` },
				{ fieldname: "link", fieldtype: "Link", options: a.alias_for, label: __("Link To"), reqd: 1 },
				{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 },
			],
			primary_action_label: __("Save"),
			primary_action: (v) => {
				frappe.call({ method: IL_API + "correct_mapping", args: { name: a.name, link: v.link, reason: v.reason }, freeze: true }).then((r) => {
					d.hide();
					parent.hide();
					frappe.show_alert({ message: __("Corrected: {0}", [r.message.alias]), indicator: "green" });
					this.load();
				});
			},
		});
		d.show();
	}
}
