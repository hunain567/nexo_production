app_name = "nexo_production"
app_title = "Nexo Production"
app_publisher = "Spry Sports"
app_description = "Sports garment production: Customer Order, PLM, markers and consumption"
app_email = "it@sprysports.net"
app_license = "MIT"
required_apps = ["erpnext"]

app_include_css = ["/assets/nexo_production/css/theme.css"]
app_include_js = ["/assets/nexo_production/js/paste_upload.js"]

after_migrate = ["nexo_production.install.after_migrate"]

jinja = {"methods": ["nexo_production.production.code128_svg", "nexo_production.print_utils.plm_order_sheet", "nexo_production.print_utils.customer_order_sheet"]}

doc_events = {
	"Style": {"validate": "nexo_production.production.set_style_markers"},
	"Stock Entry": {
		"validate": "nexo_production.production.allow_zero_rate_in_production",
		"on_submit": "nexo_production.production.queue_pending",
	},
	# stock coming in, or a Work Order made, may free production that is waiting for its Stock Entry
	"Purchase Receipt": {"on_submit": "nexo_production.production.queue_pending"},
	"Work Order": {"on_submit": "nexo_production.production.queue_pending"},
	"Sales Order": {
		"on_submit": "nexo_production.production.queue_production_setup",
		"on_cancel": "nexo_production.production.unlink_from_customer_order",
		"on_trash": "nexo_production.production.unlink_from_customer_order",
	},
	"Production Plan": {
		"on_cancel": "nexo_production.production.unlink_from_customer_order",
		"on_trash": "nexo_production.production.unlink_from_customer_order",
	},
}

scheduler_events = {"hourly": ["nexo_production.production.run_pending"]}

# Learning events are history: a draft import (or another record they name) can still be deleted, and its
# events are kept.
ignore_links_on_delete = ["Customer Order Import Learning Event"]

doctype_js = {
	'Production Plan': 'public/js/production_plan.js',
	'Sales Order': 'public/js/sales_order.js',
	'Customer Order': 'public/js/cutting_plan_dialog.js',
	'PLM': ['public/js/cutting_plan_dialog.js', 'public/js/style_tools.js', 'public/js/plm_purchase_dialog.js', 'public/js/parts_and_fabric.js', 'public/js/plm_parts_dialog.js'],
	'Style': 'public/js/parts_and_fabric.js',
	'Cutting Plan': 'public/js/cutting_plan_dialog.js',
	'Cutting Entry': 'public/js/production_submit.js',
	'Master Production Tool': 'public/js/production_submit.js',
}
