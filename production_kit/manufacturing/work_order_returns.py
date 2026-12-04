"""Return-to-store helpers for Work Orders.

ERPNext's "Return Components" button calls
``erpnext.manufacturing.doctype.work_order.work_order.make_stock_return_entry``,
which builds its rows from ``get_available_materials``. That helper buckets every
"Material Transfer for Manufacture" row by its *target* warehouse and always adds
the quantity - it never subtracts a row belonging to a return. So once a return
has been made:

* the already-returned qty is still sitting in the WIP bucket, and
* a mirror-image bucket appears at the store the material went back to.

Pressing the button a second time therefore proposes the same return again, plus
two reversed rows (store -> WIP, because ``update_item_in_stock_entry_detail``
sets ``to_warehouse = item.s_warehouse`` when ``is_return`` is set). As
``update_returned_qty`` sums every row of every return entry by item without
regard to direction, submitting that inflates ``returned_qty`` several times over.

This is not hypothetical: MFG-WO-2026-00783 carries two identical submitted
return entries (MAT-STE-2026-00829 and MAT-STE-2026-00830) and its ``returned_qty``
is exactly twice the real leftover on all three of its items.

A second core defect shows up when the consumption entry is *keyed in* before the
transfer entry that supplied it. ``get_stock_entry_data`` orders its rows by
``Stock Entry.creation`` and ``get_available_materials`` copies the warehouse
details from whichever row opens each bucket. A "Manufacture" row has no target
warehouse, so opening the bucket with one leaves the proposed return row with an
empty source and a target pointing back into WIP - the reverse of a return.
MFG-WO-2026-01100 is exactly that: MAT-STE-2026-02645 (Manufacture) was created
at 11:37 and MAT-STE-2026-02671 (the transfer feeding it) at 14:53 the same day.

So we do not trust the warehouses core puts on the row. We keep core's document
and its rows - they carry the rate, expense account, cost centre and any
serial/batch bundle - and re-derive qty and both warehouses from the submitted
transfer entries, which are the only authoritative record of where the material
came from and where it went.

``validate_transfer_before_consumption`` stops new Work Orders from landing in
the MFG-WO-2026-01100 state at all, and ``validate_return_qty`` remains the
backstop that no return, however built, can hand back more than is really there.

The ordering that check enforces is read per amendment *chain*, not per document.
A transfer entry that is cancelled and re-raised keeps the creation timestamp of
the first document in its chain, because correcting the paperwork does not move
the material later in time. MFG-WO-2026-02209 is the case that forced this:
MAT-STE-2026-03053 (transfer) was created at 10:41, MAT-STE-2026-03056
(Manufacture) at 10:48, and then the transfer was cancelled and amended to
MAT-STE-2026-03053-1 at 11:46. Judged document by document the transfer is both
cancelled and later, so the Manufacture entry could never be approved by any
route - though the material had genuinely moved first.
"""

import copy

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime

#: Purposes whose rows draw raw material out of WIP.
CONSUMPTION_PURPOSES = ("Manufacture", "Material Consumption for Manufacture")

TRANSFER_PURPOSE = "Material Transfer for Manufacture"


def _qty_precision():
	return frappe.get_precision("Work Order Item", "consumed_qty") or 7


def get_outstanding_qty(work_order):
	"""Return ``{item_code: qty}`` for material still sitting in WIP.

	Rounded to the qty precision so IEEE-754 residue (3.7383 - 1.3383 is
	2.4000000000000004) never registers as a real shortfall. Mirrors
	``production_kit.outstanding_qty`` in public/js/work_order_returns.js.
	"""
	precision = _qty_precision()
	outstanding = {}

	for row in frappe.get_all(
		"Work Order Item",
		filters={"parent": work_order, "parenttype": "Work Order"},
		fields=["item_code", "transferred_qty", "returned_qty", "consumed_qty"],
	):
		qty = flt(
			flt(row.transferred_qty) - flt(row.returned_qty) - flt(row.consumed_qty),
			precision,
		)
		if qty > 0:
			outstanding[row.item_code] = flt(outstanding.get(row.item_code, 0.0) + qty, precision)

	return outstanding


