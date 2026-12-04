"""Work Order overrides of ERPNext core (apps/erpnext/.../work_order.py). Kept here
rather than as core edits so a `bench update` cannot wipe them and any site that
installs this app gets them.

Two independent behaviours, each behind a Manufacturing Settings switch
(section "Production Kit", fields custom_pk_*):

1. custom_pk_split_operating_cost - Electricity / Wages split
   Each operation is costed from its Workstation's `hour_rate_electricity` and
   `hour_rate_labour` (standard Workstation fields). Totals land on the Work Order
   custom fields `custom_electricity_cost` / `custom_total_wages_cost`; the
   Manufacture Stock Entry then books them to the Company accounts
   `custom_default_electricity_cost_account` / `custom_default_wages_cost_account`
   (see overrides/stock_entry.py). Workstation rent / consumable rates are NOT
   costed.

2. custom_pk_no_process_loss_rule - "a short run completes the Work Order"
   Every operation with any completed qty counts as Completed, and a submitted
   Work Order whose operations are all Completed and that produced something is
   Completed even if produced_qty < qty. The shortfall is never booked as Process
   Loss (rejects are recorded as scrap instead). Pairs with the Client Script
   "Job Card - align for_quantity to completed".
   Requires the Work Order to HAVE operations: core's `all([])` is True, so a
   Work Order without operations would otherwise close after its first partial
   Manufacture entry; many plants manufacture one Work Order in several batches,
   so that case is left to standard ERPNext.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt

from erpnext.manufacturing.doctype.work_order.work_order import WorkOrder


def setting(fieldname, default=1):
	"""Read a Production Kit switch from Manufacturing Settings (default ON).

	Not frappe.db.get_single_value: that casts a never-saved Check to 0 (so a fresh
	site would start with the switches OFF) and throws if the field does not exist
	yet (e.g. mid-install, before fixtures are imported)."""
	row = frappe.db.sql(
		"SELECT value FROM `tabSingles` WHERE doctype = 'Manufacturing Settings' AND field = %s", fieldname
	)
	value = row[0][0] if row else None
	return default if value in (None, "") else cint(value)


class CustomWorkOrder(WorkOrder):
	def calculate_operating_cost(self):
		if not setting("custom_pk_split_operating_cost"):
			self.custom_electricity_cost, self.custom_total_wages_cost = 0.0, 0.0
			return super().calculate_operating_cost()

		self.set_actual_dates()
		self.planned_operating_cost, self.actual_operating_cost = 0.0, 0.0
		self.custom_electricity_cost, self.custom_total_wages_cost = 0.0, 0.0

		for d in self.get("operations"):
			rates = (
				frappe.get_cached_value(
					"Workstation", d.workstation, ["hour_rate_electricity", "hour_rate_labour"], as_dict=1
				)
				if d.workstation
				else None
			) or frappe._dict()
			precision = d.precision("actual_operating_cost")

			# Electricity runs for the whole Work Order lead time (actual start -> end,
			# minutes) when known, else the planned operation time.
			actual_electricity = flt(
				flt(rates.hour_rate_electricity) * (flt(self.lead_time or d.time_in_mins) / 60.0), precision
			)
			actual_wage = flt(
				flt(rates.hour_rate_labour) * (flt(d.actual_operation_time or d.time_in_mins) / 60.0), precision
			)

			d.planned_operating_cost = flt(
				flt(d.hour_rate) * (flt(d.time_in_mins) / 60.0), d.precision("planned_operating_cost")
			)
			d.actual_operating_cost = actual_electricity + actual_wage

			self.planned_operating_cost += flt(d.planned_operating_cost)
			self.actual_operating_cost += flt(d.actual_operating_cost)
			self.custom_electricity_cost += flt(actual_electricity)
			self.custom_total_wages_cost += flt(actual_wage)

		variable_cost = self.actual_operating_cost if self.actual_operating_cost else self.planned_operating_cost
		self.total_operating_cost = (
			flt(self.additional_operating_cost) + flt(variable_cost) + flt(self.corrective_operation_cost)
		)

	def get_status(self, status=None):
		requested = status or self.status
		status = super().get_status(status)

		if (
			setting("custom_pk_no_process_loss_rule")
			and self.docstatus == 1
			and requested != "Stopped"
			and status not in ("Completed", "Stopped", "Closed")
			and self.get("operations")
			and all(d.status == "Completed" for d in self.operations)
		):
			precision = frappe.get_precision("Work Order", "produced_qty")
			produced = flt(self.produced_qty, precision)
			# core's skip_transfer rule (still "In Process" while short) wins
			skip_transfer_short = (
				self.skip_transfer
				and produced
				and self.qty > (flt(self.produced_qty) + flt(self.process_loss_qty))
			)
			if produced > 0 and not skip_transfer_short:
				status = "Completed"

		return status

	def update_operation_status(self):
		if not setting("custom_pk_no_process_loss_rule"):
			return super().update_operation_status()

		# Any completed qty marks the operation Completed. This also skips core's
		# "Completed Qty cannot be greater than 'Qty to Manufacture'" check here; the
		# over-production allowance is still enforced on the Job Card / Stock Entry.
		for d in self.get("operations"):
			precision = d.precision("completed_qty")
			qty = flt(flt(d.completed_qty, precision) + flt(d.process_loss_qty, precision), precision)
			d.status = "Completed" if qty > 0 else "Pending"


def operating_cost_accounts(company):
	"""(electricity_account, wages_account) for the Manufacture entry; falls back to
	the Company's Default Operating Cost Account / Expenses Included In Valuation."""
	values = frappe.get_cached_value(
		"Company",
		company,
		[
			"custom_default_electricity_cost_account",
			"custom_default_wages_cost_account",
			"default_operating_cost_account",
			"expenses_included_in_valuation",
		],
		as_dict=1,
	)
	fallback = values.default_operating_cost_account or values.expenses_included_in_valuation
	electricity = values.custom_default_electricity_cost_account or fallback
	wages = values.custom_default_wages_cost_account or fallback
	if not (electricity and wages):
		frappe.throw(
			_(
				"Set Default Electricity Cost Account and Default Wages Cost Account on Company {0}"
			).format(company)
		)
	return electricity, wages
