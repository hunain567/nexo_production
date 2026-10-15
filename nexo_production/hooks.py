app_name = "nexo_production"
app_title = "Nexo Production"
app_publisher = "Spry Sports"
app_description = "Sports garment production: Customer Order, PLM, markers and consumption"
app_email = "it@sprysports.net"
app_license = "MIT"
required_apps = ["erpnext"]

after_migrate = ["nexo_production.install.after_migrate"]

jinja = {"methods": ["nexo_production.production.code128_svg"]}

doc_events = {
	"Sales Order": {
		"on_cancel": "nexo_production.production.unlink_from_customer_order",
		"on_trash": "nexo_production.production.unlink_from_customer_order",
	},
	"Production Plan": {
		"on_cancel": "nexo_production.production.unlink_from_customer_order",
		"on_trash": "nexo_production.production.unlink_from_customer_order",
	},
}
