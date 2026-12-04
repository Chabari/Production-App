"""Stock Entry overrides (production only)."""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import cint, flt

from erpnext.stock.doctype.stock_entry.stock_entry import StockEntry, get_available_materials

from production_kit.overrides.work_order import operating_cost_accounts, setting


class CustomStockEntry(StockEntry):
	# Must stay whitelisted: the form's "Get Items" button calls it via run_doc_method,
	# and an override that drops the decorator is refused as "not whitelisted".
	@frappe.whitelist()
	def get_items(self):
		super().get_items()
		if self.purpose == "Manufacture" and self.work_order and setting("custom_pk_split_operating_cost"):
			self.set_split_operating_costs()

	def set_split_operating_costs(self):
		"""Replace core's single "Operating Cost as per Work Order / BOM" line with an
		Electricity line and a Wages line taken from the Work Order (see
		overrides/work_order.py). Unlike core make_stock_entry(),
		the Work Order totals are used as they stand (not pro-rated by
		fg_completed_qty), and the replacement also drops core's "Non stock items"
		line. It applies to every way a Manufacture entry gets its items
		(Finish button, Get Items)."""
		wo = frappe.db.get_value(
			"Work Order",
			self.work_order,
			["company", "custom_electricity_cost", "custom_total_wages_cost"],
			as_dict=1,
		)
		if not wo or not (flt(wo.custom_electricity_cost) or flt(wo.custom_total_wages_cost)):
			return

		electricity_account, wages_account = operating_cost_accounts(wo.company)
		self.additional_costs = []
		for account, description, amount in (
			(electricity_account, _("Electricity Operating Cost"), flt(wo.custom_electricity_cost)),
			(wages_account, _("Labour wages Operating Cost"), flt(wo.custom_total_wages_cost)),
		):
			if amount:
				self.append(
					"additional_costs",
					{
						"expense_account": account,
						"description": description,
						"amount": amount,
						"base_amount": amount,
						"has_operating_cost": 1,
					},
				)

		self.total_additional_costs = sum(flt(t.base_amount) for t in self.get("additional_costs"))
		incoming_items_cost = sum(flt(d.basic_amount) for d in self.get("items") if d.is_finished_item)
		for d in self.get("items"):
			if not d.is_finished_item or not d.t_warehouse:
				d.additional_cost = 0
			elif incoming_items_cost:
				d.additional_cost = (flt(d.basic_amount) / incoming_items_cost) * self.total_additional_costs

	def add_transfered_raw_materials_in_items(self) -> None:
		# Copy of core's method (stock_entry.py) with one change: cap the
		# backflushed qty at what's actually available in WIP. Core scales
		# consumption strictly proportional to fg_completed_qty /
		# remaining_qty_to_produce, which assumes output can never exceed
		# what the material transfer was sized for. When a Job Card records
		# a genuine yield gain (more good output from the same transferred
		# material - see CustomJobCard.validate_transfer_qty), that ratio
		# exceeds 1 and core tries to consume more raw material than
		# physically exists in WIP, throwing NegativeStockError. The
		# correct economics for a yield gain is: consume everything that
		# was transferred (no more), so the same total RM cost is shared
		# across more good units and unit cost simply drops.
		available_materials = get_available_materials(self.work_order)

		wo_data = frappe.db.get_value(
			"Work Order",
			self.work_order,
			["qty", "produced_qty", "material_transferred_for_manufacturing as trans_qty"],
			as_dict=1,
		)

		precision = frappe.get_precision("Stock Entry Detail", "qty")
		for _key, row in available_materials.items():
			remaining_qty_to_produce = flt(wo_data.trans_qty) - flt(wo_data.produced_qty)
			if remaining_qty_to_produce <= 0 and not self.is_return:
				continue

			qty = flt(row.qty)
			if not self.is_return:
				qty = (flt(row.qty) * flt(self.fg_completed_qty)) / remaining_qty_to_produce
				qty = min(qty, flt(row.qty))

			item = row.item_details
			if cint(frappe.get_cached_value("UOM", item.stock_uom, "must_be_whole_number")):
				qty = frappe.utils.ceil(qty)

			if row.batch_details:
				row.batches_to_be_consume = defaultdict(float)
				batches = row.batch_details
				self.update_batches_to_be_consume(batches, row, qty)

			elif row.serial_nos:
				serial_nos = row.serial_nos[0 : cint(qty)]
				row.serial_nos = serial_nos

			if flt(qty, precision) != 0.0:
				self.update_item_in_stock_entry_detail(row, item, qty)
