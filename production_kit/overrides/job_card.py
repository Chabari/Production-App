import frappe
from frappe import _
from frappe.utils import flt

from erpnext.manufacturing.doctype.job_card.job_card import JobCard


class CustomJobCard(JobCard):
	"""Job Card overrides for this site.

	Core `validate_transfer_qty()` unconditionally requires
	`transferred_qty >= for_quantity`, i.e. it assumes good output can never
	exceed what the material transfer was sized for. That breaks a real
	case here: a Job Card completed above the quantity the transfer was
	planned for because the run used the transferred material more
	efficiently than planned (machine efficiency yield gain) - the operator
	raises `for_quantity`/`total_completed_qty` to record the true output,
	but no extra material ever moved to WIP because none was needed.

	We only relax the check when every raw material row already shows the
	BOM-required quantity fully in WIP (`transferred_qty >= required_qty`
	per row) - i.e. the shortfall between the header `transferred_qty` and
	`for_quantity` is purely a yield gain. A genuine missing transfer still
	fails at the row level and is still blocked exactly as before.

	See also `CustomStockEntry.add_transfered_raw_materials_in_items` -
	letting the Job Card through here is only half the fix; the Manufacture
	entry's backflush must also be capped at what's actually in WIP or it
	will try to consume more than exists there.
	"""

	def validate_transfer_qty(self):
		if self.is_corrective_job_card or not self.items:
			return super().validate_transfer_qty()

		if self.transferred_qty >= self.for_quantity:
			return

		under_transferred = any(flt(d.transferred_qty) < flt(d.required_qty) for d in self.items)
		if under_transferred:
			frappe.throw(
				_(
					"Materials needs to be transferred to the work in progress warehouse for the job card {0}"
				).format(self.name)
			)


@frappe.whitelist()
def make_time_log(args):
	"""Replacement for erpnext...job_card.job_card.make_time_log (wired through
	override_whitelisted_methods in hooks.py).

	The "Complete Job" dialog
	(public/js/job_card_complete.js) also sends `for_quantity` - the qty actually
	run - and it is written to the Job Card before the time log is added. Without
	it, completing below the planned qty makes core book the gap as Process Loss.
	"""
	import json

	if isinstance(args, str):
		args = json.loads(args)

	args = frappe._dict(args)
	doc = frappe.get_doc("Job Card", args.job_card_id)
	if flt(args.for_quantity) > 0:
		doc.for_quantity = flt(args.for_quantity)
	doc.validate_sequence_id()
	doc.add_time_log(args)
