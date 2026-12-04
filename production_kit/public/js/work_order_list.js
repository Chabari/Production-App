// Work Order list/form indicator override.
//
// Why a monkey-patch?
// Frappe's frappe.get_indicator() short-circuits on workflow state
// and on meta.states BEFORE it ever calls settings.get_indicator().
// (see apps/frappe/frappe/public/js/frappe/model/indicator.js)
// So overriding `frappe.listview_settings["Work Order"].get_indicator`
// alone does NOT work for doctypes that have a workflow + status states.
//
// We wrap frappe.get_indicator itself: for Work Order, compute our
// own indicator (workflow_state until "Approved", otherwise status);
// for every other doctype, defer to the original.

(function () {
	const DOCTYPE = "Work Order";
	const TO_RETURN_STATUS = "To Return";
	// Shared with the form indicator - see public/js/work_order_returns.js.
	const COMPLETED_STATUSES = production_kit.RETURNABLE_STATUSES;

	let active_listview = null;
	let to_return_docs = new Set();
	let pending_to_return_fetch = false;
	let last_to_return_key = "";

	const wf_colors = {
		"Production Manager Approvals": "orange",
		"Draft": "blue",
		"Rejected": "red",
		"Cancelled": "red",
	};

	const status_colors = {
		"To Return": "purple",
		"Draft": "red",
		"Stopped": "red",
		"Not Started": "red",
		"In Process": "orange",
		"Completed": "green",
		"Stock Reserved": "blue",
		"Stock Partially Reserved": "orange",
		"Closed": "gray",
		"Cancelled": "gray",
	};

	function has_components_to_return(doc) {
		if (!doc || !COMPLETED_STATUSES.includes(doc.status)) {
			return false;
		}

		if (Array.isArray(doc.required_items) && doc.required_items.length) {
			return doc.required_items.some(production_kit.row_has_qty_to_return);
		}

		return to_return_docs.has(doc.name);
	}

	function update_to_return_docs(listview) {
		if (!listview || !Array.isArray(listview.data)) return;

		const completed_docs = listview.data
			.filter((d) => COMPLETED_STATUSES.includes(d.status))
			.map((d) => d.name)
			.filter(Boolean);

		const fetch_key = completed_docs.slice().sort().join("|");
		if (fetch_key === last_to_return_key || pending_to_return_fetch) return;
		last_to_return_key = fetch_key;

		if (!completed_docs.length) {
			if (to_return_docs.size) {
				to_return_docs = new Set();
				listview.render();
			}
			return;
		}

		pending_to_return_fetch = true;

		// Use the SAME test as the Work Order form (work_order_returns.js).
		// Fetch the Work Order Item child rows directly and evaluate per row.
		frappe.call({
			method: "frappe.client.get_list",
			args: {
				doctype: "Work Order Item",
				parent: "Work Order",
				filters: [
					["parent", "in", completed_docs],
					["parenttype", "=", "Work Order"],
				],
				fields: ["parent", "consumed_qty", "transferred_qty", "returned_qty"],
				limit_page_length: 0,
			},
			callback: function (r) {
				const next = new Set();

				(r.message || []).forEach((d) => {
					if (production_kit.row_has_qty_to_return(d)) {
						next.add(d.parent);
					}
				});

				const changed =
					next.size !== to_return_docs.size ||
					[...next].some((name) => !to_return_docs.has(name)) ||
					[...to_return_docs].some((name) => !next.has(name));

				to_return_docs = next;
				pending_to_return_fetch = false;

				if (changed && active_listview) {
					active_listview.render();
				}
			},
			error: function () {
				pending_to_return_fetch = false;
			},
		});
	}

	function compute_indicator(doc) {
		// Unsaved -> orange "Not Saved" (match Frappe default)
		if (doc.__unsaved) return [__("Not Saved"), "orange"];

		if (has_components_to_return(doc)) {
			return [
				__(TO_RETURN_STATUS),
				status_colors[TO_RETURN_STATUS],
				`status,in,${COMPLETED_STATUSES.join(",")}`,
			];
		}

		// Before approval -> show workflow state
		if (doc.workflow_state && doc.workflow_state !== "Approved") {
			return [
				__(doc.workflow_state),
				wf_colors[doc.workflow_state] || "orange",
				`workflow_state,=,${doc.workflow_state}`,
			];
		}

		// Approved (or no workflow) -> native status
		if (doc.status) {
			return [
				__(doc.status),
				status_colors[doc.status] || "blue",
				`status,=,${doc.status}`,
			];
		}

		return null;
	}

	// --- Patch frappe.get_indicator ---
	const original_get_indicator = frappe.get_indicator;
	frappe.get_indicator = function (doc, doctype, show_workflow_state) {
		const dt = doctype || (doc && doc.doctype);
		if (dt === DOCTYPE) {
			const ind = compute_indicator(doc);
			if (ind) return ind;
		}
		return original_get_indicator.apply(this, arguments);
	};

	// --- Also register add_fields so workflow_state/status are loaded ---
	frappe.listview_settings[DOCTYPE] = frappe.listview_settings[DOCTYPE] || {};
	const s = frappe.listview_settings[DOCTYPE];
	const original_onload = s.onload;
	const original_before_render = s.before_render;

	s.onload = function (listview) {
		active_listview = listview;
		update_to_return_docs(listview);
		if (typeof original_onload === "function") {
			original_onload.apply(this, arguments);
		}
	};

	s.before_render = function () {
		update_to_return_docs(active_listview);
		if (typeof original_before_render === "function") {
			original_before_render.apply(this, arguments);
		}
	};

	s.add_fields = Array.from(
		new Set([...(s.add_fields || []), "workflow_state", "status"])
	);
})();
