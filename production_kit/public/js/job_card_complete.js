// production_kit - "Complete Job" dialog with Qty to Manufacture / Completed / Process Loss.
//
// Overrides core job_card.js without editing it.
// Core asks only for "Completed Quantity"; when that is below the Job Card's
// for_quantity, core books the gap as Process Loss. This dialog also asks for the
// qty actually run ("Qty to Manufacture"), which the server writes to for_quantity
// (overrides/job_card.py::make_time_log, wired via override_whitelisted_methods).
//
// How the override works without touching core: core's handlers register first,
// ours after. frm.trigger runs every handler in order, so our prepare_timer_buttons
// runs after core's and swaps the "Complete Job" button. frm.events.<name> keeps only
// the LAST registered handler, so our complete_job replaces core's when core calls
// frm.events.complete_job(...) (e.g. from "Pause Job").

frappe.ui.form.on("Job Card", {
	prepare_timer_buttons(frm) {
		const label = __("Complete Job");
		if (!frm.custom_buttons || !frm.custom_buttons[label]) return;

		frm.remove_custom_button(label);
		frm.add_custom_button(label, () => {
			const sub_operations = frm.doc.sub_operations;
			let set_qty = true;
			if (sub_operations && sub_operations.length > 1) {
				set_qty = false;
				const last_op_row = sub_operations[sub_operations.length - 2];
				if (last_op_row.status == "Complete") set_qty = true;
			}

			if (!set_qty) {
				frm.events.complete_job(frm, "Complete", null);
				return;
			}

			const fields = [
				{
					fieldtype: "Float",
					label: __("Qty to Manufacture"),
					fieldname: "for_quantity",
					reqd: 1,
					default: frm.doc.for_quantity,
					change() {
						const d = frm.job_completion_dialog;
						d.set_value("completed_qty", d.get_value("for_quantity"));
						d.set_value("process_loss_qty", 0);
					},
				},
				{
					fieldtype: "Float",
					label: __("Completed Quantity"),
					fieldname: "completed_qty",
					reqd: 1,
					default: frm.doc.for_quantity - frm.doc.total_completed_qty,
					change() {
						const d = frm.job_completion_dialog;
						const loss = d.get_value("for_quantity") - d.get_value("completed_qty");
						if (loss > 0 && loss != d.get_value("process_loss_qty")) {
							d.set_value("process_loss_qty", loss);
						}
					},
				},
				{
					fieldtype: "Float",
					label: __("Process Loss Quantity"),
					fieldname: "process_loss_qty",
					onchange() {
						const d = frm.job_completion_dialog;
						d.set_value("completed_qty", d.get_value("for_quantity") - d.get_value("process_loss_qty"));
					},
				},
				{ fieldtype: "Section Break" },
			];

			frm.job_completion_dialog = frappe.prompt(
				fields,
				(data) => {
					if (data.completed_qty <= 0) {
						frappe.throw(__("Quantity should be greater than 0"));
					}
					frm.events.complete_job(frm, "Complete", data);
				},
				__("Enter Value")
			);
		}).addClass("btn-primary");
	},

	// data: the dialog values {for_quantity, completed_qty}, or null / undefined
	// (Pause Job, multi sub-operation cards).
	complete_job(frm, status, data) {
		const args = {
			job_card_id: frm.doc.name,
			complete_time: frappe.datetime.now_datetime(),
			status: status,
			completed_qty: data != null ? data.completed_qty : 0.0,
			for_quantity: data != null ? data.for_quantity : 0.0,
		};
		frm.events.make_time_log(frm, args);
	},
});