def get_transfer_routes(work_order):
	"""Return ``{item_code: [(wip_warehouse, store_warehouse, qty), ...]}``.

	One entry per distinct store -> WIP pair the submitted transfer entries used,
	in the order they were transferred, with the quantities summed. This is the
	ledger a return has to reverse: the material leaves ``wip_warehouse`` and goes
	back to ``store_warehouse``.

	Read from the transfer entries rather than ``Work Order.wip_warehouse``: with
	``transfer_material_against = "Job Card"`` (forced site-wide by a BOM Server
	Script) the material lands in the job card's warehouse, not the Work Order's.
	Keyed on ``original_item or item_code`` to match how core maps Stock Entry rows
	back onto Work Order Item rows, so a substituted alternate item still resolves
	to the Work Order Item row that carries its transferred qty.
	"""
	rows = frappe.db.sql(
		"""
		SELECT sed.item_code, sed.original_item, sed.s_warehouse, sed.t_warehouse, sed.qty
		FROM `tabStock Entry` se
		INNER JOIN `tabStock Entry Detail` sed ON sed.parent = se.name
		WHERE se.docstatus = 1
			AND se.work_order = %(work_order)s
			AND se.purpose = %(purpose)s
			AND se.is_return = 0
			AND sed.t_warehouse IS NOT NULL
			AND sed.s_warehouse IS NOT NULL
		ORDER BY se.creation, sed.idx
		""",
		{"work_order": work_order, "purpose": TRANSFER_PURPOSE},
		as_dict=True,
	)

	routes = {}
	for row in rows:
		key = row.original_item or row.item_code
		pairs = routes.setdefault(key, {})
		pair = (row.t_warehouse, row.s_warehouse)
		pairs[pair] = flt(pairs.get(pair, 0.0)) + flt(row.qty)

	return {
		key: [(wip, store, qty) for (wip, store), qty in pairs.items()]
		for key, pairs in routes.items()
	}


def get_wip_warehouses(work_order):
	"""Return ``{item_code: {warehouse, ...}}`` the material was actually transferred to.

	Kept as the narrow "where is this item's WIP" question, now answered from
	``get_transfer_routes`` so both have a single source of truth.
	"""
	return {
		key: {wip for wip, _store, _qty in routes}
		for key, routes in get_transfer_routes(work_order).items()
	}


def _apply_route(row, wip_warehouse, store_warehouse, qty, precision):
	"""Point a proposed return row at a real transfer route."""
	row.s_warehouse = wip_warehouse
	row.t_warehouse = store_warehouse
	row.qty = qty
	row.transfer_qty = flt(qty * flt(row.conversion_factor or 1), precision)
	return row


