// Ctrl + V an image (screenshot or a picture copied from Excel) into any Upload box for a preview.
// With no box open, a form with an image field opens its Upload box first.
(function () {
	function clipboard_image(data) {
		const file = [...(data.files || [])].find((f) => f.type && f.type.startsWith("image/"));
		if (file) return file;
		const item = [...(data.items || [])].find((i) => i.kind === "file" && i.type && i.type.startsWith("image/"));
		if (item) return item.getAsFile();
		const html = data.getData("text/html") || "";
		const match = html.match(/<img[^>]+src=["'](data:image\/[^"']+)["']/i);
		if (!match) return null;
		const [head, body] = match[1].split(",");
		const type = (head.match(/data:([^;]+)/) || [])[1] || "image/png";
		const bytes = head.includes("base64") ? atob(body) : decodeURIComponent(body);
		const array = new Uint8Array(bytes.length);
		for (let i = 0; i < bytes.length; i++) array[i] = bytes.charCodeAt(i);
		return new Blob([array], { type });
	}

	function upload_area() {
		return $(".modal.show .file-upload-area:visible").get(0);
	}

	function drop(file, tries) {
		const area = upload_area();
		if (!area) {
			if (tries < 20) setTimeout(() => drop(file, tries + 1), 100);
			return;
		}
		const transfer = new DataTransfer();
		transfer.items.add(file);
		area.dispatchEvent(new DragEvent("drop", { dataTransfer: transfer, bubbles: true, cancelable: true }));
	}

	function typing_in_field() {
		const el = document.activeElement;
		return el && (el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName));
	}

	function form_image_field() {
		const frm = window.cur_frm;
		if (!frm || !frm.fields_dict || frm.doc.docstatus !== 0 || frappe.get_route()[0] !== "Form") return null;
		return frm.fields.find(
			(f) => f.df && f.df.fieldtype === "Attach Image" && !f.df.read_only && f.$wrapper && f.$wrapper.is(":visible")
		);
	}

	$(document).on("paste.nexo_upload", (e) => {
		const data = (e.originalEvent || e).clipboardData;
		if (!data) return;
		const open_box = upload_area();
		let field = null;
		if (!open_box) {
			if (typing_in_field() || $(".modal.show").length) return;
			field = form_image_field();
			if (!field) return;
		}
		const image = clipboard_image(data);
		if (!image) return;
		e.preventDefault();

		const ext = (image.type.split("/")[1] || "png").replace("jpeg", "jpg").replace("svg+xml", "svg");
		const file = new File([image], "pasted-" + Date.now() + "." + ext, { type: image.type });
		if (field) field.on_attach_click();
		drop(file, 0);
	});
})();
