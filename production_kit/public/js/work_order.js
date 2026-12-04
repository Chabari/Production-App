// production_kit – Work Order custom JS
// Features added:
//   1. Workflow state indicator (existing).
//   2. Before-submit stock availability check with custom alternate-item dialog.
//      Items with allow_alternative_item = 1 are checked; if any are short the
//      user is asked to choose a replacement from the full Item catalogue
//      (filtered to items that carry allow_alternative_item = 1 in Item master).
//   3. "Alternate Item" button is re-wired to open open_alternate_picker
//      directly (any time, not only on shortage), replacing ERPNext's built-in dialog.
//   4. "To Return" indicator and the "Return Components" button both use the
//      shared, precision-aware test in work_order_returns.js.

// Guard flag: set to true after the dialog resolves so the re-triggered
// before_submit skips the stock check and lets the submit proceed.
let _pk_skip_stock_check = false;

/**
 * _add_alternate_button
 * Replaces ERPNext's native "Alternate Item" button with one that opens
 * production_kit.show_alternate_dialog (bulk table picker).
 * Safe to call on every refresh.
 */
function _add_alternate_button(frm) {
	frm.remove_custom_button(__("Alternate Item"));
	frm.add_custom_button(__("Alternate Item"), function () {
		production_kit.show_alternate_dialog(frm);
	});
}

// ─── Form events ──────────────────────────────────────────────────────────────
frappe.ui.form.on("Work Order", {

	// ── 1. Status indicator ──────────────────────────────────────────────────
	refresh(frm) {
		// Re-wire "Alternate Item" button whenever the form refreshes.
		if (frm.doc.docstatus === 0 && cint(frm.doc.allow_alternative_item)) {
			_add_alternate_button(frm);
		}

		const wf = frm.doc.workflow_state;
		const approved = wf === "Approved";

		if (wf && !approved) {
			const wf_colors = {
				"Production Manager Approvals": "orange",
				"Draft": "blue",
				"Rejected": "red",
				"Cancelled": "red",
			};
			frm.page.set_indicator(__(wf), wf_colors[wf] || "blue");
			return;
		}

		// Approved (or no workflow set) -> use ERPNext's native status
		const status_colors = {
			"To Return": "purple",
			"Draft": "red",
			"Not Started": "red",
			"In Process": "orange",
			"Completed": "green",
			"Stopped": "red",
			"Closed": "gray",
			"Cancelled": "gray",
		};

		// Shared, precision-aware test - see public/js/work_order_returns.js.
		const has_components_to_return =
			frm.doc.docstatus === 1 && production_kit.has_components_to_return(frm.doc);

		if (has_components_to_return) {
			frm.page.set_indicator(__("To Return"), status_colors["To Return"]);
			return;
		}

		if (frm.doc.status) {
			frm.page.set_indicator(__(frm.doc.status), status_colors[frm.doc.status] || "blue");
		}
	},

	// ── 1b. "Return Components" button ───────────────────────────────────────
	// ERPNext registers a handler of this name too, and script_manager.trigger()
	// runs every handler in registration order. production_kit is last in
	// sites/apps.txt, so core has already added its button by the time we run and
	// we can swap it for one that uses the precision-aware test above and a
	// builder that nets out returns that were already made.
	add_custom_button_to_return_components(frm) {
		frm.remove_custom_button(__("Return Components"));

		if (frm.doc.docstatus !== 1 || !production_kit.has_components_to_return(frm.doc)) {
			return;
		}

		frm.add_custom_button(__("Return Components"), function () {
			frappe.call({
				method: "production_kit.manufacturing.work_order_returns.make_stock_return_entry",
				args: { work_order: frm.doc.name },
				freeze: true,
				freeze_message: __("Building return entry…"),
				callback(r) {
					if (r.exc || !r.message) return;
					const doc = frappe.model.sync(r.message);
					frappe.set_route("Form", doc[0].doctype, doc[0].name);
				},
			});
		});
	},

	// ── 2. Replace ERPNext's "Alternate Item" button with our custom picker ───
	allow_alternative_item(frm) {
		if (cint(frm.doc.allow_alternative_item)) {
			_add_alternate_button(frm);
		} else {
			frm.remove_custom_button(__("Alternate Item"));
		}
	},

	// ── 3. Pre-submit stock check ────────────────────────────────────────────
	before_submit(frm) {
		// If we are re-entering after the dialog applied alternates, skip check.
		if (_pk_skip_stock_check) {
			_pk_skip_stock_check = false;
			return;
		}

		// Collect only rows that carry allow_alternative_item = 1.
		const items_to_check = (frm.doc.required_items || [])
			.filter(d => cint(d.allow_alternative_item))
			.map(d => ({
				name: d.name,
				item_code: d.item_code,
				required_qty: d.required_qty,
				allow_alternative_item: d.allow_alternative_item,
			}));

		if (!items_to_check.length) return; // nothing to check

		// Block the current submit pass until the async check completes.
		frappe.validated = false;

		frappe.call({
			method: "production_kit.manufacturing.stock_check.check_material_availability",
			args: {
				work_order: frm.doc.name,
				items: JSON.stringify(items_to_check),
			},
			freeze: true,
			freeze_message: __("Checking material availability…"),
			callback(r) {
				const shortages = r.message || [];
				if (!shortages.length) {
					// All materials are available — let the submit through.
					_pk_skip_stock_check = true;
					frm.savesubmit();
					return;
				}
				// Show the shortage / alternate-selection dialog.
				production_kit.show_shortage_dialog(frm, shortages);
			},
		});
	},
});

