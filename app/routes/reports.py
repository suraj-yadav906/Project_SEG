"""Reports blueprint: Monthly/Yearly, Member Statement, Expense Register, External Donations, Income, Pending Dues + CSV/Excel/PDF."""

from flask import Blueprint, Response, abort, render_template, request, session
from flask_babel import gettext as _

from app.services.auth_service import login_required
from app.services.expense_service import list_categories
from app.services.finance_service import (
    get_all_pending_dues,
    get_financial_summary,
    get_member_pending_dues,
)
from app.services.member_service import get_member_by_id, list_active_members_brief
from app.services.report_service import (
    build_csv_bytes,
    build_excel_bytes,
    build_pdf_bytes,
    get_available_years,
    get_expense_register_report,
    get_external_donations_report,
    get_income_register_report,
    get_member_statement,
    get_monthly_summary,
    get_yearly_summary,
)

reports_bp = Blueprint("reports", __name__, url_prefix="/reports")


@reports_bp.route("/")
@login_required
def index():
    """Reports hub with Monthly, Yearly, Member Statement, Expense Register, External Donations, Income, and Pending Dues."""
    tab = request.args.get("tab", "monthly").strip()
    if tab not in ("monthly", "yearly", "member", "expenses", "donations", "income", "dues"):
        tab = "monthly"

    is_admin = session.get("role") == "ADMIN"
    if tab in ("donations", "income") and not is_admin:
        abort(403)

    summary = get_financial_summary()
    years = get_available_years()

    year_raw = request.args.get("year", "").strip()
    try:
        year = int(year_raw) if year_raw else None
    except ValueError:
        year = None

    cat_raw = request.args.get("category_id", "").strip()
    try:
        category_id = int(cat_raw) if cat_raw else None
    except ValueError:
        category_id = None
    exp_status = request.args.get("status", "ACTIVE").strip().upper()

    if is_admin:
        mem_raw = request.args.get("member_id", "").strip()
        try:
            target_member_id = int(mem_raw) if mem_raw else session["member_id"]
        except ValueError:
            target_member_id = session["member_id"]
        members_list = list_active_members_brief()
    else:
        mem_raw = request.args.get("member_id", "").strip()
        if mem_raw and mem_raw != str(session["member_id"]):
            abort(403)
        target_member_id = session["member_id"]
        members_list = []

    monthly_rows = get_monthly_summary(year=year) if tab == "monthly" else []
    yearly_rows = get_yearly_summary() if tab == "yearly" else []
    statement = get_member_statement(target_member_id) if tab == "member" else None
    expense_rows = (
        get_expense_register_report(year=year, category_id=category_id, status=exp_status)
        if tab == "expenses"
        else []
    )
    categories = list_categories(active_only=False) if tab == "expenses" else []
    donation_rows = get_external_donations_report(year=year, status="") if tab == "donations" else []
    income_rows = get_income_register_report(year=year, status="") if tab == "income" else []

    if tab == "dues":
        if is_admin:
            dues_data = get_all_pending_dues()
            dues_rows = dues_data["rows"]
            dues_total_amt = dues_data["total_pending_amount"]
            dues_total_months = dues_data["total_pending_months"]
        else:
            m = get_member_by_id(session["member_id"])
            my_dues = get_member_pending_dues(m)
            dues_rows = (
                [
                    {
                        "member_id": m["member_id"],
                        "member_code": m["member_code"],
                        "full_name": m["full_name"],
                        "area_or_ward": m["area_or_ward"],
                        "pending_months": my_dues["pending_months"],
                        "pending_count": my_dues["pending_count"],
                        "pending_amount": my_dues["pending_amount"],
                    }
                ]
                if my_dues["pending_count"] > 0
                else []
            )
            dues_total_amt = my_dues["pending_amount"]
            dues_total_months = my_dues["pending_count"]
    else:
        dues_rows = []
        dues_total_amt = 0
        dues_total_months = 0

    return render_template(
        "reports/index.html",
        tab=tab,
        is_admin=is_admin,
        summary=summary,
        years=years,
        year=year,
        category_id=category_id,
        exp_status=exp_status,
        categories=categories,
        members_list=members_list,
        target_member_id=target_member_id,
        monthly_rows=monthly_rows,
        yearly_rows=yearly_rows,
        statement=statement,
        expense_rows=expense_rows,
        donation_rows=donation_rows,
        income_rows=income_rows,
        dues_rows=dues_rows,
        dues_total_amt=dues_total_amt,
        dues_total_months=dues_total_months,
    )


