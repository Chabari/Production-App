"""Document hooks (kept as app code rather than Server Scripts).

Server Scripts only run when the bench has `server_script_enabled`, which a fresh
bench does not, and they can be edited or disabled from the UI without anyone
noticing. As app hooks they always run and live under version control.

Hooks:
  BOM              before_save   -> bom_before_save
  Job Card         before_insert -> job_card_before_insert
  Material Request before_insert -> material_request_before_insert
"""

import frappe
from frappe.utils import flt


def bom_before_save(doc, method=None):
	"""A BOM with operations always transfers material against the Job Card.

	Load-bearing: CustomJobCard.validate_transfer_qty (yield gain) and the
	Job Card Steps ribbon assume Job Card-level transfers. With Work Order-level
	transfers, a yield gain would drive WIP negative.
	"""
	if doc.with_operations:
		doc.transfer_material_against = "Job Card"


def job_card_before_insert(doc, method=None):
	"""Work-in-progress warehouse = the Workstation's own warehouse, when it has one."""
	if doc.workstation:
		warehouse = frappe.get_cached_value("Workstation", doc.workstation, "warehouse")
		if warehouse:
			doc.wip_warehouse = warehouse


def material_request_before_insert(doc, method=None):
	"""Show total stock (all warehouses) per line and the deficit against it.

	actual_qty = sum of Bin.actual_qty over ALL warehouses,
	and custom_deficit_qty = qty - actual_qty, only when not already set.
	"""
	for item in doc.items:
		if not item.item_code:
			continue

		total_qty = frappe.db.sql(
			"SELECT COALESCE(SUM(actual_qty), 0) FROM `tabBin` WHERE item_code = %s",
			(item.item_code,),
		)[0][0]

		item.actual_qty = flt(total_qty)
		if not item.get("custom_deficit_qty") and item.actual_qty and item.qty:
			item.custom_deficit_qty = flt(item.qty) - flt(item.actual_qty)


def extend_bootinfo(bootinfo):
	"""Expose the Production Kit switches to Client Scripts as frappe.boot.production_kit."""
	from production_kit.overrides.work_order import setting

	bootinfo.production_kit = {
		"no_process_loss_rule": setting("custom_pk_no_process_loss_rule"),
		"split_operating_cost": setting("custom_pk_split_operating_cost"),
	}