// ─── Shortage dialog & alternate picker ──────────────────────────────────────

window.production_kit = window.production_kit || {};

/**
 * show_alternate_dialog
 * Opens a table dialog listing every required_items row that has
 * allow_alternative_item = 1.  Each row gets an inline Link field so the user
 * can pick a replacement; clicking "Apply Alternates" writes all selections
 * back to the form at once.
 *
 * @param {object} frm - Frappe form object
 */
production_kit.show_alternate_dialog = function (frm) {
	const alt_rows = (frm.doc.required_items || []).filter(r => cint(r.allow_alternative_item));

	if (!alt_rows.length) {
		frappe.msgprint({
			title: __("No Alternates Configured"),
			message: __("No items in Required Items have 'Allow Alternative Item' enabled."),
			indicator: "blue",
		});
		return;
	}

	// Holds one Frappe Link control per row: { row_name: control }
	const controls = {};

	const d = new frappe.ui.Dialog({
		title: __("Select Alternate Items"),
		fields: [{ fieldtype: "HTML", fieldname: "alt_table" }],
		primary_action_label: __("Apply Alternates"),
		primary_action() {
			const updates = [];
			alt_rows.forEach(row => {
				const new_item = controls[row.name] && controls[row.name].get_value();
				if (new_item) updates.push({ row, new_item });
			});

			if (!updates.length) {
				frappe.msgprint({
					title: __("Nothing Selected"),
					message: __("Please select at least one alternate item before applying."),
					indicator: "orange",
				});
				return;
			}

			Promise.all(
				updates.map(({ row, new_item }) =>
					frappe.db.get_value("Item", new_item, "item_name").then(r => {
						row.original_item = row.original_item || row.item_code;
						row.item_code = new_item;
						row.item_name = (r.message && r.message.item_name) || new_item;
					})
				)
			).then(() => {
				frm.refresh_field("required_items");
				frm.dirty();
				d.hide();
			});
		},
		secondary_action_label: __("Cancel"),
		secondary_action() { d.hide(); },
	});

	d.show();

	const $area = d.fields_dict.alt_table.$wrapper;
	$area.html(`
<table class="table table-bordered" style="margin-bottom:0;font-size:12px">
  <thead style="background:#f7f7f7">
    <tr>
      <th style="padding:6px 8px">${__("Item")}</th>
      <th style="padding:6px 8px;text-align:right">${__("Req. Qty")}</th>
      <th style="padding:6px 8px;min-width:220px">${__("Alternate Item")}</th>
    </tr>
  </thead>
  <tbody>
    ${alt_rows.map((row, i) => `
      <tr>
        <td style="padding:6px 8px;vertical-align:middle">
          <b>${frappe.utils.escape_html(row.item_code)}</b><br>
          <span class="text-muted" style="font-size:11px">${frappe.utils.escape_html(row.item_name || "")}</span>
        </td>
        <td style="padding:6px 8px;text-align:right;vertical-align:middle">${row.required_qty}</td>
        <td style="padding:6px 8px;vertical-align:middle" data-alt-idx="${i}"></td>
      </tr>`).join("")}
  </tbody>
</table>`);

	// Attach a Frappe Link control into each alternate cell.
	alt_rows.forEach((row, i) => {
		const $cell = $area.find(`[data-alt-idx="${i}"]`);
		const ctrl = frappe.ui.form.make_control({
			parent: $cell[0],
			df: {
				fieldtype: "Link",
				options: "Item",
				fieldname: `alt_item_${i}`,
				label: "",
				placeholder: __("Search item…"),
				get_query() {
					return {
						filters: {
							allow_alternative_item: 1,
							disabled: 0,
							name: ["!=", row.item_code],
						},
					};
				},
			},
			doc: {},
			render_input: true,
		});
		ctrl.refresh();
		$cell.find(".control-label, .help-box").hide();
		controls[row.name] = ctrl;
	});
};

