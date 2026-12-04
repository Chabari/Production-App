"""
Workflow email notifications for approval-based doctypes.

Fires on every workflow action and emails ALL users whose roles
are listed as *allowed* in any transition rule that originates
from the document's new (current) state — i.e. the people who
can push the document further along.
"""

import frappe
from frappe import _
from frappe.utils import get_url_to_form


# Doctypes covered by this notification module
WORKFLOW_DOCTYPES = {
    "Stock Entry",
    "Material Request",
    "Purchase Receipt",
    "Purchase Order",
    "Request for Quotation",
    "Work Order",
}


def send_workflow_notification(doc, method=None):
    """
    Hook target for ``after_workflow_action``.

    Discovers the active workflow for the doctype, finds all
    transition rules whose *from-state* matches the document's
    current workflow_state, collects every role marked as
    ``allowed``, resolves the matching enabled System Users,
    and sends each one a styled HTML email.
    """
    # OFF by default. Enable per
    # site with:  bench --site <site> set-config production_kit_workflow_emails 1
    if not frappe.conf.get("production_kit_workflow_emails"):
        return

    if doc.doctype not in WORKFLOW_DOCTYPES:
        return

    current_state = doc.get("workflow_state")
    if not current_state:
        return

    workflow_name = frappe.db.get_value(
        "Workflow",
        {"document_type": doc.doctype, "is_active": 1},
        "name",
    )
    if not workflow_name:
        return

    workflow = frappe.get_doc("Workflow", workflow_name)

    # Collect roles allowed to act on the current state
    allowed_roles = set()
    for transition in workflow.transitions:
        if transition.state == current_state:
            allowed_roles.add(transition.allowed)

    if not allowed_roles:
        return

    recipients = _get_users_with_roles(list(allowed_roles))
    if not recipients:
        return

    _send_emails(doc, current_state, recipients)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_users_with_roles(roles):
    """Return a list of email addresses for enabled System Users holding any of *roles*."""
    rows = frappe.db.sql(
        """
        SELECT DISTINCT u.email
        FROM   `tabUser`     u
        JOIN   `tabHas Role` hr ON hr.parent = u.name
        WHERE  hr.role     IN %(roles)s
          AND  u.enabled    = 1
          AND  u.user_type  = 'System User'
          AND  u.email     IS NOT NULL
          AND  u.email     != ''
        """,
        {"roles": roles},
    )
    return [row[0] for row in rows]


def _send_emails(doc, current_state, recipients):
    """Build and dispatch the approval notification email."""
    # A site can point notification links at another address (e.g. an IP when
    # the public hostname is not reachable from the office) by setting
    # site_config "production_kit_notification_url". Defaults to the site URL.
    site_url = (
        frappe.conf.get("production_kit_notification_url")
        or frappe.db.get_default("site_url")
        or frappe.utils.get_url()
    ).rstrip("/")

    doc_url = f"{site_url}/app/{frappe.router.get_route_name(doc.doctype, doc.name)}/{doc.name}"

    # Use title / subject / name as a human-friendly header
    doc_label = (
        doc.get("title")
        or doc.get("subject")
        or doc.get("name")
        or doc.name
    )

    subject = _("[Action Required] {0} — {1} ({2})").format(
        doc.doctype, doc_label, current_state
    )

    # Build a small metadata table for the email body
    meta_rows = _build_meta_rows(doc)

    message = """
<p>Dear User,</p>
<p>
  A document has been submitted for your review and requires an approval action.
  Please log in and take the appropriate action.
</p>

<table style="border-collapse:collapse;width:100%;max-width:600px;font-family:Arial,sans-serif;font-size:14px;">
  <tr style="background:#f2f2f2;">
    <th style="text-align:left;padding:8px 12px;border:1px solid #ddd;">Field</th>
    <th style="text-align:left;padding:8px 12px;border:1px solid #ddd;">Value</th>
  </tr>
  <tr>
    <td style="padding:8px 12px;border:1px solid #ddd;"><strong>Document Type</strong></td>
    <td style="padding:8px 12px;border:1px solid #ddd;">{doctype}</td>
  </tr>
  <tr style="background:#f9f9f9;">
    <td style="padding:8px 12px;border:1px solid #ddd;"><strong>Document ID</strong></td>
    <td style="padding:8px 12px;border:1px solid #ddd;">{name}</td>
  </tr>
  <tr>
    <td style="padding:8px 12px;border:1px solid #ddd;"><strong>Current Status</strong></td>
    <td style="padding:8px 12px;border:1px solid #ddd;">
      <span style="background:#fff3cd;padding:2px 8px;border-radius:3px;border:1px solid #ffc107;">{state}</span>
    </td>
  </tr>
  {meta_rows}
</table>

<br>
<a href="{url}"
   style="display:inline-block;background:#1a73e8;color:#ffffff;padding:10px 24px;
          text-decoration:none;border-radius:4px;font-family:Arial,sans-serif;font-size:14px;">
  Open Document
</a>

<br><br>
<p style="color:#888;font-size:12px;">
  This is an automated notification from the workflow engine.
  Do not reply to this email.
</p>
""".format(
        doctype=doc.doctype,
        name=doc.name,
        state=current_state,
        url=doc_url,
        meta_rows=meta_rows,
    )

    frappe.sendmail(
        recipients=recipients,
        subject=subject,
        message=message,
        now=True,
    )


def _build_meta_rows(doc):
    """Return extra HTML table rows with doctype-specific fields."""
    rows = []
    bg = "#f9f9f9"

    def row(label, value):
        nonlocal bg
        r = (
            '<tr style="background:{bg};">'
            '<td style="padding:8px 12px;border:1px solid #ddd;"><strong>{label}</strong></td>'
            '<td style="padding:8px 12px;border:1px solid #ddd;">{value}</td>'
            "</tr>"
        ).format(bg=bg, label=label, value=value or "—")
        bg = "#ffffff" if bg == "#f9f9f9" else "#f9f9f9"
        return r

    doctype = doc.doctype

    if doctype == "Stock Entry":
        rows.append(row("Stock Entry Type", doc.get("stock_entry_type")))
        rows.append(row("Company", doc.get("company")))
        rows.append(row("Posting Date", doc.get("posting_date")))

    elif doctype == "Material Request":
        rows.append(row("Material Request Type", doc.get("material_request_type")))
        rows.append(row("Company", doc.get("company")))
        rows.append(row("Required By", doc.get("schedule_date")))

    elif doctype == "Purchase Receipt":
        rows.append(row("Supplier", doc.get("supplier")))
        rows.append(row("Company", doc.get("company")))
        rows.append(row("Posting Date", doc.get("posting_date")))
        rows.append(row("Grand Total", doc.get("grand_total")))

    elif doctype == "Purchase Order":
        rows.append(row("Supplier", doc.get("supplier")))
        rows.append(row("Company", doc.get("company")))
        rows.append(row("Transaction Date", doc.get("transaction_date")))
        rows.append(row("Grand Total", doc.get("grand_total")))

    elif doctype == "Request for Quotation":
        rows.append(row("Company", doc.get("company")))
        rows.append(row("Transaction Date", doc.get("transaction_date")))

    elif doctype == "Work Order":
        rows.append(row("Item to Manufacture", doc.get("production_item")))
        rows.append(row("Qty to Manufacture", doc.get("qty")))
        rows.append(row("Company", doc.get("company")))
        rows.append(row("Planned Start Date", doc.get("planned_start_date")))

    return "\n".join(rows)
