"""Install / migrate hooks and the one-off setup helper.

after_install / after_migrate: create the workflow templates (INACTIVE) and the
roles / workflow states / actions they need - only when missing. An existing
Workflow is never touched, so activating or editing one on a site sticks.

apply_recommended_settings: OPT-IN. Applies the recommended (production-tested)
Manufacturing Settings and, if given, the default warehouses. Run by hand:

    bench --site <site> execute production_kit.setup.install.apply_recommended_settings \
        --kwargs "{'wip_warehouse': 'Work In Progress - XX', 'fg_warehouse': 'Finished Goods - XX', 'scrap_warehouse': 'Rejects - XX'}"
"""

import json
import os

import frappe

WORKFLOW_DIR = os.path.join(os.path.dirname(__file__), "workflows")
EXTRA_ROLES = ["General Manager"]  # custom role used by "Raw Material Requisition"

# Recommended Manufacturing Settings. See PRODUCTION_SETUP.md for what each means.
RECOMMENDED_SETTINGS = {
	"backflush_raw_materials_based_on": "Material Transferred for Manufacture",
	"material_consumption": 1,
	"get_rm_cost_from_consumption_entry": 1,
	"job_card_excess_transfer": 1,  # yield-gain handling depends on it
	"enforce_time_logs": 1,
	"add_corrective_operation_cost_in_finished_good_valuation": 1,
	"update_bom_costs_automatically": 1,
	"disable_capacity_planning": 1,
	"allow_overtime": 1,
	"allow_production_on_holidays": 1,
	"overproduction_percentage_for_work_order": 20,
	"overproduction_percentage_for_sales_order": 10,
	"validate_components_quantities_per_bom": 0,
	"make_serial_no_batch_from_work_order": 0,
	"set_op_cost_and_scrap_from_sub_assemblies": 0,
}


# Feature switches (Manufacturing Settings > Production Kit) and their install-time value.
SWITCH_DEFAULTS = {"custom_pk_split_operating_cost": 1, "custom_pk_no_process_loss_rule": 1}


def after_install():
	set_switch_defaults()
	create_workflow_templates()


def after_migrate():
	set_switch_defaults()
	create_workflow_templates()


def set_switch_defaults():
	"""Store each switch once, so the form and the code agree from day one. A value
	already stored (including a deliberate 0) is never overwritten."""
	for field, value in SWITCH_DEFAULTS.items():
		stored = frappe.db.sql(
			"SELECT 1 FROM `tabSingles` WHERE doctype = 'Manufacturing Settings' AND field = %s", field
		)
		if not stored:
			frappe.db.sql(
				"INSERT INTO `tabSingles` (doctype, field, value) VALUES ('Manufacturing Settings', %s, %s)",
				(field, value),
			)
	frappe.clear_document_cache("Manufacturing Settings", "Manufacturing Settings")
	frappe.db.commit()


def create_workflow_templates():
	for role in EXTRA_ROLES:
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(ignore_permissions=True)

	with open(os.path.join(WORKFLOW_DIR, "_masters.json")) as f:
		masters = json.load(f)
	for doctype, records in masters.items():
		for rec in records:
			if not frappe.db.exists(doctype, rec["name"]):
				frappe.get_doc({"doctype": doctype, **rec}).insert(ignore_permissions=True)

	for filename in sorted(os.listdir(WORKFLOW_DIR)):
		if filename.startswith("_") or not filename.endswith(".json"):
			continue
		with open(os.path.join(WORKFLOW_DIR, filename)) as f:
			wf = json.load(f)
		if frappe.db.exists("Workflow", wf["name"]):
			continue
		wf.pop("modified", None)
		wf["is_active"] = 0
		doc = frappe.get_doc(wf)
		doc.insert(ignore_permissions=True)
		print(f"production_kit: created workflow template {doc.name!r} (inactive)")

	frappe.db.commit()


def apply_recommended_settings(wip_warehouse=None, fg_warehouse=None, scrap_warehouse=None):
	"""Apply the recommended Manufacturing Settings to this site. Prints every change."""
	ms = frappe.get_single("Manufacturing Settings")
	values = dict(RECOMMENDED_SETTINGS)
	for field, wh in (
		("default_wip_warehouse", wip_warehouse),
		("default_fg_warehouse", fg_warehouse),
		("default_scrap_warehouse", scrap_warehouse),
	):
		if wh:
			if not frappe.db.exists("Warehouse", wh):
				frappe.throw(f"Warehouse {wh!r} does not exist")
			values[field] = wh

	for field, value in values.items():
		if ms.get(field) != value:
			print(f"  {field}: {ms.get(field)!r} -> {value!r}")
			ms.set(field, value)
	ms.save()
	frappe.db.commit()
	print("Manufacturing Settings updated.")
