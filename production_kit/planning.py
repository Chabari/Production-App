"""Production planning helpers.

- skip_duplicate_draft_work_order: Work Order before_insert - a Production Plan item
  never gets a second draft Work Order.
- get_bom_details / make_production_plan: BOM Planning doctype.
- populate_production_plan_items: "Get Items With BOM" button on Production Plan
  (Client Script "Production Plan" + custom field custom_get_items_with_bom).
"""

import json

import frappe
from frappe.utils import flt, nowdate



def skip_duplicate_draft_work_order(doc, method=None):
    if not doc.production_plan or not doc.production_plan_item:
        return

    existing_work_order = frappe.db.exists(
        "Work Order",
        {
            "production_plan": doc.production_plan,
            "production_plan_item": doc.production_plan_item,
            "docstatus": 0,
        },
    )

    if not existing_work_order:
        return

    from erpnext.manufacturing.doctype.work_order.work_order import OverProductionError

    raise OverProductionError


@frappe.whitelist()
def get_bom_details(**args):
    selected = args.get('selected')
    # Ensure selected is a list
    if isinstance(selected, str):
        import json
        selected = json.loads(selected)
    if not isinstance(selected, list):
        selected = [selected]
    bom_details = frappe.db.get_all('BOM',
        filters={
            'item': ['in', selected]
        },
        fields=['item', 'quantity', 'is_active', 'custom_bom_title', 'name']
    )
    return bom_details


@frappe.whitelist()
def make_production_plan(**args):
    doc = json.loads(args.get('doc')) if isinstance(args.get('doc'), str) else args.get('doc')
    bom_items = doc.get('bom_items', [])
    company = doc.get('company')

    # Prepare po_items for Production Plan
    po_items = []
    for bom in bom_items:
        xbom = frappe.get_doc('BOM', bom.get('bom_no'))
        item_code = xbom.item
        po_items.append({
            'item_code': item_code,
            'bom_no': bom.get('bom_no'),
            'bom_title': bom.get('bom_title') or bom.get('custom_bom_title'),
            'planned_qty': bom.get('bom_qty')
        })

    # Create Production Plan doc
    pp = frappe.new_doc('Production Plan')
    pp.company = company
    pp.posting_date = nowdate()
    pp.include_safety_stock = 1
    for item in po_items:
        pp.append('po_items', item)
    pp.save(ignore_permissions=True)

    # Get mr_items using ERPNext logic
    from erpnext.manufacturing.doctype.production_plan.production_plan import get_items_for_material_requests
    mr_items = get_items_for_material_requests(pp.as_dict())
    # Add mr_items to doc
    for item in mr_items:
        xitm = frappe.get_doc('Item', item.get('item_code'))
        if not xitm.default_bom:
            pp.append('mr_items', item)
    pp.save(ignore_permissions=True)

    return {
        'doctype': 'Production Plan',
        'name': pp.name
    }


@frappe.whitelist()
def populate_production_plan_items(**args):
    """Populate po_items and mr_items on a Production Plan from selected BOMs.
    Creates the Production Plan on the fly if it doesn't exist yet."""
    doc_name = args.get('doc_name')
    items = args.get('items')
    company = args.get('company')
    if isinstance(items, str):
        items = json.loads(items)

    is_new = not doc_name or doc_name.startswith('new-')

    if is_new:
        pp = frappe.new_doc('Production Plan')
        pp.company = company
        pp.posting_date = nowdate()
        pp.include_safety_stock = 1
    else:
        pp = frappe.get_doc('Production Plan', doc_name)

    # Clear existing child tables
    pp.po_items = []
    pp.mr_items = []
    pp.sub_assembly_items = []
    pp.consider_minimum_order_qty = 1
    pp.ignore_existing_ordered_qty = 1

    for item in items:
        bom_details = frappe.db.get_all('BOM',
            filters={
                'item': item.get('item_code'),
                'is_active': 1
            },
            fields=['item', 'quantity', 'is_active', 'custom_bom_title', 'name']
        )
        for bom in bom_details:
            pp.append('po_items', {
                'item_code': item.get('item_code'),
                'bom_no': bom.get('name'),
                'planned_qty': flt(item.get('qty')),
                'bom_title': bom.get('bom_title') or bom.get('custom_bom_title'),
                'include_exploded_items': 0,
            })

    pp.save(ignore_permissions=True)

    # Step 1: Recursively walk the BOM tree of every po_item BOM. Any raw
    # material that itself has a default_bom is added to po_items (so ERPNext
    # will expand it into mr_items in Step 2). We iterate breadth-first until
    # no new sub-manufactured items are discovered. Quantities are aggregated
    # so that the same (item, bom) pair appearing in multiple parents is summed.
    existing_po_keys = {(row.item_code, row.bom_no) for row in pp.po_items}

    # Worklist: list of po rows still to expand. Start with everything currently
    # on the plan.
    worklist = [(row.item_code, row.bom_no, flt(row.planned_qty)) for row in pp.po_items if row.bom_no]
    aggregated_qty = {}  # (item_code, bom_no) -> total planned qty across all parents

    while worklist:
        next_worklist = []
        for parent_item, parent_bom, parent_qty in worklist:
            bom_qty = flt(frappe.db.get_value('BOM', parent_bom, 'quantity') or 1)
            bom_items = frappe.get_all(
                'BOM Item',
                filters={'parent': parent_bom},
                fields=['item_code', 'stock_qty']
            )
            for bi in bom_items:
                child_item = bi.get('item_code')
                child_default_bom = frappe.db.get_value('Item', child_item, 'default_bom')
                if not child_default_bom:
                    continue
                qty_per_bom = flt(bi.get('stock_qty', 0)) / bom_qty
                child_qty = qty_per_bom * parent_qty
                key = (child_item, child_default_bom)
                aggregated_qty[key] = aggregated_qty.get(key, 0.0) + child_qty
                # Only expand this child once (avoid infinite loops / duplicate work)
                if key not in existing_po_keys:
                    existing_po_keys.add(key)
                    next_worklist.append((child_item, child_default_bom, child_qty))
        worklist = next_worklist

    # Append all discovered sub-manufactured items to po_items with aggregated qty
    current_po_keys = {(row.item_code, row.bom_no) for row in pp.po_items}
    for (item_code, bom_no), planned_qty in aggregated_qty.items():
        if (item_code, bom_no) not in current_po_keys:
            pp.append('po_items', {
                'item_code': item_code,
                'bom_no': bom_no,
                'planned_qty': flt(planned_qty),
                'include_exploded_items': 0,
            })
            current_po_keys.add((item_code, bom_no))

    pp.save(ignore_permissions=True)

    # Step 2: Get ALL raw materials for the full po_items list (which now
    # includes sub-manufactured items). Terminal raw materials go to mr_items;
    # items that have their own default_bom are already in po_items, skip them.
    from erpnext.manufacturing.doctype.production_plan.production_plan import get_items_for_material_requests
    mr_items = get_items_for_material_requests(pp.as_dict())

    for mr_item in (mr_items or []):
        item_code = mr_item.get('item_code')
        default_bom = frappe.db.get_value('Item', item_code, 'default_bom')
        if not default_bom:
            # Terminal raw material - set warehouse from Item Defaults and add
            xitm = frappe.get_doc('Item', item_code)
            for d in xitm.item_defaults:
                if d.company == pp.company and d.default_warehouse:
                    mr_item['warehouse'] = d.default_warehouse
                    break
            pp.append('mr_items', mr_item)
        # Items with default_bom are already in po_items - skip

    pp.save(ignore_permissions=True)

    return {'name': pp.name, 'is_new': is_new}
