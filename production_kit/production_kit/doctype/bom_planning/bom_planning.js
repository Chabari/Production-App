// Copyright (c) 2026, Geetab Technologies Limited and contributors
// For license information, please see license.txt

frappe.ui.form.on("BOM Planning", {
	refresh(frm) {
        frm.set_intro(
            __("BOM Planning is a tool to help you create your production plan based on the Bill of Materials (BOM) for your items. You can select items with an active BOM to list all the operations required and their BOMS and quantities needed for production."),
            "blue"
        );
        if (!document.getElementById('bom-planning-custom-style')) {
            const style = document.createElement('style');
            style.id = 'bom-planning-custom-style';
            style.innerHTML = `
                .form-intro { margin-bottom: 18px !important; }
                button[data-fieldname="select_items_with_bom"] { margin-bottom: 15px !important; margin-top: 24px !important; }
                .frappe-control[data-fieldname="bom_items"] { margin-top: 18px !important; }
            `;
            document.head.appendChild(style);
        }
        if (!frm.is_new()) {
            frm.add_custom_button(__("Create Production Plan"), () => {

                frappe.call({
						"method": "production_kit.planning.make_production_plan",
						"args": {
							doc: frm.doc
						},
						"freeze": true,
						"freeze_message": "Generating Production Plan...",
						"callback": function (data) {
							if (data.message && data.message.doctype && data.message.name) {
								frappe.set_route('Form', data.message.doctype, data.message.name);
							}
						}
					});
            });
           
        }
	},
    select_items_with_bom: function(frm) {

        new frappe.ui.form.MultiSelectDialog({
            doctype: "Item",
            target: frm,
            setters: {
                item_name: null
            },
            add_filters_group: 1,
            title: __('Select Item with BOM'),
            columns: ["item_code", "item_name", "default_bom"],
            get_query() {
                return {
                    filters: { default_bom: ['!=', null] }
                }
            },
            action(selections) {
                let selected = selections
                
                if (selected !== undefined && selected.length != 0) {
                    frappe.call({
                        method: 'production_kit.planning.get_bom_details',
                        args: {
                            'selected': selected,
                            'doc': frm.doc
                        },
                        callback: function(r) {
                            if (r.message && Array.isArray(r.message)) {
                                frm.clear_table('bom_items');
                                r.message.forEach(bom => {
                                    let row = frm.add_child('bom_items');
                                    row.bom_no = bom.name || bom.bom_no || '';
                                    row.bom_title = bom.custom_bom_title || '';
                                });
                                frm.refresh_field('bom_items');
                            }
                        }
                    });
                    $(".modal").modal("hide"); 
                }else{
                    frappe.msgprint('Please select at least one item!');
                }
                

            }
        });

    }
});
