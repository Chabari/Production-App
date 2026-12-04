# Production Kit - setup and reference

Reusable manufacturing customizations for **Frappe / ERPNext v15**, installable on any client site.

This file is the single source of truth for the app. **If you are Claude (or any assistant)
continuing this work: read all of it before changing anything, then read "For Claude" at the end.**

---

## 1. Ground rules

1. **Never install this app on a site with another app that defines the same DocTypes**
   (BOM Analysis, BOM Planning, BOM Selector, Sales Projection, ...) or the same Client Script names.
2. **Fixtures are overwritten on every `bench migrate`** (Frappe imports them with `force=True`).
   Client Scripts, Custom Fields, Property Setters and Print Formats listed in section 6 belong to
   the app: change them in the app (or change them on a site, then `export-fixtures`, see section 9),
   never only in the UI - a UI-only edit is lost at the next migrate.
3. **Workflows are NOT fixtures.** They are created once, inactive, by `setup/install.py` and never
   touched again, so activating or editing one on a site is permanent.
4. Python / JS changes need `bench build --app production_kit` and a web restart
   (`sudo bench restart` or `sudo supervisorctl restart all` where gunicorn runs as root).
5. ERPNext core must stay clean. Every change to core behaviour that production depends on is
   implemented here as an override (section 6.2). Do not edit `apps/erpnext`.

## 2. Requirements

- Frappe v15 + ERPNext v15 (built and tested against ERPNext 15.93.2 / Frappe 15.94.1).
  `overrides/` copy or subclass core methods - after a major ERPNext upgrade re-check them (section 8).
- Python package `pyqrcode` (ships with Frappe) for the QR on the Work Order print.
- No `server_script_enabled` needed: all server-side logic is in Python.

## 3. Install

```bash
cd ~/frappe-bench
bench get-app <git-url-or-path>/production_kit      # or copy apps/production_kit and: ./env/bin/pip install -e apps/production_kit
bench --site <site> install-app production_kit       # imports fixtures, creates the workflow templates (inactive)
bench build --app production_kit
sudo bench restart                                   # or restart supervisor
```

Install creates (`setup/install.py`): role **General Manager** if missing, the workflow states and
actions used by the templates, and 4 workflows **inactive**: "Work order Approval", "Stock Entry",
"Raw Material Requisition", "Job card  Approvals" (two spaces - keep the exact name).

## 4. Per-site setup checklist (do in this order)

| # | What | Where | Why |
|---|------|-------|-----|
| 1 | Company **Default Electricity Cost Account** and **Default Wages Cost Account** | Company > Accounts (custom fields, under Default Operating Cost Account) | Manufacture entry books the operating-cost split there. Falls back to Default Operating Cost Account, then Expenses Included In Valuation. |
| 2 | Workstation **Electricity** and **Labour** hour rates (standard fields `hour_rate_electricity`, `hour_rate_labour`) | Workstation | Only these two rates are costed (rent / consumable rates are ignored). |
| 3 | Workstation **Warehouse** (optional) | Workstation | A new Job Card takes it as its WIP warehouse. |
| 4 | Manufacturing Settings (WIP / FG / scrap warehouses + recommended values) | run `apply_recommended_settings` (below) or set by hand | Tested configuration; yield-gain handling needs `job_card_excess_transfer = 1`. |
| 5 | Production Kit switches | Manufacturing Settings > **Production Kit** section | Section 5. **Decide the no-process-loss rule for this company.** |
| 6 | Company logo, Address (linked to the Company), phone, email, website, Tax ID | Company + Address | The 4 print formats draw their header and footer from these; nothing is hard-coded. Print with **Letter Head off**. |
| 7 | Tick **Selling Warehouse** on warehouses stock is sold from | Warehouse (custom field `custom_selling_warehouse`) | Only used by the workflow conditions (routes to Sales Manager). |
| 8 | Roles on users: Manufacturing User / Manager, Stock Manager, Sales Manager, Accounts Manager, General Manager | User | Workflow approvers. |
| 9 | Review then activate workflows | Workflow list | Section 6.7. |
| 10 | Optional: workflow approval e-mails | `bench --site <site> set-config production_kit_workflow_emails 1` (and `production_kit_notification_url` if links must point elsewhere) | Off by default. |