def _prepare_report_dataset(report_type):
    """Build report title, headers, rows, and base filename for CSV/Excel/PDF exports."""
    is_admin = session.get("role") == "ADMIN"
    year_raw = request.args.get("year", "").strip()
    try:
        year = int(year_raw) if year_raw else None
    except ValueError:
        year = None

    if report_type == "monthly":
        rows = get_monthly_summary(year=year)
        return (
            "SEG Monthly Financial Summary",
            ["Month", "Members Paid", "Contributions (Rs)", "Fines (Rs)", "Ext Donations (Rs)", "Other Income (Rs)", "Expenses (Rs)", "Net Flow (Rs)"],
            [
                [
                    r["month_date"].strftime("%b %Y"),
                    r["members_paid"],
                    f"{r['contributions']:.2f}",
                    f"{r['fines']:.2f}",
                    f"{r['external_donations']:.2f}",
                    f"{r['other_income']:.2f}",
                    f"{r['expenses']:.2f}",
                    f"{r['net_flow']:.2f}",
                ]
                for r in rows
            ],
            "seg_monthly_summary",
        )

    if report_type == "yearly":
        rows = get_yearly_summary()
        return (
            "SEG Yearly Financial Summary",
            ["Year", "Contributions (Rs)", "Fines (Rs)", "Ext Donations (Rs)", "Other Income (Rs)", "Expenses (Rs)", "Net Surplus (Rs)"],
            [
                [
                    r["year"],
                    f"{r['contributions']:.2f}",
                    f"{r['fines']:.2f}",
                    f"{r['external_donations']:.2f}",
                    f"{r['other_income']:.2f}",
                    f"{r['expenses']:.2f}",
                    f"{r['net_flow']:.2f}",
                ]
                for r in rows
            ],
            "seg_yearly_summary",
        )

    if report_type == "member":
        mem_raw = request.args.get("member_id", "").strip()
        try:
            target_id = int(mem_raw) if mem_raw else session["member_id"]
        except ValueError:
            target_id = session["member_id"]
        if not is_admin and target_id != session["member_id"]:
            abort(403)
        st = get_member_statement(target_id)
        if not st:
            abort(404)
        return (
            f"Member Statement - {st['member']['member_code']} ({st['member']['full_name']})",
            ["Member ID", "Name", "Month", "Contribution (Rs)", "Fine (Rs)", "Payment Date", "Method", "Reference", "Status"],
            [
                [
                    st["member"]["member_code"],
                    st["member"]["full_name"],
                    h["for_month"].strftime("%b %Y"),
                    f"{float(h['amount']):.2f}",
                    f"{float(h['fine_amount']):.2f}",
                    str(h["payment_date"]),
                    h["payment_method"],
                    h["reference_id"] or "",
                    h["status"],
                ]
                for h in st["history"]
            ],
            f"seg_statement_{st['member']['member_code']}",
        )

    if report_type == "expenses":
        cat_raw = request.args.get("category_id", "").strip()
        try:
            category_id = int(cat_raw) if cat_raw else None
        except ValueError:
            category_id = None
        exp_status = request.args.get("status", "ACTIVE").strip().upper()
        rows = get_expense_register_report(year=year, category_id=category_id, status=exp_status)
        return (
            "SEG Expense Register",
            ["Serial No", "Date", "Category", "Beneficiary", "Description", "Amount (Rs)", "Recorded By", "Approved By", "Status"],
            [
                [
                    r["serial_no"],
                    str(r["expense_date"]),
                    r["category_name"],
                    r.get("beneficiary_name") or "",
                    r["description"],
                    f"{float(r['amount']):.2f}",
                    r["recorded_by_name"],
                    r["approved_by_name"] or "",
                    r["status"],
                ]
                for r in rows
            ],
            "seg_expense_register",
        )

    if report_type == "donations":
        if not is_admin:
            abort(403)
        rows = get_external_donations_report(year=year, status="")
        return (
            "SEG External Donations Register",
            ["Receipt No", "Date", "Donor Name", "Donor Type", "Purpose", "Amount (Rs)", "Method", "Reference", "Status"],
            [
                [
                    r["receipt_no"],
                    str(r["donation_date"]),
                    r["donor_name"],
                    r["donor_type"],
                    r["purpose"],
                    f"{float(r['amount']):.2f}",
                    r["payment_method"],
                    r["reference_id"] or "",
                    r["status"],
                ]
                for r in rows
            ],
            "seg_external_donations",
        )

    if report_type == "income":
        if not is_admin:
            abort(403)
        rows = get_income_register_report(year=year, status="")
        return (
            "SEG Other Income Register",
            ["Tx No", "Date", "Category", "Contributor", "Amount (Rs)", "Method", "Reference", "Historical", "Status"],
            [
                [
                    r["tx_no"],
                    str(r["payment_date"]),
                    r["category"],
                    r["contributor_name"],
                    f"{float(r['amount']):.2f}",
                    r["payment_method"],
                    r["reference_id"] or "",
                    "Yes" if r["is_historical"] else "No",
                    r["status"],
                ]
                for r in rows
            ],
            "seg_income_register",
        )

    if report_type == "dues":
        if is_admin:
            dues_rows = get_all_pending_dues()["rows"]
        else:
            m = get_member_by_id(session["member_id"])
            my_dues = get_member_pending_dues(m)
            dues_rows = (
                [
                    {
                        "member_code": m["member_code"],
                        "full_name": m["full_name"],
                        "area_or_ward": m["area_or_ward"],
                        "pending_months": my_dues["pending_months"],
                        "pending_count": my_dues["pending_count"],
                        "pending_amount": my_dues["pending_amount"],
                    }
                ]
                if my_dues["pending_count"] > 0
                else []
            )
        return (
            "SEG Pending Dues Report",
            ["Member ID", "Name", "Ward", "Pending Count", "Pending Months", "Amount Due (Rs)"],
            [
                [
                    r["member_code"],
                    r["full_name"],
                    r["area_or_ward"] or "",
                    r["pending_count"],
                    "; ".join(mth.strftime("%b %Y") for mth in r["pending_months"]),
                    f"{float(r['pending_amount']):.2f}",
                ]
                for r in dues_rows
            ],
            "seg_pending_dues",
        )

    abort(404)


