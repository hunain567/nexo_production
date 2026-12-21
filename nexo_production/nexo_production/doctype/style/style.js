frappe.ui.form.on("Style", {
	image: (frm) => style_image_preview(frm),
	refresh(frm) {
		compact_style_header(frm);
		// the left sidebar starts closed so the style gets the full width; the toggle next to the title opens it
		if (!frm.sidebar_closed_once && !(frappe.utils.is_xs() || frappe.utils.is_sm())) {
			frm.sidebar_closed_once = true;
			frm.page.wrapper.find(".layout-side-section").hide();
			frm.page.update_sidebar_icon();
		}
		// Production Data as on the PLM: parts and markers in one table, entered in the Parts and Fabric window
		frm.set_df_property("markers", "cannot_add_rows", true);
		frm.set_df_property("marker_colors", "cannot_add_rows", true);
		nexo_production.show_parts_summary(frm);

		if (frm.is_new() || frm.doc.disabled || !frappe.model.can_create("Customer Order")) return;
		frm.add_custom_button(
			__("Customer Order"),
			() => {
				if (!frm.doc.customer) {
					frappe.msgprint(__("Enter the Customer of this style first."));
					return;
				}
				// the new order opens its Add Style window on this style
				frappe.nexo_order_style = frm.doc.name;
				frappe.new_doc("Customer Order", { customer: frm.doc.customer });
			},
			__("Create")
		);
	},
	after_save: (frm) => nexo_production.show_parts_summary(frm),
});

// a part or marker changed in the rows shows in the table above them at once
frappe.ui.form.on("PLM Part", {
	part_name: (frm) => frm.doctype === "Style" && nexo_production.show_parts_summary(frm),
	fabric: (frm) => frm.doctype === "Style" && nexo_production.show_parts_summary(frm),
	marker: (frm) => frm.doctype === "Style" && nexo_production.show_parts_summary(frm),
	parts_remove: (frm) => frm.doctype === "Style" && nexo_production.show_parts_summary(frm),
});

frappe.ui.form.on("PLM Marker", {
	consumption: (frm) => frm.doctype === "Style" && nexo_production.show_parts_summary(frm),
});

// Details on as few lines as the Customer Order and the PLM: the photo on the left, the fields beside it,
// the Description under them.
function compact_style_header(frm) {
	if (!document.getElementById("style-compact-header")) {
		$(`<style id="style-compact-header">
			.style-compact .section-body { display: grid; grid-template-columns: 220px repeat(3, minmax(0, 1fr)); column-gap: 24px;
				align-items: start; padding: 0 15px; }
			.style-compact .section-body > .form-column, .style-compact .section-body > .form-column > form { display: contents; }
			.style-compact .frappe-control { margin-bottom: 10px; }
			.style-compact .help-box { display: none; }
			.style-compact [data-fieldname="style_code"] { order: 1; } .style-compact [data-fieldname="style_name"] { order: 2; }
			.style-compact [data-fieldname="customer"] { order: 3; } .style-compact [data-fieldname="dress_category"] { order: 4; }
			.style-compact [data-fieldname="gender"] { order: 5; } .style-compact [data-fieldname="image"] { order: 6; }
			/* the checkbox level with the boxes beside it, below where their labels are */
			.style-compact .frappe-control[data-fieldname="disabled"] { order: 7; padding-top: 32px; }
			.style-compact [data-fieldname="description"] { order: 8; grid-column: 2 / -1; }
			.style-compact [data-fieldname="description"] .ql-container { height: auto !important; min-height: 0 !important; }
			.style-compact [data-fieldname="description"] .ql-editor { height: auto !important; min-height: 110px !important; max-height: 260px;
				overflow-y: auto; }
			.style-compact [data-fieldname="image_view"] { display: none !important; }
			.style-compact .style-preview { grid-column: 1; grid-row: 1 / span 3; order: 0; margin-bottom: 10px; }
			.style-compact .style-preview a, .style-compact .style-preview .style-noimg { display: flex; align-items: center;
				justify-content: center; height: 100%; min-height: 220px; border: 1px solid var(--border-color); border-radius: 8px;
				background: #fff; overflow: hidden; }
			.style-compact .style-preview img { max-width: 100%; max-height: 260px; object-fit: contain; }
			.style-compact .style-noimg { color: var(--text-muted); font-size: 12px; background: var(--subtle-fg) !important; }
			@media (max-width: 991px) {
				.style-compact .section-body { grid-template-columns: repeat(2, minmax(0, 1fr)); }
				.style-compact .style-preview { grid-column: 1 / -1; grid-row: auto; }
				.style-compact [data-fieldname="description"] { grid-column: 1 / -1; }
			}
		</style>`).appendTo("head");
	}
	const $section = frm.fields_dict.style_name.$wrapper.closest(".form-section").addClass("style-compact");
	const $body = $section.find(".section-body").first();
	if (!$body.children(".style-preview").length) $body.prepend(`<div class="style-preview"></div>`);
	style_image_preview(frm);
}

function style_image_preview(frm) {
	const $preview = frm.fields_dict.style_name.$wrapper.closest(".form-section").find(".style-preview");
	const src = frm.doc.image;
	$preview.html(
		src
			? `<a href="${encodeURI(src)}" target="_blank" title="${__("Open full size")}"><img src="${encodeURI(src)}" alt=""></a>`
			: `<div class="style-noimg">${__("No image")}</div>`
	);
}