```bash
bench --site <site> execute production_kit.setup.install.apply_recommended_settings \
  --kwargs "{'wip_warehouse': 'Work In Progress - XX', 'fg_warehouse': 'Finished Goods - XX', 'scrap_warehouse': 'Rejects - XX'}"
```
It prints each change. Recommended values: backflush on *Material Transferred for Manufacture*, material
consumption on, RM cost from consumption entry on, **excess transfer on**, time logs enforced,
corrective-operation cost in FG valuation on, BOM cost auto-update on, capacity planning off,
overtime and holidays allowed, over-production 20 % (Work Order) / 10 % (Sales Order).

## 5. Feature switches (Manufacturing Settings > Production Kit)

| Switch (field) | Default | On | Off |
|---|---|---|---|
| Split operating cost into Electricity and Wages (`custom_pk_split_operating_cost`) | ON | Work Order cost = electricity rate x WO lead time (else op time) + labour rate x actual op time (else planned). Totals in `custom_electricity_cost` / `custom_total_wages_cost`; the Manufacture entry gets 2 Additional Cost lines to the Company accounts (whole WO totals, not pro-rated; core's "Non stock items" line is dropped). | Standard ERPNext operating cost. |
| Short production completes the Work Order (no Process Loss) (`custom_pk_no_process_loss_rule`) | ON | Job Card *Qty to Manufacture* follows the completed qty (Client Script "align"), any operation with output is Completed, a WO with operations all Completed and something produced is **Completed** below plan. Rejects go in the Job Card **Scrap Items** table (zero value). | Standard ERPNext: shortfall becomes Process Loss; WO stays In Process until fully produced or Closed. |

The Complete Job dialog (Qty to Manufacture / Completed / Process Loss) is always on.

**Note:** some processes have genuine process loss (e.g. a feed mill: moisture / shrink, dust). If the
client wants that loss recorded as Process Loss, turn the second switch OFF. Discuss with the client first.

## 6. Inventory - everything this app does

### 6.1 Hooks (`production_kit/hooks.py`)

| DocType | Event | Function | Purpose |
|---|---|---|---|
| BOM | before_save | `manufacturing/doc_hooks.bom_before_save` | BOM with operations -> `transfer_material_against = "Job Card"` (was Server Script "BOM"). **Load-bearing** for yield gain and the Job Card Steps ribbon. |
| Job Card | before_insert | `doc_hooks.job_card_before_insert` | WIP warehouse = Workstation warehouse (was Server Script "Job Card"). |
| Material Request | before_insert | `doc_hooks.material_request_before_insert` | Line `actual_qty` = stock across **all** warehouses, `custom_deficit_qty` = qty - stock (was Server Script "Material Request"). |
| Work Order | before_insert | `planning.skip_duplicate_draft_work_order` | No second draft WO for the same Production Plan item. |
| Work Order | before_save | `manufacturing/bom_alternative_rule.apply_bom_alternative_item_overrides` | Item-level "allow alternative item" carried to WO rows / header. |
| Work Order | before_submit | `manufacturing/stock_check.validate_material_availability_on_submit` | Blocks submit when an alternative-allowed material is short across all warehouses. |
| Stock Entry | validate | `manufacturing/work_order_returns.validate_return_qty`, `validate_transfer_before_consumption` | No over-return of WIP; consumption entry can't precede its transfer. |
| WO / SE / MR | after_workflow_action | `workflow_notifications.send_workflow_notification` | Approval e-mails, off unless `production_kit_workflow_emails` (section 4). |
| - | extend_bootinfo | `doc_hooks.extend_bootinfo` | `frappe.boot.production_kit` = the two switches (read by Client Scripts). |
| - | after_install / after_migrate | `setup/install.create_workflow_templates` | Section 3. |

`doctype_js`: Work Order -> `work_order_returns.js`, `work_order.js` (Alternate Item picker, shortage
dialog on submit, fixed Return Components); Job Card -> `job_card_complete.js`.
`doctype_list_js`: Work Order -> return-pending indicator. Jinja: `work_order_body`, `production_qr`.

### 6.2 Overrides (changes to ERPNext core behaviour)

| Override | Replaces | Notes |
|---|---|---|
| `overrides/work_order.py::CustomWorkOrder.calculate_operating_cost` | core `work_order.py` | Switch 1. |
| `CustomWorkOrder.get_status`, `update_operation_status` | core `work_order.py` | Switch 2. Needs the WO to have operations (completing operation-less WOs after the first partial Manufacture entry would break multi-batch WOs). `update_operation_status` also skips core's "Completed Qty cannot be greater than Qty to Manufacture"; allowance is still enforced on Job Card / Stock Entry. |
| `overrides/stock_entry.py::CustomStockEntry.get_items` (+ `set_split_operating_costs`) | core `work_order.make_stock_entry` | Switch 1. Applies to every way a Manufacture entry gets items (Finish button and Get Items). Stays `@frappe.whitelist()`. |
| `CustomStockEntry.add_transfered_raw_materials_in_items` | core `stock_entry.py` | Backflush capped at what is in WIP, so a **yield gain** (more good output from the same material) consumes all transferred material and no more. |
| `overrides/job_card.py::CustomJobCard.validate_transfer_qty` | core `job_card.py` | Lets a Job Card complete above the transferred qty when every raw-material row already has its BOM qty in WIP (yield gain). A real missing transfer still blocks. |
| `overrides/job_card.py::make_time_log` (via `override_whitelisted_methods`) | core `job_card.py` | Writes `for_quantity` sent by the Complete Job dialog. |
| `public/js/job_card_complete.js` | core `job_card.js` | Complete Job dialog: Qty to Manufacture / Completed Quantity / Process Loss Quantity. Swaps core's button after core's `prepare_timer_buttons`; replaces `frm.events.complete_job`. |

### 6.3 Client Scripts (fixtures, module "Production Kit")

| Name | DocType | What it does |
|---|---|---|
| Work Order Approval Readiness | Work Order | On workflow **Approve**, checks live stock at each source store; if short, a warning with "print requisition" / "approve anyway" (never blocks). Opens print format **Production Work Order**. |
| BOM Costs | BOM | Intro banner with electricity / wages cost from the Workstation rates. |
| Job Card Steps | Job Card | 6-step ribbon: Material Request -> Transfer -> Start -> End -> Qty logged -> Submit; submit gate. Transfer step sums submitted "Material Transfer for Manufacture" entries per item. |
| Job card | Job Card | Time-log minutes editable; in a multi-operation chain, caps Qty to Manufacture at the previous completed Job Card's qty. Never fires core's `for_quantity` trigger once material is transferred (it would wipe `transferred_qty`). |
| Job Card - align for_quantity to completed | Job Card | Switch 2: Qty to Manufacture follows the completed qty so the shortfall is not Process Loss. Only active when the switch is on. |
| Production Plan | Production Plan | "Get Items With BOM" button: pick FG items with a default BOM, fills po_items (walking sub-assemblies) and mr_items (`planning.populate_production_plan_items`). |
| Work Order Consumption | Work Order | Hides the "Material Consumption" button (consumption is backflushed). |

Client Scripts run in their own function scope: a helper shared by two scripts must be copied into both.

### 6.4 Custom Fields (fixtures)

BOM `custom_bom_title` (BOM title field) - Company `custom_default_wages_cost_account`,
`custom_default_electricity_cost_account` - Work Order `custom_work_order_id` (BOM Analysis run id),
`custom_production_machine`, `custom_electricity_cost`, `custom_total_wages_cost` - Production Plan
`custom_get_items_with_bom` (button) - Material Request Item `custom_deficit_qty` - Item
`custom_sales_projection_quantity` - Warehouse `custom_selling_warehouse` - Manufacturing Settings
`custom_pk_section`, `custom_pk_split_operating_cost`, `custom_pk_column_break`,
`custom_pk_no_process_loss_rule`.

### 6.5 Property Setters (fixtures)

BOM: title = `custom_bom_title`, searchable by title, title shown in links, **transfer against Job
Card by default**, allow alternative item by default, list columns. BOM Item / Work Order / Work Order
Item: allow alternative item by default. Work Order: multi-level BOM off by default, list / filter
columns. Job Card: list columns. Material Request Item: column widths, stock shown in grid. Default
print formats: Work Order, Production Plan, Stock Entry, Material Request -> the formats below.
To give a doctype back its standard print, delete its `...-main-default_print_format` Property Setter
from `fixtures/property_setter.json` (and on the site).

### 6.6 Print Formats (fixtures, Jinja, A4, own header - print with Letter Head off)

| Name | DocType | Content |
|---|---|---|
| Production Work Order | Work Order | Production order + material requisition with live stock per source store, QR to the WO. |
| Production Plan Sheet | Production Plan | FG table + raw materials table. |
| Production Stock Entry | Stock Entry | Quantities only, approver from the workflow. |
| Production Material Request | Material Request | Requisition with issued / ordered columns. |
| Work Order Creator A4 | BOM Analysis | Builder format. |

Brand-neutral: company name, logo (Company logo, else default Letter Head image), address, phone,
email, website and Tax ID come from the Company and its Address. Accent colour `#1f3b57` (CSS).
Pagination is computed in Jinja with fixed A4 pages: header band 34 mm, footer 44 mm - keep those
if you restyle.

### 6.7 Workflows (templates in `production_kit/setup/workflows/`, installed inactive)

| Workflow | DocType | Route |
|---|---|---|
| Work order Approval | Work Order | Draft -(Manufacturing User)-> Production Manager Approvals -(Manufacturing Manager)-> Approved / Rejected / back to Draft. |
| Stock Entry | Stock Entry | Manufacture & Material Consumption -> Manufacturing Manager; into a *Selling Warehouse* other than the default FG warehouse -> Sales Manager; everything else -> Stock Manager. |
| Raw Material Requisition | Material Request | Purchase -> General Manager; into a Selling Warehouse -> Sales Manager; else Stock Manager. |
| Job card  Approvals | Job Card | Optional; without it Job Cards submit directly. |

The default FG warehouse is read from Manufacturing Settings `default_fg_warehouse`.
Activating a workflow creates its `workflow_state` field; approvals then gate submit.

### 6.8 DocTypes, report objects

| DocType | Use | Status |
|---|---|---|
| BOM Analysis (single) + Work Order Creator Item | Pick BOMs + qty -> create Work Orders / a purchase Material Request; print "Work Order Creator A4". | **Unproven** in production. |
| BOM Planning (single) + BOM Selector Item | Pick BOMs -> make a Production Plan (`planning.make_production_plan`). | Unproven. |
| BOM Selector | List active BOMs for items. | Unproven. |
| Sales Projection + Sales Projection Item | Projected sales per FG item -> Item `custom_sales_projection_quantity`, purchase MR. | **Unproven.** Known bug: `before_save` reloads the lines from the Item master, so projected quantities typed on the form are overwritten. Fix before relying on it. |
| Number Card "Pending Work Orders" | Workspace card. | Used. |

Security: `bom_analysis.work_order_body` is a plain Jinja helper (not whitelisted) using a bound SQL
parameter, and `sales_projection.on_update` uses bound parameters. Keep it that way.

## 7. How production runs (the process this kit encodes)

1. **Plan**: Production Plan > *Get Items With BOM* (or BOM Planning) -> FG + sub-assemblies + raw materials.
2. **Work Order** created (one draft per plan item). Print **Production Work Order** for stores; on
   *Approve* the readiness check warns about short materials. Submit is blocked if an
   alternative-allowed material is short everywhere -> use *Alternate Item*.
3. **Job Card** per operation (BOM has operations -> transfers against Job Card). Steps ribbon:
   raise Material Request (deficit qty shown) -> stores transfer to WIP (workstation warehouse) ->
   Start -> Complete Job (Qty run / Good / Process Loss) -> rejects in **Scrap Items** -> Submit.
4. **Manufacture** entry from the Work Order: raw materials backflushed from WIP (capped at what is
   there), FG at good qty, scrap rows zero-valued, Electricity + Wages additional costs.
5. Leftovers: **Return Components** (fixed: never proposes an already-returned qty twice).
6. Over-production up to the allowance %; yield gain (more good output from the same material) is
   accepted without a phantom transfer.

## 8. Known quirks and gotchas

- Electricity is costed per operation x the **whole WO lead time**; a WO with several operations
  counts the lead time once per operation (by design).
- The Manufacture entry carries the **whole** WO electricity / wages totals even on a partial
  Manufacture entry (by design). Make one Manufacture entry per WO, or turn switch 1 off.
- Core `job_card.js` handles a `for_quantity` change by emptying the items table and re-reading the
  BOM, which zeroes `transferred_qty`. Never `frm.set_value('for_quantity', ...)` once material is
  transferred - set `frm.doc.for_quantity` and `refresh_field` (see "Job card" / align scripts).
- `doctype_list_js` / list `add_fields` with spaces in field names need backticks.
- Web workers preload code: after Python changes restart them, or old code keeps running.
- After an ERPNext upgrade re-diff these core functions against the overrides:
  `StockEntry.add_transfered_raw_materials_in_items`, `StockEntry.get_items`,
  `WorkOrder.calculate_operating_cost` / `get_status` / `update_operation_status`,
  `JobCard.validate_transfer_qty`, `job_card.make_time_log`, `job_card.js prepare_timer_buttons`.

## 9. Maintaining the fixtures

- Changed something on a site that has this app: `bench --site <site> export-fixtures --app production_kit`
  (exports every record with module "Production Kit"), review the diff, commit.

## 10. Smoke test after install (≈20 min on a copy of the target site)

1. `bench --site <site> migrate` twice - no errors; workflows still inactive; fields visible.
2. Manufacturing Settings shows the Production Kit section, both switches ticked.
3. Workstation with electricity 100/h and labour 60/h, BOM with one 60-min operation -> BOM shows the
   cost banner. Work Order for 10 -> `custom_electricity_cost` / `custom_total_wages_cost` filled.
4. Job Card: transfer material, Complete Job -> dialog shows Qty to Manufacture 10; enter Qty to
   Manufacture 9, Completed 9 (process loss 0). Typing 9 straight into the time-log grid does the
   same via the align script. Add 1 reject in Scrap Items; submit.
5. Finish -> Manufacture entry has 2 Additional Cost lines to the Company accounts; WO = **Completed**
   at 9 of 10 (switch 2).
6. Print the Work Order, Production Plan, Stock Entry and Material Request: company header from the client's Company, no other branding.
7. Switch 2 off, new WO for 10, same 9 / 9 run: WO stays **In Process** (standard). With
   Qty to Manufacture 10 / Completed 9 instead, the 1 is booked as Process Loss and the WO completes.

## 11. For Claude

- Read this file, then `hooks.py`, then the module you are changing. Comments in the code explain
  why each override exists - keep them accurate.
- Workflow for any change: develop on a test copy of the site, never on a client's live site first;
  read-only SQL against live data is fine (build a `[client]` my.cnf from the site's
  `site_config.json` db_name / db_password, host 127.0.0.1).
- Keep sections 4-8 of this file in step with the code in the same change.
- Changing a fixture: edit `fixtures/*.json` (or the site + export-fixtures), bump the record's
  `modified`, `bench migrate`, verify, commit.
- Open items: (a) decide the no-process-loss switch with each client; (b) Sales Projection
  before_save bug; (c) BOM Analysis / BOM Planning / BOM Selector are unproven.
