frappe.ui.form.on('BOM Selector', {
    refresh: function(frm) {
        frm.add_custom_button(__('Select Item with BOM'), function() {
                frm.trigger('open_item_dialog');
            });
        if (!frm.custom_btn_added) {
            frm.add_custom_button(__('Select Item with BOM'), function() {
                frm.trigger('open_item_dialog');
            });
            frm.custom_btn_added = true;
        }
    },
    open_item_dialog: function(frm) {
        frappe.call({
            method: 'production_kit.production_kit.doctype.bom_selector.bom_selector.get_items_with_bom',
            callback: function(r) {
                let items = r.message || [];
                let d = new frappe.ui.Dialog({
                    title: __('Select Item'),
                    fields: [
                        {
                            fieldtype: 'Select',
                            label: 'Item',
                            fieldname: 'item_code',
                            options: items.map(i => ({ label: i.item_name + ' (' + i.item_code + ')', value: i.item_code }))
                        }
                    ],
                    primary_action_label: __('Load BOMs'),
                    primary_action(values) {
                        frm.trigger('load_boms', values.item_code);
                        d.hide();
                    }
                });
                d.show();
            }
        });
    },
    load_boms: function(frm, item_code) {
        frappe.call({
            method: 'production_kit.production_kit.doctype.bom_selector.bom_selector.get_active_boms',
            args: { item_code: item_code },
            callback: function(r) {
                let boms = r.message || [];
                frm.clear_table('bom_table');
                boms.forEach(bom => {
                    let row = frm.add_child('bom_table');
                    row.bom_no = bom.name;
                    row.bom_status = bom.status;
                    row.bom_qty = bom.quantity;
                });
                frm.refresh_field('bom_table');
            }
        });
    }
});
