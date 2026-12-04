app_name = "production_kit"
app_title = "Production Kit"
app_publisher = "Geetab Technologies Limited"
app_description = "Reusable manufacturing / production customizations for ERPNext v15"
app_email = "geetabtechnologiesltd@gmail.com"
app_license = "mit"
required_apps = ["erpnext"]

# Everything this app does is listed in PRODUCTION_SETUP.md (app root). Keep it in step.

# NEVER install this app on a site with another app that defines the same DocTypes
# (BOM Analysis, BOM Planning, ...) or the same Client Script names.

after_install = "production_kit.setup.install.after_install"
after_migrate = "production_kit.setup.install.after_migrate"

extend_bootinfo = "production_kit.manufacturing.doc_hooks.extend_bootinfo"

jinja = {
	"methods": [
		# Work Order Creator A4 print format (BOM Analysis)
		"production_kit.production_kit.doctype.bom_analysis.bom_analysis.work_order_body",
		# QR code on the "Production Work Order" print format
		"production_kit.print_utils.production_qr",
	],
}

doctype_js = {
	# work_order_returns.js first: it defines the shared "still to return" test
	# that work_order.js and work_order_list.js both rely on.
	"Work Order": ["public/js/work_order_returns.js", "public/js/work_order.js"],
	# Complete Job dialog with Qty to Manufacture / Completed / Process Loss (core-edit port).
	"Job Card": "public/js/job_card_complete.js",
}

doctype_list_js = {
	"Work Order": ["public/js/work_order_returns.js", "public/js/work_order_list.js"],
}

override_doctype_class = {
	"Work Order": "production_kit.overrides.work_order.CustomWorkOrder",
	"Job Card": "production_kit.overrides.job_card.CustomJobCard",
	"Stock Entry": "production_kit.overrides.stock_entry.CustomStockEntry",
}

override_whitelisted_methods = {
	# for_quantity from the Complete Job dialog (core-edit port) - overrides/job_card.py
	"erpnext.manufacturing.doctype.job_card.job_card.make_time_log": "production_kit.overrides.job_card.make_time_log",
}

doc_events = {
	"BOM": {
		"before_save": "production_kit.manufacturing.doc_hooks.bom_before_save",
	},
	"Job Card": {
		"before_insert": "production_kit.manufacturing.doc_hooks.job_card_before_insert",
	},
	"Material Request": {
		"before_insert": "production_kit.manufacturing.doc_hooks.material_request_before_insert",
		"after_workflow_action": "production_kit.workflow_notifications.send_workflow_notification",
	},
	"Work Order": {
		"before_insert": "production_kit.planning.skip_duplicate_draft_work_order",
		"before_save": "production_kit.manufacturing.bom_alternative_rule.apply_bom_alternative_item_overrides",
		"before_submit": "production_kit.manufacturing.stock_check.validate_material_availability_on_submit",
		"after_workflow_action": "production_kit.workflow_notifications.send_workflow_notification",
	},
	"Stock Entry": {
		# Returns can't exceed what the Work Order still holds in WIP; a consumption
		# entry can't precede the transfer feeding it - see manufacturing/work_order_returns.py.
		"validate": [
			"production_kit.manufacturing.work_order_returns.validate_return_qty",
			"production_kit.manufacturing.work_order_returns.validate_transfer_before_consumption",
		],
		"after_workflow_action": "production_kit.workflow_notifications.send_workflow_notification",
	},
}

# Fixtures are re-imported (overwritten) on EVERY `bench migrate`. The app is the
# source of truth for these records: change them here, not in the UI.
# Workflows are NOT fixtures (they would switch themselves off again on every
# migrate) - see setup/workflows/ and setup/install.py.
fixtures = [
	{"doctype": "Custom Field", "filters": [["module", "=", "Production Kit"]]},
	{"doctype": "Property Setter", "filters": [["module", "=", "Production Kit"]]},
	{"doctype": "Client Script", "filters": [["module", "=", "Production Kit"]]},
	{"doctype": "Print Format", "filters": [["module", "=", "Production Kit"], ["standard", "=", "No"]]},
]