/**
 * show_shortage_dialog
 * Renders a modal listing every item that is short.  The user must choose an
 * alternate for each row before "Apply Alternates & Submit" becomes effective.
 *
 * @param {object} frm      - Frappe form object
 * @param {Array}  shortages - Array of shortage dicts returned by the server
 */
production_kit.show_shortage_dialog = function (frm, shortages) {
	// Tracks user selections: { [row_name]: { item_code, item_name } }
	const resolved = {};

	// ── HTML builders ────────────────────────────────────────────────────────
	function row_html(s) {
		const alt = resolved[s.row_name];
		const alt_cell = alt
			? `<div class="text-success" style="font-size:11px">
				 <b>${frappe.utils.escape_html(alt.item_code)}</b><br>
				 <span class="text-muted">${frappe.utils.escape_html(alt.item_name || "")}</span>
			   </div>`
			: `<span class="text-muted" style="font-size:11px">&mdash;</span>`;

		const badge_class = s.available_qty > 0 ? "badge-warning" : "badge-danger";

		return `
<tr data-row="${frappe.utils.escape_html(s.row_name)}">
  <td style="padding:6px 8px;vertical-align:middle">
	<b style="font-size:12px">${frappe.utils.escape_html(s.item_code)}</b>
	<br><span class="text-muted" style="font-size:11px">${frappe.utils.escape_html(s.item_name || "")}</span>
	${s.default_warehouse
		? `<br><span class="text-muted" style="font-size:10px">${__("Default WH")}: ${frappe.utils.escape_html(s.default_warehouse)}</span>`
		: ""}
  </td>
  <td style="padding:6px 8px;text-align:right;vertical-align:middle;font-size:12px">${s.required_qty}</td>
  <td style="padding:6px 8px;text-align:right;vertical-align:middle">
	<span class="badge ${badge_class}" style="font-size:11px">${s.available_qty}</span>
  </td>
  <td style="padding:6px 8px;vertical-align:middle" class="alt-val">${alt_cell}</td>
  <td style="padding:6px 8px;text-align:center;vertical-align:middle">
	<button class="btn btn-xs btn-default btn-set-alt"
			data-row="${frappe.utils.escape_html(s.row_name)}">
	  ${alt ? __("Change") : __("Set Alternate")}
	</button>
  </td>
</tr>`;
	}

	function build_html() {
		const total = shortages.length;
		const done = shortages.filter(s => resolved[s.row_name]).length;
		const progress_pct = total ? Math.round((done / total) * 100) : 0;

		return `
<div class="alert alert-warning" style="margin-bottom:12px;font-size:13px">
  <b>${__("Material Shortage Detected")}</b><br>
  ${__("The items below are unavailable in all warehouses.")}
  ${__("Set an alternate for each before submitting.")}
</div>
<div style="margin-bottom:8px">
  <div class="progress" style="height:6px;margin-bottom:4px">
	<div class="progress-bar progress-bar-success" style="width:${progress_pct}%"></div>
  </div>
  <small class="text-muted">${done} / ${total} ${__("resolved")}</small>
</div>
<table class="table table-bordered" style="font-size:12px;margin-bottom:0">
  <thead style="background:#f7f7f7">
	<tr>
	  <th style="padding:6px 8px">${__("Item")}</th>
	  <th style="padding:6px 8px;text-align:right">${__("Req. Qty")}</th>
	  <th style="padding:6px 8px;text-align:right">${__("Available")}</th>
	  <th style="padding:6px 8px">${__("Alternate Selected")}</th>
	  <th style="padding:6px 8px"></th>
	</tr>
  </thead>
  <tbody>${shortages.map(row_html).join("")}</tbody>
</table>`;
	}

	// ── Dialog ───────────────────────────────────────────────────────────────
	const d = new frappe.ui.Dialog({
		title: __("Material Shortage — Action Required"),
		fields: [{ fieldtype: "HTML", fieldname: "content", options: build_html() }],
		primary_action_label: __("Apply Alternates & Submit"),
		primary_action() {
			const missing = shortages.filter(s => !resolved[s.row_name]);
			if (missing.length) {
				frappe.msgprint({
					title: __("Incomplete"),
					message: __("{0} item(s) still require alternates.", [missing.length]),
					indicator: "orange",
				});
				return;
			}

			// Apply every chosen alternate directly onto the in-memory form rows.
			for (const [row_name, alt] of Object.entries(resolved)) {
				const row = (frm.doc.required_items || []).find(r => r.name === row_name);
				if (!row) continue;
				const original = shortages.find(s => s.row_name === row_name);
				// Preserve original_item for traceability (ERPNext uses this field).
				row.original_item = row.original_item || (original && original.item_code) || "";
				row.item_code = alt.item_code;
				row.item_name = alt.item_name;
			}

			// Mark form dirty so Frappe knows to persist changes on save.
			frm.dirty();
			d.hide();

			// Re-trigger submit; the guard flag bypasses the stock check this pass.
			_pk_skip_stock_check = true;
			frm.savesubmit();
		},
		secondary_action_label: __("Cancel"),
		secondary_action() { d.hide(); },
	});

	d.show();
	_attach_alt_handlers();

	// ── Button click handler (re-attached after each re-render) ──────────────
	function _attach_alt_handlers() {
		d.$wrapper.find(".btn-set-alt").off("click").on("click", function () {
			const row_name = $(this).data("row");
			const shortage = shortages.find(s => s.row_name === row_name);
			if (!shortage) return;

			production_kit.open_alternate_picker(shortage, function (alt) {
				resolved[row_name] = alt;
				// Refresh the dialog body to show the new selection.
				d.fields_dict.content.$wrapper.html(build_html());
				_attach_alt_handlers();
			});
		});
	}
};

/**
 * open_alternate_picker
 * Opens a small prompt with a Link field restricted to items that carry
 * allow_alternative_item = 1 in the Item master.  No Item Alternative records
 * need to exist — any matching item can be chosen.
 *
 * @param {object}   shortage  - The shortage row from the dialog
 * @param {function} callback  - Called with { item_code, item_name } on confirm
 */
production_kit.open_alternate_picker = function (shortage, callback) {
	frappe.prompt(
		[
			{
				label: __("Replacement for: {0}", [shortage.item_code]),
				fieldname: "item_code",
				fieldtype: "Link",
				options: "Item",
				reqd: 1,
				description: __(
					"Shows all items where 'Allow Alternative Item' is enabled in the Item master."
				),
				get_query() {
					return {
						filters: {
							allow_alternative_item: 1,
							disabled: 0,
							name: ["!=", shortage.item_code],
						},
					};
				},
			},
		],
		function (vals) {
			// Fetch the item_name for display purposes.
			frappe.db.get_value("Item", vals.item_code, "item_name", function (r) {
				callback({
					item_code: vals.item_code,
					item_name: (r && r.item_name) || vals.item_code,
				});
			});
		},
		__("Select Alternate Item"),
		__("Apply")
	);
};
