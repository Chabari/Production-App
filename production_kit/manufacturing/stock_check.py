import frappe
from frappe import _
from frappe.utils import cint, flt


@frappe.whitelist()
def check_material_availability(work_order, items):
    """
    Called from the client-side before_submit hook.

    Checks each required item that has allow_alternative_item = 1.
    For each such item:
      1. Look at the item's company-specific default warehouse first.
      2. If stock there is insufficient, sum actual_qty across ALL warehouses.
    Returns a list of items whose best available qty is still less than required.
    """
    import json

    if isinstance(items, str):
        items = json.loads(items)

    company = frappe.db.get_value("Work Order", work_order, "company") or ""
    shortages = []

    for row in items:
        if not cint(row.get("allow_alternative_item")):
            continue

        item_code = row.get("item_code")
        required_qty = flt(row.get("required_qty"))
        row_name = row.get("name")

        if not item_code or not required_qty:
            continue

        # --- Step 1: default warehouse for this item & company ---
        default_wh = _get_default_warehouse(item_code, company)
        avail_default = flt(_get_qty_in_warehouse(item_code, default_wh)) if default_wh else 0.0

        # --- Step 2: total across all warehouses (if default is not enough) ---
        avail_total = flt(_get_total_qty(item_code)) if avail_default < required_qty else avail_default
        best = max(avail_default, avail_total)

        if best < required_qty:
            shortages.append(
                {
                    "row_name": row_name,
                    "item_code": item_code,
                    "item_name": frappe.db.get_value("Item", item_code, "item_name") or item_code,
                    "required_qty": required_qty,
                    "available_qty": best,
                    "default_warehouse": default_wh or "",
                }
            )

    return shortages


def validate_material_availability_on_submit(doc, method=None):
    """
    Server-side before_submit backstop.

    Blocks API-level submissions where the client dialog was bypassed.
    Only checks items with allow_alternative_item = 1.
    """
    lines = []

    for row in doc.required_items or []:
        if not cint(row.allow_alternative_item):
            continue
        if not row.item_code or not flt(row.required_qty):
            continue

        available = _get_total_qty(row.item_code)
        if available < flt(row.required_qty):
            lines.append(
                "&bull; <b>{item}</b> &mdash; required: {req}, available: {avail}".format(
                    item=frappe.utils.escape_html(row.item_code),
                    req=flt(row.required_qty, 3),
                    avail=flt(available, 3),
                )
            )

    if lines:
        frappe.throw(
            _(
                "Cannot submit: the following raw materials are insufficient across all "
                "warehouses. Please alternate them before submitting.<br><br>{0}"
            ).format("<br>".join(lines)),
            title=_("Material Shortage"),
        )


# ── Private helpers ────────────────────────────────────────────────────────────

def _get_default_warehouse(item_code, company):
    """Company-specific default warehouse, falling back to item-level default."""
    wh = None
    if company:
        wh = frappe.db.get_value(
            "Item Default",
            {"parent": item_code, "company": company},
            "default_warehouse",
        )
    if not wh:
        wh = frappe.db.get_value("Item", item_code, "default_warehouse")
    return wh


def _get_qty_in_warehouse(item_code, warehouse):
    """Actual qty for item in a single warehouse (0 if no Bin exists)."""
    val = frappe.db.get_value(
        "Bin", {"item_code": item_code, "warehouse": warehouse}, "actual_qty"
    )
    return flt(val)


def _get_total_qty(item_code):
    """Sum of positive actual_qty across all warehouses for the item."""
    result = frappe.db.sql(
        "SELECT SUM(actual_qty) FROM `tabBin` WHERE item_code = %s AND actual_qty > 0",
        item_code,
    )
    return flt(result[0][0]) if result and result[0][0] else 0.0