@frappe.whitelist()
def make_stock_return_entry(work_order):
	"""Draft a return Stock Entry holding only the qty genuinely still in WIP."""
	from erpnext.manufacturing.doctype.work_order.work_order import (
		make_stock_return_entry as core_make_stock_return_entry,
	)

	stock_entry = core_make_stock_return_entry(work_order)
	if not stock_entry:
		return

	precision = _qty_precision()
	outstanding = get_outstanding_qty(work_order)
	routes = get_transfer_routes(work_order)

	# Reuse core's row for each item - it carries the rate, expense account, cost
	# centre and serial/batch bundle - but keep only the first one per item. The
	# extras are the mirror-image buckets described above; where an item genuinely
	# needs several rows we clone this one per transfer route instead.
	templates = {}
	for row in stock_entry.get("items"):
		templates.setdefault(row.original_item or row.item_code, row)

	kept = []
	unroutable = []

	for key, qty_in_wip in outstanding.items():
		remaining = flt(qty_in_wip, precision)
		if remaining <= 0:
			continue

		template = templates.get(key)
		item_routes = routes.get(key)
		if not template or not item_routes:
			unroutable.append((key, remaining))
			continue

		template_used = False
		for wip_warehouse, store_warehouse, transferred in item_routes:
			if remaining <= 0:
				break

			qty = flt(min(remaining, flt(transferred)), precision)
			if qty <= 0:
				continue

			if template_used:
				# A second route for the same item needs its own row. Clone rather
				# than re-ask core, so the rate and accounts stay identical, and drop
				# the child name so the copy is inserted instead of overwriting.
				row = copy.deepcopy(template)
				row.name = None
			else:
				row = template
				template_used = True

			kept.append(_apply_route(row, wip_warehouse, store_warehouse, qty, precision))
			remaining = flt(remaining - qty, precision)

		if remaining > 0:
			unroutable.append((key, remaining))

	for idx, row in enumerate(kept, start=1):
		row.idx = idx

	stock_entry.set("items", kept)

	if not stock_entry.get("items"):
		if unroutable:
			frappe.throw(
				_(
					"Work Order {0} still holds {1} in WIP, but no submitted"
					" '{2}' entry records where that material was sent from, so the return"
					" cannot be routed. Check the transfer entries on this Work Order."
				).format(
					work_order,
					", ".join(f"{flt(qty, precision)} {item}" for item, qty in unroutable),
					_(TRANSFER_PURPOSE),
				),
				title=_("Cannot Route Return"),
			)

		frappe.throw(
			_("Work Order {0} has no material left to return.").format(work_order),
			title=_("Nothing to Return"),
		)

	if unroutable:
		# Some of the leftover was placed, some was not. Say so rather than let the
		# operator assume the proposed rows are the whole of what is owed.
		frappe.msgprint(
			_(
				"{0} could not be added: the transfer entries on this Work Order do not"
				" record where that material was sent from. The rest of the return is"
				" proposed below."
			).format(", ".join(f"{flt(qty, precision)} {item}" for item, qty in unroutable)),
			title=_("Partial Return"),
			indicator="orange",
		)

	return stock_entry


def validate_return_qty(doc, method=None):
	"""Refuse a return that hands back more than the Work Order still holds.

	Bound to Stock Entry ``validate`` so no route - the button, "Get Items From",
	or a hand-built entry - can repeat the MFG-WO-2026-00783 double return.
	"""
	if not doc.work_order or not doc.is_return:
		return

	if doc.purpose != TRANSFER_PURPOSE:
		return

	precision = _qty_precision()

	# No special case for an amended entry is needed: Stock Entry.on_cancel calls
	# update_work_order, so update_returned_qty has already recomputed returned_qty
	# from submitted entries only and the cancelled qty is back in the figure below.
	outstanding = get_outstanding_qty(doc.work_order)

	for row in doc.get("items"):
		key = row.original_item or row.item_code
		available = flt(outstanding.get(key, 0.0), precision)

		if flt(row.qty, precision) > available:
			frappe.throw(
				_(
					"Row #{0}: cannot return {1} of {2}. Work Order {3} only has {4} left in WIP"
					" (transferred less consumed less already returned)."
				).format(row.idx, flt(row.qty, precision), key, doc.work_order, available),
				title=_("Return Quantity Too High"),
			)

		outstanding[key] = flt(available - flt(row.qty), precision)


def _transfer_chains(work_order):
	"""Group a Work Order's transfer entries into amendment chains.

	Returns one dict per chain - ``{"creation": <root's creation>, "live": bool}``
	- where the creation is the *root* document's, i.e. when the transfer was first
	raised, and ``live`` says whether any member of the chain is still draft or
	submitted.

	Cancelling a transfer entry and amending it does not move the physical movement
	later in time, so the root's creation is what the ordering check has to compare
	against. Reading only the chain head hides the original behind a docstatus of 2;
	reading only the head's own creation dates the transfer after the consumption
	entry it actually fed. Both at once is how MAT-STE-2026-03056 became
	unapprovable: its transfer MAT-STE-2026-03053 was raised seven minutes ahead of
	it, then cancelled and amended to MAT-STE-2026-03053-1 an hour later.
	"""
	entries = {
		row.name: row
		for row in frappe.get_all(
			"Stock Entry",
			filters={
				"work_order": work_order,
				"purpose": TRANSFER_PURPOSE,
				"is_return": 0,
			},
			fields=["name", "creation", "amended_from", "docstatus"],
		)
	}

	chains = {}
	for name, row in entries.items():
		root = row
		seen = {name}

		# Walk back to the first document of the chain. A parent that is not itself
		# a transfer entry on this Work Order, or a cycle, stops the walk where it is.
		while root.amended_from in entries and root.amended_from not in seen:
			seen.add(root.amended_from)
			root = entries[root.amended_from]

		chain = chains.setdefault(root.name, {"creation": get_datetime(root.creation), "live": False})
		if cint(row.docstatus) < 2:
			chain["live"] = True

	return list(chains.values())


