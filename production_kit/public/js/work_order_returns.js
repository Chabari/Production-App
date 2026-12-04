// production_kit – shared "material still to return" test for Work Orders.
//
// Loaded ahead of both work_order.js (form) and work_order_list.js (list) via
// hooks.py, so the form indicator, the list indicator and the "Return Components"
// button all answer the question the same way.
//
// The test itself mirrors ERPNext's add_custom_button_to_return_components
// (erpnext/manufacturing/doctype/work_order/work_order.js), with one correction:
// core compares the raw subtraction, which lets IEEE-754 residue through.

window.production_kit = window.production_kit || {};

// Statuses at which ERPNext considers a return possible.
production_kit.RETURNABLE_STATUSES = ["Closed", "Completed"];

/**
 * outstanding_qty
 * How much of a Work Order Item row is still sitting in WIP:
 * transferred - returned - consumed, rounded to the qty float precision.
 *
 * The rounding is the whole point. Core compares
 *     flt(d.consumed_qty) < flt(d.transferred_qty - d.returned_qty)
 * with no precision argument, so flt() is a no-op and the raw double subtraction
 * reaches the comparison: 3.7383 - 1.3383 is 2.4000000000000004, not 2.4. A row
 * that was returned to the last decimal then looks like it still owes ~4e-16 of
 * material and the whole Work Order is reported as "To Return".
 * MFG-WO-2026-00978 and MFG-WO-2026-00979 were both flagged this way.
 *
 * @param {object} row - a Work Order Item row (form child doc or plain dict)
 * @returns {number} qty still in WIP; <= 0 means nothing to return
 */
production_kit.outstanding_qty = function (row) {
	const float_precision = cint(frappe.boot.sysdefaults.float_precision) || 3;
	return flt(
		flt(row.transferred_qty) - flt(row.returned_qty) - flt(row.consumed_qty),
		float_precision
	);
};

production_kit.row_has_qty_to_return = function (row) {
	return production_kit.outstanding_qty(row) > 0;
};

/**
 * has_components_to_return
 * @param {object} doc - a Work Order doc carrying required_items
 */
production_kit.has_components_to_return = function (doc) {
	if (!doc || !production_kit.RETURNABLE_STATUSES.includes(doc.status)) {
		return false;
	}
	return (doc.required_items || []).some(production_kit.row_has_qty_to_return);
};