@reports_bp.route("/export/<string:report_type>.csv")
@login_required
def export_csv(report_type):
    """Export the chosen report to a UTF-8 CSV file."""
    _title, headers, rows, base_name = _prepare_report_dataset(report_type)
    data = build_csv_bytes(headers, rows)
    return Response(
        data,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={base_name}.csv"},
    )


@reports_bp.route("/export/<string:report_type>.xlsx")
@login_required
def export_excel(report_type):
    """Export the chosen report as a formatted Excel (.xlsx) workbook."""
    title, headers, rows, base_name = _prepare_report_dataset(report_type)
    summary = get_financial_summary()
    summary_items = [
        ("Available Balance", f"Rs. {summary['available_balance']}"),
        ("Total Income", f"Rs. {summary.get('total_income', summary['total_contributions'])}"),
        ("Total Expenses", f"Rs. {summary['total_expenses']}"),
    ]
    data = build_excel_bytes(title, headers, rows, summary_items=summary_items)
    return Response(
        data,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={base_name}.xlsx"},
    )


@reports_bp.route("/export/<string:report_type>.pdf")
@login_required
def export_pdf(report_type):
    """Export the chosen report as a downloadable PDF document."""
    title, headers, rows, base_name = _prepare_report_dataset(report_type)
    summary = get_financial_summary()
    summary_items = [
        ("Balance", f"Rs. {summary['available_balance']}"),
        ("Contributions", f"Rs. {summary['total_contributions']}"),
        ("Ext Donations", f"Rs. {summary.get('total_external_donations', 0)}"),
        ("Expenses", f"Rs. {summary['total_expenses']}"),
    ]
    data = build_pdf_bytes(
        title,
        "Society Empowerment Group (SEG)",
        headers,
        rows,
        summary_items=summary_items,
    )
    return Response(
        data,
        mimetype="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={base_name}.pdf"},
    )
