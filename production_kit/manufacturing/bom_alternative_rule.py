import frappe
from frappe.utils import cint


def apply_bom_alternative_item_overrides(doc, method=None):
    """Apply per-BOM and Item-level alternative-item rules onto Work Order items."""
    if not doc.get("bom_no") or not doc.get("required_items"):
        return

    item_codes = [row.item_code for row in doc.required_items if row.item_code]
    item_allow_map = {}
    if item_codes:
        item_rows = frappe.get_all(
            "Item",
            filters={"name": ("in", item_codes)},
            fields=["name", "allow_alternative_item"],
        )
        item_allow_map = {d.name: cint(d.allow_alternative_item) for d in item_rows}

    for row in doc.required_items:
        # Item master setting should always auto-enable this on the WO row.
        if item_allow_map.get(row.item_code):
            row.allow_alternative_item = 1

    # Stock Entry enforces a Work Order-level gate before row-level substitutions.
    if any(cint(row.allow_alternative_item) for row in doc.required_items):
        doc.allow_alternative_item = 1