def validate_transfer_before_consumption(doc, method=None):
	"""Refuse a consumption entry raised before the transfer entry that feeds it.

	``get_available_materials`` orders by ``Stock Entry.creation``, so a Manufacture
	entry created ahead of its transfer entry opens the material's bucket with a row
	that has no target warehouse and leaves the "Return Components" proposal without
	a source warehouse - the MFG-WO-2026-01100 failure described at the top of this
	module. Requiring the transfer entry to exist first removes the cause.

	Deliberately loose: the transfer entry only has to *exist* and be older, draft or
	submitted. A transfer awaiting workflow approval is created before the operator
	reaches the Manufacture entry, so the ordering is already safe and the approval
	queue is not blocked. Bound to ``validate`` rather than ``on_submit`` because it
	is the creation timestamp, not the submission, that decides the ordering.

	"Older" is judged per amendment chain via ``_transfer_chains``, so a transfer
	that was cancelled and re-raised still counts from when it was first raised.
	``doc`` itself is judged on its own creation, not its chain's, which leaves
	amending the consumption entry as the operator's way out of a genuinely wrong
	ordering.
	"""
	if not doc.work_order or doc.is_return:
		return

	if doc.purpose not in CONSUMPTION_PURPOSES:
		return

	# A workflow action on an already-submitted entry re-runs validate. The ordering
	# it would judge is history by then, so re-checking it would only lock the
	# eleven entries that predate this rule out of their own approval flow.
	if getattr(doc, "_action", None) == "update_after_submit":
		return

	# Nothing is being drawn out of WIP - e.g. a scrap-only or finished-goods-only
	# entry - so no transfer needs to have happened yet.
	if not any(row.s_warehouse for row in doc.get("items")):
		return

	if cint(frappe.db.get_value("Work Order", doc.work_order, "skip_transfer")):
		return

	chains = _transfer_chains(doc.work_order)
	live = [chain for chain in chains if chain["live"]]

	if doc.creation:
		creation = get_datetime(doc.creation)
		if any(chain["creation"] < creation for chain in live):
			return
	elif live:
		return

	if not chains:
		frappe.throw(
			_(
				"Work Order {0} has no '{1}' entry on record, so there is nothing saying"
				" which store the material came from. Raise the transfer entry first, then"
				" this {2} entry. Entered the other way round, the Work Order cannot route"
				" its leftover components back to store."
			).format(doc.work_order, _(TRANSFER_PURPOSE), _(doc.purpose)),
			title=_("Transfer Entry Missing"),
		)

	if not live:
		frappe.throw(
			_(
				"Every '{1}' entry on Work Order {0} is cancelled, so there is nothing"
				" saying which store the material came from. Amend the cancelled transfer"
				" entry, or raise a new one, before this {2} entry."
			).format(doc.work_order, _(TRANSFER_PURPOSE), _(doc.purpose)),
			title=_("Transfer Entry Cancelled"),
		)

	frappe.throw(
		_(
			"Work Order {0} has no '{1}' entry on record ahead of this one, so there is"
			" nothing saying which store the material came from. Raise the transfer entry"
			" first, then this {2} entry. Entered the other way round, the Work Order"
			" cannot route its leftover components back to store."
		).format(doc.work_order, _(TRANSFER_PURPOSE), _(doc.purpose)),
		title=_("Transfer Entry Missing"),
	)
