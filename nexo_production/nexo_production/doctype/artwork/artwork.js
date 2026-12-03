// Paste an image (screenshot, or a picture copied from Excel) with Ctrl + V: it goes into the Upload box
// for a preview, then the user clicks Upload.
frappe.ui.form.on("Artwork", {
	refresh(frm) {
		set_artwork_intro(frm);
		$(document)
			.off("paste.artwork")
			.on("paste.artwork", (e) => paste_artwork_image(e));
	},
	image(frm) {
		set_artwork_intro(frm);
	},
});

function set_artwork_intro(frm) {
	frm.set_intro(
		frm.doc.image
			? ""
			: __(
					"Copy a screenshot or a picture from Excel and press Ctrl + V. It opens in the Upload box to check, then click Upload."
			  ),
		"blue"
	);
}

function paste_artwork_image(e) {
	if (e.isDefaultPrevented && e.isDefaultPrevented()) return;
	const frm = window.cur_frm;
	if (!frm || frm.doctype !== "Artwork" || frm.doc.docstatus !== 0) return;
	const data = (e.originalEvent || e).clipboardData;
	if (!data) return;

	const image = clipboard_image(data);
	if (!image) {
		const html = data.getData("text/html") || "";
		if (/<img/i.test(html) || data.types.includes("Files")) {
			e.preventDefault();
			frappe.msgprint(
				__(
					"The picture could not be read from the clipboard. In Excel click on the picture itself (not the cell), press Ctrl + C, then Ctrl + V here."
				)
			);
		}
		return;
	}
	e.preventDefault();

	const ext = (image.type.split("/")[1] || "png").replace("jpeg", "jpg").replace("svg+xml", "svg");
	const name =
		[frm.doc.team || "All Teams", frm.doc.artwork_type || "Artwork", Date.now()].join("-").replace(/[^\w-]+/g, "_") +
		"." +
		ext;
	const file = new File([image], name, { type: image.type });

	if (!upload_area()) {
		frm.fields_dict.image.on_attach_click();
	}
	drop_into_upload_box(file, 0);
}

// The image on the clipboard: a copied file, an image item, or an image inside copied HTML (Excel, browsers).
function clipboard_image(data) {
	const file = [...(data.files || [])].find((f) => f.type && f.type.startsWith("image/"));
	if (file) return file;
	const item = [...(data.items || [])].find((i) => i.kind === "file" && i.type && i.type.startsWith("image/"));
	if (item) return item.getAsFile();
	const html = data.getData("text/html") || "";
	const match = html.match(/<img[^>]+src=["'](data:image\/[^"']+)["']/i);
	return match ? data_url_to_blob(match[1]) : null;
}

function data_url_to_blob(url) {
	const [head, body] = url.split(",");
	const type = (head.match(/data:([^;]+)/) || [])[1] || "image/png";
	const bytes = head.includes("base64") ? atob(body) : decodeURIComponent(body);
	const array = new Uint8Array(bytes.length);
	for (let i = 0; i < bytes.length; i++) array[i] = bytes.charCodeAt(i);
	return new Blob([array], { type });
}

function upload_area() {
	return $(".modal.show .file-upload-area:visible").get(0);
}

function drop_into_upload_box(file, tries) {
	const area = upload_area();
	if (!area) {
		if (tries < 20) {
			setTimeout(() => drop_into_upload_box(file, tries + 1), 100);
		} else {
			frappe.msgprint(__("Open the Upload box and press Ctrl + V again."));
		}
		return;
	}
	const transfer = new DataTransfer();
	transfer.items.add(file);
	area.dispatchEvent(new DragEvent("drop", { dataTransfer: transfer, bubbles: true, cancelable: true }));
}
