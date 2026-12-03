// Warehouse Layout: draw a store's floor plan by drag and drop (racks, pallet zones, walls, doors, offices, text),
// give each rack its own Warehouse, then see what stock is on which rack and find an item on the floor.
frappe.pages["warehouse-floor-plan"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Warehouse Floor Plan"), single_column: true });
	const API = "nexo_production.nexo_production.page.warehouse_floor_plan.warehouse_floor_plan.";
	const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
	const num = (v) => format_number(v || 0, null, v % 1 ? 1 : 0);
	const money = (v) => format_currency(v || 0, frappe.defaults.get_default("currency"), 0);
	const can_edit = frappe.user.has_role(["System Manager", "Stock Manager"]);
	const SNAP = 0.25; // metres
	const TYPES = {
		rack: { label: __("Rack"), w: 2.4, d: 1, prefix: "R-", color: "#2a78d6", levels: 4, bays: 2, icon: "▤" },
		pallet: { label: __("Pallet Zone"), w: 2.4, d: 2.4, prefix: "P-", color: "#8b5cf6", icon: "▦" },
		wall: { label: __("Wall"), w: 6, d: 0.25, icon: "▬" },
		door: { label: __("Door / Gate"), w: 3, d: 0.4, icon: "⇆" },
		office: { label: __("Office / Table"), w: 4, d: 3, icon: "▢" },
		label: { label: __("Text"), w: 4, d: 1, icon: "T" },
	};
	const RACK_COLORS = ["#2a78d6", "#8b5cf6", "#0ea5b7", "#eb6834", "#e5487a", "#6b7280"];
	const is_rack = (o) => o.type === "rack" || o.type === "pallet";

	let state = {
		store: "", stores: [], mode: can_edit ? "edit" : "view", scale: 32,
		floor_width: 30, floor_depth: 20, objects: [], stock: {},
		selected: null, dirty: false, undo: [], search: "",
	};

	const $root = $(`<div class="wl">
		<style>
			.wl { padding: 4px 0 40px; user-select: none; }
			.wl-bar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 12px; }
			.wl-bar select, .wl-bar input { height: 32px; padding: 4px 8px; border-radius: 6px; border: 1px solid var(--border-color);
				background: var(--control-bg, var(--card-bg)); color: var(--text-color); }
			.wl-seg { display: inline-flex; border: 1px solid var(--border-color); border-radius: 6px; overflow: hidden; }
			.wl-seg button { border: 0; background: var(--card-bg); color: var(--text-color); padding: 6px 12px; font-size: 13px; cursor: pointer; }
			.wl-seg button + button { border-left: 1px solid var(--border-color); }
			.wl-seg button.on { background: var(--primary); color: #fff; }
			.wl-btn { border: 1px solid var(--border-color); background: var(--card-bg); color: var(--text-color); border-radius: 6px; height: 32px; padding: 0 10px; cursor: pointer; font-size: 13px; }
			.wl-btn:hover { border-color: var(--primary); }
			.wl-dirty { color: #d97706; font-size: 12px; font-weight: 600; }
			.wl-main { display: grid; grid-template-columns: 150px 1fr 290px; gap: 12px; align-items: start; }
			.wl-main.view { grid-template-columns: 1fr 320px; }
			.wl-main.view .wl-palette { display: none; }
			@media (max-width: 1100px) { .wl-main, .wl-main.view { grid-template-columns: 1fr; } }
			.wl-card { background: var(--card-bg); border: 1px solid var(--border-color); border-radius: 12px; padding: 12px; }
			.wl-card h5 { margin: 0 0 8px; font-size: 13px; font-weight: 700; text-transform: uppercase; color: var(--text-muted); letter-spacing: .3px; }
			.wl-pal { display: flex; align-items: center; gap: 8px; padding: 8px; border: 1px dashed var(--border-color); border-radius: 8px;
				margin-bottom: 8px; cursor: grab; font-size: 13px; background: var(--card-bg); }
			.wl-pal:hover { border-color: var(--primary); }
			.wl-pal i { font-style: normal; width: 22px; text-align: center; font-size: 16px; }
			.wl-hint { font-size: 11px; color: var(--text-muted); line-height: 1.5; margin-top: 6px; }
			.wl-scroll { overflow: auto; max-height: calc(100vh - 230px); border-radius: 12px; border: 1px solid var(--border-color); background: var(--card-bg); padding: 26px 12px 12px 34px; position: relative; }
			.wl-floor { position: relative; background-color: var(--card-bg); border: 2px solid var(--text-muted); box-sizing: content-box; }
			.wl-ruler { position: absolute; font-size: 10px; color: var(--text-muted); }
			.wl-obj { position: absolute; box-sizing: border-box; display: flex; align-items: center; justify-content: center; text-align: center;
				font-size: 11px; line-height: 1.15; overflow: hidden; border-radius: 3px; }
			.wl.edit .wl-obj { cursor: move; }
			.wl-obj.rack, .wl-obj.pallet { border: 2px solid; color: var(--text-color); font-weight: 600; }
			.wl-obj.wall { background: var(--text-color); border-radius: 1px; }
			.wl-obj.door { border: 2px dashed #9ca3af; color: var(--text-muted); background: transparent; }
			.wl-obj.office { border: 1px solid #9ca3af; background: var(--subtle-fg, rgba(0,0,0,.04)); color: var(--text-muted); }
			.wl-obj.label { color: var(--text-color); font-size: 14px; font-weight: 700; border: 1px dashed transparent; }
			.wl.edit .wl-obj.label { border-color: var(--border-color); }
			.wl-obj.sel { outline: 2px solid var(--primary); outline-offset: 2px; z-index: 5; }
			.wl-obj.overlap { box-shadow: 0 0 0 2px #dc2626 inset; }
			.wl-obj .sub { display: block; font-weight: 400; font-size: 10px; color: var(--text-muted); }
			.wl-obj .h { position: absolute; right: 0; bottom: 0; width: 12px; height: 12px; cursor: nwse-resize; background: var(--primary); border-radius: 3px 0 2px 0; display: none; }
			.wl.edit .wl-obj.sel .h { display: block; }
			.wl.view .wl-obj.rack, .wl.view .wl-obj.pallet { cursor: pointer; }
			.wl.view .wl-obj.dim { opacity: .25; }
			.wl.view .wl-obj.hit { outline: 3px solid #16a34a; outline-offset: 2px; z-index: 6; }
			.wl-side .row { display: flex; gap: 8px; align-items: center; margin-bottom: 8px; font-size: 13px; }
			.wl-side .row label { width: 78px; color: var(--text-muted); font-size: 12px; flex: none; }
			.wl-side .row input, .wl-side .row select { flex: 1; min-width: 0; height: 30px; padding: 3px 8px; border-radius: 6px; border: 1px solid var(--border-color);
				background: var(--control-bg, var(--card-bg)); color: var(--text-color); }
			.wl-side .btns { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
			.wl-sw { display: flex; gap: 6px; } .wl-sw span { width: 22px; height: 22px; border-radius: 5px; cursor: pointer; border: 2px solid transparent; }
			.wl-sw span.on { border-color: var(--text-color); }
			.wl-t { width: 100%; border-collapse: collapse; font-size: 12px; margin-top: 6px; }
			.wl-t td, .wl-t th { padding: 5px 4px; border-bottom: 1px solid var(--border-color); text-align: right; }
			.wl-t th { font-size: 10px; text-transform: uppercase; color: var(--text-muted); font-weight: 600; }
			.wl-t .l { text-align: left; }
			.wl-grid { display: grid; gap: 3px; margin: 8px 0; }
			.wl-grid div { border: 1px solid var(--border-color); border-radius: 3px; font-size: 10px; color: var(--text-muted); text-align: center; padding: 4px 0; }
			.wl-stat { display: flex; gap: 14px; margin: 4px 0 8px; } .wl-stat b { display: block; font-size: 18px; } .wl-stat span { font-size: 11px; color: var(--text-muted); }
			.wl-legend { display: flex; gap: 10px; align-items: center; font-size: 11px; color: var(--text-muted); margin-top: 8px; }
			.wl-legend i { display: inline-block; width: 70px; height: 8px; border-radius: 4px; background: linear-gradient(90deg, rgba(42,120,214,.12), rgba(42,120,214,.9)); }
			.wl-empty { color: var(--text-muted); font-size: 13px; text-align: center; padding: 30px 0; }
		</style>
		<div class="wl-bar">
			<select class="f-store" style="min-width:240px"></select>
			<div class="wl-seg mode">${can_edit ? `<button data-m="edit">✎ ${__("Design")}</button>` : ""}<button data-m="view">▦ ${__("Stock View")}</button></div>
			<div class="wl-seg"><button class="z-out" title="${__("Zoom out")}">−</button><button class="z-in" title="${__("Zoom in")}">+</button></div>
			<button class="wl-btn b-undo edit-only" title="Ctrl+Z">↶ ${__("Undo")}</button>
			<button class="wl-btn b-row edit-only">${__("Add Rack Row")}</button>
			<input class="f-search view-only" list="wl-items" placeholder="${__("Find an item on the floor…")}" style="min-width:260px">
			<datalist id="wl-items"></datalist>
			<span class="wl-dirty"></span>
		</div>
		<div class="wl-main">
			<div class="wl-palette wl-card"><h5>${__("Drag to floor")}</h5>
				${Object.entries(TYPES).map(([t, c]) => `<div class="wl-pal" draggable="true" data-type="${t}"><i>${c.icon}</i>${c.label}</div>`).join("")}
				<div class="wl-hint">${__("Drag onto the floor, or click to add. Move by dragging, resize from the corner. Delete key removes, arrows nudge, Ctrl+D copies, Ctrl+Z undoes.")}</div>
			</div>
			<div class="wl-scroll"><div class="wl-floor"></div></div>
			<div class="wl-side wl-card"></div>
		</div>
	</div>`).appendTo(page.body);
	const $floor = $root.find(".wl-floor");
	const $side = $root.find(".wl-side");

	if (can_edit) {
		page.set_primary_action(__("Save"), () => save(), "save");
		page.add_inner_button(__("Make Rack Warehouses"), () => make_warehouses());
	}
	page.add_inner_button(__("Stock Dashboard"), () => frappe.set_route("stock-dashboard"));

	// ---------- loading
	frappe.call(API + "get_stores").then((r) => {
		state.stores = r.message || [];
		const by_co = {};
		state.stores.forEach((s) => (by_co[s.company] = by_co[s.company] || []).push(s));
		$root.find(".f-store").html(`<option value="">${__("Pick a store…")}</option>` + Object.entries(by_co).map(([co, list]) =>
			`<optgroup label="${esc(co)}">${list.map((s) => `<option value="${esc(s.name)}">${esc(s.name)}${s.has_layout ? " ✓" : ""}</option>`).join("")}</optgroup>`).join(""));
		const first = (frappe.route_options && frappe.route_options.warehouse) || (state.stores.find((s) => s.has_layout) || {}).name;
		frappe.route_options = null;
		if (first) $root.find(".f-store").val(first).trigger("change");
		else render();
	});
	$root.find(".f-store").on("change", function () {
		const w = $(this).val();
		if (state.dirty && !window.confirm(__("You have unsaved changes on this layout. Leave without saving?"))) return $(this).val(state.store);
		load(w);
	});
	function load(w) {
		state.store = w;
		if (!w) return render();
		frappe.call({ method: API + "get_layout", args: { warehouse: w } }).then((r) => apply(r.message, false));
	}
	function apply(d, keep_selection) {
		state.floor_width = d.floor_width;
		state.floor_depth = d.floor_depth;
		state.objects = d.objects || [];
		state.stock = d.stock || {};
		state.receiving = d.receiving || state.store;
		if (!keep_selection) state.selected = null;
		state.dirty = false;
		state.undo = [];
		if (!d.saved && can_edit) state.mode = "edit";
		fill_items();
		render();
	}
	$(window).on("beforeunload.wl", () => (state.dirty ? true : undefined));

	// ---------- toolbar
	$root.find(".mode").on("click", "button", function () { state.mode = $(this).attr("data-m"); state.selected = null; render(); });
	$root.find(".z-in").on("click", () => { state.scale = Math.min(state.scale + 8, 80); render(); });
	$root.find(".z-out").on("click", () => { state.scale = Math.max(state.scale - 8, 12); render(); });
	$root.find(".b-undo").on("click", () => undo());
	$root.find(".b-row").on("click", () => rack_row_dialog());
	$root.find(".f-search").on("input", function () { state.search = $(this).val().trim().toLowerCase(); render(); });

	// ---------- helpers
	const snap = (v) => Math.round(v / SNAP) * SNAP;
	const clamp = (v, lo, hi) => Math.max(lo, Math.min(v, hi));
	const sel = () => state.objects.find((o) => o.id === state.selected);
	const uid = () => Math.random().toString(36).slice(2, 10);
	function remember() {
		state.undo.push(JSON.stringify({ objects: state.objects, floor_width: state.floor_width, floor_depth: state.floor_depth }));
		if (state.undo.length > 60) state.undo.shift();
		state.dirty = true;
	}
	function undo() {
		const last = state.undo.pop();
		if (!last) return;
		const s = JSON.parse(last);
		Object.assign(state, s);
		if (!sel()) state.selected = null;
		state.dirty = true;
		render();
	}
	function next_name(type) {
		const p = TYPES[type].prefix;
		if (!p) return "";
		let n = 1;
		const used = new Set(state.objects.map((o) => o.name));
		while (used.has(p + String(n).padStart(2, "0"))) n++;
		return p + String(n).padStart(2, "0");
	}
	function make(type, x, y, extra = {}) {
		const t = TYPES[type];
		const o = Object.assign({
			id: uid(), type, name: type === "label" ? __("Aisle") : type === "door" ? __("Gate") : type === "office" ? __("Office") : next_name(type),
			x: 0, y: 0, w: t.w, d: t.d, levels: t.levels || 0, bays: t.bays || 0, color: t.color || null, warehouse: null,
		}, extra);
		o.x = snap(clamp(x, 0, state.floor_width - o.w));
		o.y = snap(clamp(y, 0, state.floor_depth - o.d));
		return o;
	}
	function free_spot(w, d) {
		for (let y = 1; y + d <= state.floor_depth; y += 0.5)
			for (let x = 1; x + w <= state.floor_width; x += 0.5)
				if (!state.objects.some((o) => o.type !== "label" && x < o.x + o.w && x + w > o.x && y < o.y + o.d && y + d > o.y)) return [x, y];
		return [1, 1];
	}
	function overlaps() {
		const solid = state.objects.filter((o) => o.type !== "label");
		const bad = new Set();
		for (let i = 0; i < solid.length; i++)
			for (let j = i + 1; j < solid.length; j++) {
				const a = solid[i], b = solid[j];
				if (a.x < b.x + b.w - 0.01 && a.x + a.w > b.x + 0.01 && a.y < b.y + b.d - 0.01 && a.y + a.d > b.y + 0.01) { bad.add(a.id); bad.add(b.id); }
			}
		return bad;
	}
	function stock_of(o) { return (o.warehouse && state.stock[o.warehouse]) || null; }
	function matches(o) {
		const s = stock_of(o);
		if (!state.search || !s) return false;
		return s.items.some((i) => i.item_code.toLowerCase().includes(state.search) || (i.item_name || "").toLowerCase().includes(state.search));
	}
	function fill_items() {
		const seen = {};
		Object.values(state.stock).forEach((s) => s.items.forEach((i) => (seen[i.item_code] = i.item_name)));
		$root.find("#wl-items").html(Object.entries(seen).map(([c, n]) => `<option value="${esc(c)}">${esc(n)}</option>`).join(""));
	}

	// ---------- drawing
	function render() {
		const s = state.scale, edit = state.mode === "edit";
		$root.toggleClass("edit", edit).toggleClass("view", !edit);
		$root.find(".wl-main").toggleClass("view", !edit);
		$root.find(".mode button").removeClass("on").filter(`[data-m="${state.mode}"]`).addClass("on");
		$root.find(".edit-only").toggle(edit);
		$root.find(".view-only").toggle(!edit);
		$root.find(".wl-dirty").text(state.dirty ? "● " + __("Not saved") : "");
		if (!state.store) {
			$floor.css({ width: 0, height: 0 }).empty();
			$root.find(".wl-scroll").find(".wl-ruler").remove();
			$side.html(`<div class="wl-empty">${__("Pick a store at the top to draw its layout.")}</div>`);
			return;
		}
		$floor.css({
			width: state.floor_width * s, height: state.floor_depth * s,
			backgroundImage: `linear-gradient(var(--border-color) 1px, transparent 1px), linear-gradient(90deg, var(--border-color) 1px, transparent 1px)`,
			backgroundSize: `${s}px ${s}px`,
		});
		rulers();
		const bad = edit ? overlaps() : new Set();
		const max_value = Math.max(1, ...state.objects.filter(is_rack).map((o) => (stock_of(o) || {}).value || 0));
		$floor.html(state.objects.map((o) => {
			let style = `left:${o.x * s}px;top:${o.y * s}px;width:${o.w * s}px;height:${o.d * s}px;`;
			let body = "";
			const cls = ["wl-obj", o.type];
			if (o.id === state.selected) cls.push("sel");
			if (bad.has(o.id)) cls.push("overlap");
			if (is_rack(o)) {
				const c = o.color || TYPES[o.type].color;
				const st = stock_of(o);
				if (edit) {
					const stripes = o.bays > 1 ? (o.w >= o.d
						? `repeating-linear-gradient(90deg, transparent 0 ${(o.w * s) / o.bays - 1}px, ${c}66 ${(o.w * s) / o.bays - 1}px ${(o.w * s) / o.bays}px)`
						: `repeating-linear-gradient(0deg, transparent 0 ${(o.d * s) / o.bays - 1}px, ${c}66 ${(o.d * s) / o.bays - 1}px ${(o.d * s) / o.bays}px)`) : "none";
					style += `border-color:${c};background:${c}22;background-image:${stripes};`;
					body = `<div>${esc(o.name)}<span class="sub">${o.type === "rack" ? `${o.levels || 1}×${o.bays || 1}` : ""}${o.warehouse ? " ✓" : ""}</span></div>`;
				} else {
					const a = st && st.value ? 0.12 + (st.value / max_value) * 0.78 : 0;
					style += `border-color:${c};background:${a ? `rgba(42,120,214,${a})` : "transparent"};${o.warehouse ? "" : "border-style:dashed;"}color:${a > 0.55 ? "#fff" : "var(--text-color)"};`;
					if (state.search) cls.push(matches(o) ? "hit" : "dim");
					body = `<div>${esc(o.name)}<span class="sub" style="color:inherit;opacity:.85">${!o.warehouse ? __("no warehouse") : st && st.items.length ? `${st.items.length} ${st.items.length === 1 ? __("item") : __("items")}` : __("empty")}</span></div>`;
				}
			} else if (o.type === "label" || o.type === "door" || o.type === "office") {
				body = esc(o.name);
				if (!edit && state.search) cls.push("dim");
			} else if (!edit && state.search) cls.push("dim");
			return `<div class="${cls.join(" ")}" data-id="${esc(o.id)}" style="${style}" title="${esc(o.name)}">${body}<div class="h"></div></div>`;
		}).join(""));
		edit ? side_edit() : side_view();
	}

	function rulers() {
		const $sc = $root.find(".wl-scroll");
		$sc.find(".wl-ruler").remove();
		const s = state.scale;
		const step = s < 20 ? 10 : 5;
		let html = "";
		for (let m = 0; m <= state.floor_width; m += step) html += `<div class="wl-ruler" style="left:${34 + m * s - 4}px;top:8px">${m}m</div>`;
		for (let m = step; m <= state.floor_depth; m += step) html += `<div class="wl-ruler" style="left:6px;top:${26 + m * s - 6}px">${m}m</div>`;
		$sc.append(html);
	}

	// ---------- side panel: design
	function side_edit() {
		const o = sel();
		if (!o) {
			const racks = state.objects.filter(is_rack);
			$side.html(`<h5>${__("Floor")}</h5>
				<div class="row"><label>${__("Width (m)")}</label><input type="number" step="0.5" min="5" class="p-fw" value="${state.floor_width}"></div>
				<div class="row"><label>${__("Depth (m)")}</label><input type="number" step="0.5" min="5" class="p-fd" value="${state.floor_depth}"></div>
				<div class="wl-stat"><div><b>${racks.filter((r) => r.type === "rack").length}</b><span>${__("racks")}</span></div>
					<div><b>${racks.filter((r) => r.type === "pallet").length}</b><span>${__("pallet zones")}</span></div>
					<div><b>${racks.filter((r) => r.warehouse).length}/${racks.length}</b><span>${__("have a warehouse")}</span></div></div>
				<div class="wl-hint">${__("Click a rack to change its name, size, levels and bays. When the layout is ready, Save, then Make Rack Warehouses so each rack can hold stock. Red outline = two things overlap.")}</div>`);
			$side.find(".p-fw, .p-fd").on("change", function () {
				remember();
				state.floor_width = Math.max(flt($side.find(".p-fw").val()), 5);
				state.floor_depth = Math.max(flt($side.find(".p-fd").val()), 5);
				render();
			});
			return;
		}
		const t = TYPES[o.type];
		const rack = is_rack(o);
		$side.html(`<h5>${esc(t.label)}</h5>
			<div class="row"><label>${__("Name")}</label><input class="p-name" value="${esc(o.name)}"></div>
			<div class="row"><label>${__("Width (m)")}</label><input type="number" step="0.25" min="0.2" class="p-w" value="${o.w}"></div>
			<div class="row"><label>${__("Depth (m)")}</label><input type="number" step="0.25" min="0.2" class="p-d" value="${o.d}"></div>
			${o.type === "rack" ? `<div class="row"><label>${__("Levels")}</label><input type="number" min="1" max="12" class="p-levels" value="${o.levels || 1}"></div>
				<div class="row"><label>${__("Bays")}</label><input type="number" min="1" max="20" class="p-bays" value="${o.bays || 1}"></div>` : ""}
			${rack ? `<div class="row"><label>${__("Color")}</label><div class="wl-sw">${RACK_COLORS.map((c) => `<span data-c="${c}" class="${(o.color || t.color) === c ? "on" : ""}" style="background:${c}"></span>`).join("")}</div></div>
				<div class="row"><label>${__("Warehouse")}</label><div style="font-size:12px">${o.warehouse ? `<a href="/app/warehouse/${encodeURIComponent(o.warehouse)}">${esc(o.warehouse)}</a>` : `<span class="text-muted">${__("Made when you click Make Rack Warehouses")}</span>`}</div></div>` : ""}
			<div class="btns">
				<button class="wl-btn a-rot">⟳ ${__("Turn")}</button>
				<button class="wl-btn a-dup">⧉ ${__("Copy")}</button>
				<button class="wl-btn a-del" style="color:#dc2626">✕ ${__("Delete")}</button>
			</div>
			${o.type === "rack" ? `<div class="wl-hint">${__("Front view: {0} levels × {1} bays", [o.levels || 1, o.bays || 1])}</div>${grid(o)}` : ""}`);
		const set = (k, v) => { remember(); o[k] = v; render(); };
		$side.find(".p-name").on("change", function () { set("name", $(this).val().trim()); });
		$side.find(".p-w").on("change", function () { set("w", Math.max(snap(flt($(this).val())), 0.25)); });
		$side.find(".p-d").on("change", function () { set("d", Math.max(snap(flt($(this).val())), 0.25)); });
		$side.find(".p-levels").on("change", function () { set("levels", clamp(cint($(this).val()), 1, 12)); });
		$side.find(".p-bays").on("change", function () { set("bays", clamp(cint($(this).val()), 1, 20)); });
		$side.find(".wl-sw span").on("click", function () { set("color", $(this).attr("data-c")); });
		$side.find(".a-rot").on("click", () => { remember(); [o.w, o.d] = [o.d, o.w]; o.x = clamp(o.x, 0, state.floor_width - o.w); o.y = clamp(o.y, 0, state.floor_depth - o.d); render(); });
		$side.find(".a-dup").on("click", () => duplicate());
		$side.find(".a-del").on("click", () => remove_selected());
	}
	function grid(o) {
		const L = o.levels || 1, B = o.bays || 1;
		let cells = "";
		for (let l = L; l >= 1; l--) for (let b = 1; b <= B; b++) cells += `<div>L${l}-B${b}</div>`;
		return `<div class="wl-grid" style="grid-template-columns:repeat(${B}, 1fr)">${cells}</div>`;
	}
	function duplicate() {
		const o = sel();
		if (!o) return;
		remember();
		const vertical = o.d > o.w;
		const c = make(o.type, vertical ? o.x + o.w + 0.5 : o.x, vertical ? o.y : o.y + o.d + 0.5,
			{ w: o.w, d: o.d, levels: o.levels, bays: o.bays, color: o.color, name: is_rack(o) ? next_name(o.type) : o.name, warehouse: null });
		state.objects.push(c);
		state.selected = c.id;
		render();
	}
	function remove_selected() {
		const o = sel();
		if (!o) return;
		const go = () => { remember(); state.objects = state.objects.filter((x) => x.id !== o.id); state.selected = null; render(); };
		const st = stock_of(o);
		if (st && st.items.length) frappe.confirm(__("{0} still has stock in its warehouse. Remove it from the layout? (The warehouse and its stock stay.)", [o.name]), go);
		else go();
	}

	// ---------- side panel: stock view
	function side_view() {
		const o = sel();
		if (state.search) {
			const hits = state.objects.filter(is_rack).filter(matches);
			const loose = (state.stock[state.store] || { items: [] }).items.filter((i) => i.item_code.toLowerCase().includes(state.search) || (i.item_name || "").toLowerCase().includes(state.search));
			$side.html(`<h5>${__("Found")}</h5>${hits.length || loose.length ? `<table class="wl-t"><tbody>
				${hits.map((h) => stock_of(h).items.filter((i) => i.item_code.toLowerCase().includes(state.search) || (i.item_name || "").toLowerCase().includes(state.search))
					.map((i) => `<tr class="go" data-id="${esc(h.id)}" style="cursor:pointer"><td class="l"><b>${esc(h.name)}</b></td><td class="l">${esc(i.item_code)}</td><td>${num(i.qty)} ${esc(i.uom)}</td></tr>`).join("")).join("")}
				${loose.map((i) => `<tr><td class="l text-muted">${__("Not on a rack")}</td><td class="l">${esc(i.item_code)}</td><td>${num(i.qty)} ${esc(i.uom)}</td></tr>`).join("")}
				</tbody></table>` : `<div class="wl-empty">${__("This item is not in this store.")}</div>`}`);
			$side.find("tr.go").on("click", function () { state.selected = $(this).attr("data-id"); state.search = ""; $root.find(".f-search").val(""); render(); });
			return;
		}
		if (!o || !is_rack(o)) {
			const racks = state.objects.filter(is_rack);
			const on_racks = racks.reduce((a, r) => a + ((stock_of(r) || {}).value || 0), 0);
			const loose = state.stock[state.store] || { items: [], value: 0 };
			const used = racks.filter((r) => (stock_of(r) || { items: [] }).items.length).length;
			$side.html(`<h5>${esc(state.store)}</h5>
				<div class="wl-stat"><div><b>${used}/${racks.length}</b><span>${__("racks in use")}</span></div><div><b>${money(on_racks)}</b><span>${__("on racks")}</span></div></div>
				<div class="wl-legend"><span>${__("less")}</span><i></i><span>${__("more stock value")}</span></div>
				<h5 style="margin-top:14px">${__("Not on a rack")} · ${money(loose.value)}</h5>
				${loose.items.length ? items_table(loose.items.slice(0, 12)) : `<div class="text-muted small">${__("Everything in this store is on a rack.")}</div>`}
				<div class="wl-hint">${__("Click a rack to see what is on it.")}</div>`);
			return;
		}
		const st = stock_of(o) || { items: [], qty: 0, value: 0 };
		$side.html(`<h5>${esc(o.name)}</h5>
			${o.warehouse ? `<div class="small"><a href="/app/warehouse/${encodeURIComponent(o.warehouse)}">${esc(o.warehouse)}</a></div>` : `<div class="small text-muted">${__("No warehouse yet. Use Make Rack Warehouses in Design.")}</div>`}
			<div class="wl-stat"><div><b>${st.items.length}</b><span>${__("items")}</span></div><div><b>${money(st.value)}</b><span>${__("value")}</span></div></div>
			${o.type === "rack" ? grid(o) : ""}
			${st.items.length ? items_table(st.items) : `<div class="wl-empty" style="padding:12px 0">${__("Empty rack")}</div>`}
			${o.warehouse ? `<div class="btns"><button class="wl-btn a-in">⇢ ${__("Put stock on this rack")}</button><button class="wl-btn a-out">⇠ ${__("Take stock off")}</button></div>` : ""}`);
		const transfer = (from, to) => frappe.new_doc("Stock Entry", { stock_entry_type: "Material Transfer", from_warehouse: from, to_warehouse: to });
		$side.find(".a-in").on("click", () => transfer(state.receiving, o.warehouse));
		$side.find(".a-out").on("click", () => transfer(o.warehouse, state.receiving));
	}
	function items_table(items) {
		return `<table class="wl-t"><thead><tr><th class="l">${__("Item")}</th><th>${__("Qty")}</th><th>${__("Value")}</th></tr></thead><tbody>
			${items.map((i) => `<tr><td class="l"><a href="/app/item/${encodeURIComponent(i.item_code)}"><b>${esc(i.item_code)}</b></a><div class="text-muted" style="font-size:10px">${esc(i.item_name)}</div></td>
				<td>${num(i.qty)} ${esc(i.uom)}</td><td>${money(i.value)}</td></tr>`).join("")}</tbody></table>`;
	}

	// ---------- mouse: palette drop, move, resize, select
	$root.find(".wl-pal").on("dragstart", function (e) { e.originalEvent.dataTransfer.setData("text/plain", $(this).attr("data-type")); });
	$root.find(".wl-pal").on("click", function () {
		if (!state.store) return frappe.show_alert(__("Pick a store first"));
		const t = TYPES[$(this).attr("data-type")];
		const [x, y] = free_spot(t.w, t.d);
		add($(this).attr("data-type"), x, y);
	});
	$floor.on("dragover", (e) => e.preventDefault());
	$floor.on("drop", function (e) {
		e.preventDefault();
		const type = e.originalEvent.dataTransfer.getData("text/plain");
		if (!TYPES[type] || !state.store) return;
		const r = this.getBoundingClientRect();
		const t = TYPES[type];
		add(type, (e.clientX - r.left) / state.scale - t.w / 2, (e.clientY - r.top) / state.scale - t.d / 2);
	});
	function add(type, x, y) {
		remember();
		const o = make(type, x, y);
		state.objects.push(o);
		state.selected = o.id;
		render();
	}
	let drag = null;
	$floor.on("pointerdown", ".wl-obj", function (e) {
		const o = state.objects.find((x) => x.id === $(this).attr("data-id"));
		if (!o) return;
		e.stopPropagation();
		if (state.selected !== o.id) { state.selected = o.id; render(); }
		if (state.mode !== "edit") return;
		drag = { o, resize: $(e.target).hasClass("h"), sx: e.clientX, sy: e.clientY, x: o.x, y: o.y, w: o.w, d: o.d, moved: false, before: JSON.stringify({ objects: state.objects, floor_width: state.floor_width, floor_depth: state.floor_depth }) };
	});
	$floor.on("pointerdown", function (e) { if (e.target === this && state.selected) { state.selected = null; render(); } });
	$(document).on("pointermove.wl", function (e) {
		if (!drag) return;
		const dx = (e.clientX - drag.sx) / state.scale, dy = (e.clientY - drag.sy) / state.scale;
		if (Math.abs(dx) + Math.abs(dy) > 0.05) drag.moved = true;
		const o = drag.o;
		if (drag.resize) {
			o.w = Math.max(snap(drag.w + dx), 0.25);
			o.d = Math.max(snap(drag.d + dy), 0.25);
			o.w = Math.min(o.w, state.floor_width - o.x);
			o.d = Math.min(o.d, state.floor_depth - o.y);
		} else {
			o.x = snap(clamp(drag.x + dx, 0, state.floor_width - o.w));
			o.y = snap(clamp(drag.y + dy, 0, state.floor_depth - o.d));
		}
		const s = state.scale;
		$floor.find(`.wl-obj[data-id="${o.id}"]`).css({ left: o.x * s, top: o.y * s, width: o.w * s, height: o.d * s });
	});
	$(document).on("pointerup.wl", function () {
		if (!drag) return;
		if (drag.moved) { state.undo.push(drag.before); state.dirty = true; }
		drag = null;
		render();
	});
	$(document).on("keydown.wl", function (e) {
		if (frappe.get_route()[0] !== "warehouse-floor-plan" || state.mode !== "edit") return;
		if ($(e.target).is("input, textarea, select")) return;
		const key = e.key.toLowerCase();
		if ((e.ctrlKey || e.metaKey) && key === "z") { e.preventDefault(); return undo(); }
		const o = sel();
		if (!o) return;
		if ((e.ctrlKey || e.metaKey) && key === "d") { e.preventDefault(); return duplicate(); }
		if (key === "delete" || key === "backspace") { e.preventDefault(); return remove_selected(); }
		const step = e.shiftKey ? 1 : SNAP;
		const moves = { arrowleft: [-step, 0], arrowright: [step, 0], arrowup: [0, -step], arrowdown: [0, step] };
		if (moves[key]) {
			e.preventDefault();
			remember();
			o.x = clamp(o.x + moves[key][0], 0, state.floor_width - o.w);
			o.y = clamp(o.y + moves[key][1], 0, state.floor_depth - o.d);
			render();
		}
	});

	// ---------- rack row
	function rack_row_dialog() {
		if (!state.store) return frappe.show_alert(__("Pick a store first"));
		const d = new frappe.ui.Dialog({
			title: __("Add a Row of Racks"),
			fields: [
				{ fieldname: "count", label: __("How many racks"), fieldtype: "Int", default: 6, reqd: 1 },
				{ fieldname: "direction", label: __("Direction"), fieldtype: "Select", options: [__("Left to right"), __("Top to bottom")].join("\n"), default: __("Left to right") },
				{ fieldname: "col1", fieldtype: "Column Break" },
				{ fieldname: "w", label: __("Rack length (m)"), fieldtype: "Float", default: 2.4 },
				{ fieldname: "d", label: __("Rack depth (m)"), fieldtype: "Float", default: 1 },
				{ fieldname: "sec", fieldtype: "Section Break" },
				{ fieldname: "gap", label: __("Gap between racks (m)"), fieldtype: "Float", default: 0 },
				{ fieldname: "levels", label: __("Levels"), fieldtype: "Int", default: 4 },
				{ fieldname: "col2", fieldtype: "Column Break" },
				{ fieldname: "x", label: __("Start from left (m)"), fieldtype: "Float", default: 1 },
				{ fieldname: "y", label: __("Start from top (m)"), fieldtype: "Float", default: 1 },
				{ fieldname: "bays", label: __("Bays"), fieldtype: "Int", default: 2 },
			],
			primary_action_label: __("Add"),
			primary_action(v) {
				remember();
				const across = v.direction === __("Left to right");
				const w = across ? v.w : v.d, dd = across ? v.d : v.w;
				let x = v.x, y = v.y, added = 0;
				for (let i = 0; i < cint(v.count); i++) {
					if (x + w > state.floor_width + 0.001 || y + dd > state.floor_depth + 0.001) break;
					state.objects.push(make("rack", x, y, { w, d: dd, levels: v.levels, bays: v.bays }));
					added++;
					if (across) x += w + flt(v.gap); else y += dd + flt(v.gap);
				}
				d.hide();
				if (added < cint(v.count)) frappe.show_alert({ message: __("Only {0} racks fit on the floor.", [added]), indicator: "orange" });
				render();
			},
		});
		d.show();
	}

	// ---------- save
	function payload() {
		return { warehouse: state.store, layout: JSON.stringify({ objects: state.objects }), floor_width: state.floor_width, floor_depth: state.floor_depth };
	}
	function save() {
		if (!state.store) return;
		frappe.call({ method: API + "save_layout", args: payload(), freeze: true }).then((r) => {
			const keep = state.selected;
			apply(r.message, true);
			state.selected = keep;
			render();
			frappe.show_alert({ message: __("Layout saved"), indicator: "green" });
		});
	}
	function make_warehouses() {
		if (!state.store) return;
		const missing = state.objects.filter((o) => is_rack(o) && !o.warehouse);
		if (!missing.length) return frappe.msgprint(__("Every rack already has its warehouse."));
		frappe.confirm(__("Make {0} warehouses, one per rack, inside {3} (like '{1} {2}')? The layout is saved too.", [missing.length, state.store.replace(/ - [^-]+$/, ""), missing[0].name, state.store]), () => {
			frappe.call({ method: API + "make_rack_warehouses", args: payload(), freeze: true, freeze_message: __("Making rack warehouses…") }).then((r) => {
				apply(r.message, true);
				frappe.show_alert({ message: __("{0} rack warehouses made", [r.message.made]), indicator: "green" });
			});
		});
	}
};
