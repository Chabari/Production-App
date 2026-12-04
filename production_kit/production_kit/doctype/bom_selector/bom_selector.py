import frappe
from frappe.model.document import Document


class BOMSelector(Document):
    pass

@frappe.whitelist()
def get_items_with_bom():
    # Return items that have at least one BOM
    items = frappe.db.sql('''
        SELECT DISTINCT i.name as item_code, i.item_name
        FROM `tabItem` i
        INNER JOIN `tabBOM` b ON b.item = i.name
        WHERE b.docstatus = 1
    ''', as_dict=True)
    return items

@frappe.whitelist()
def get_active_boms(item_code):
    # Return all active BOMs for the selected item
    boms = frappe.db.get_all('BOM',
        filters={
            'item': item_code,
            'is_active': 1,
            'docstatus': 1
        },
        fields=['name', 'status', 'quantity']
    )
    return boms
