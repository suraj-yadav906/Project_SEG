"""Dashboard aggregations and Chart.js datasets backed by the central finance layer."""

from datetime import datetime
from app.db import query_all, query_one
from app.services.expense_service import list_expenses_filtered
from app.services.finance_service import (
    get_all_pending_dues,
    get_financial_summary,
    get_member_pending_dues,
    list_contributions_filtered,
)
from app.services.member_service import get_member_by_id
from app.services.settings_service import get_decimal_setting


def _month_key(value):
    """Normalize a date or 'YYYY-MM-01' string to 'YYYY-MM-01'."""
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d")
    return str(value)[:10]


def _month_label(ym_key):
    """Convert 'YYYY-MM-01' to 'Jan 2026'."""
    return datetime.strptime(ym_key, "%Y-%m-%d").strftime("%b %Y")


def get_member_counts():
    """Return total and active member counts."""
    row = query_one(
        """
        SELECT
            COUNT(*) AS total_members,
            COALESCE(SUM(CASE WHEN status = 'ACTIVE' THEN 1 ELSE 0 END), 0) AS active_members
        FROM members
        """
    )
    return {
        "total_members": int(row["total_members"]) if row else 0,
        "active_members": int(row["active_members"]) if row else 0,
    }


def get_chart_datasets():
    """Build monthly collection, expense by category, and balance trend datasets."""
    contrib_rows = query_all(
        "SELECT for_month, amount_collected FROM v_monthly_collection ORDER BY for_month ASC"
    )
    fine_rows = query_all(
        "SELECT for_month, fines_collected FROM v_monthly_fines ORDER BY for_month ASC"
    )
    exp_month_rows = query_all(
        "SELECT expense_month, total_spent FROM v_monthly_expenses ORDER BY expense_month ASC"
    )
    exp_cat_rows = query_all(
        "SELECT category_name, total_spent FROM v_expense_by_category ORDER BY total_spent DESC, category_name ASC"
    )
    ext_rows = query_all(
        """
        SELECT DATE_FORMAT(donation_date, '%%Y-%%m-01') AS d_month, SUM(amount) AS total_ext
        FROM external_donations
        WHERE status = 'VERIFIED'
        GROUP BY DATE_FORMAT(donation_date, '%%Y-%%m-01')
        ORDER BY d_month ASC
        """
    )
    inc_rows = query_all(
        """
        SELECT DATE_FORMAT(payment_date, '%%Y-%%m-01') AS i_month, SUM(amount) AS total_inc
        FROM income_records
        WHERE status = 'ACTIVE' AND external_donation_id IS NULL
        GROUP BY DATE_FORMAT(payment_date, '%%Y-%%m-01')
        ORDER BY i_month ASC
        """
    )

    contrib_map = {_month_key(r["for_month"]): float(r["amount_collected"]) for r in contrib_rows}
    fine_map = {_month_key(r["for_month"]): float(r["fines_collected"]) for r in fine_rows}
    exp_map = {_month_key(r["expense_month"]): float(r["total_spent"]) for r in exp_month_rows}
    ext_map = {_month_key(r["d_month"]): float(r["total_ext"]) for r in ext_rows}
    inc_map = {_month_key(r["i_month"]): float(r["total_inc"]) for r in inc_rows}

    all_months = sorted(
        set(contrib_map.keys()) | set(fine_map.keys()) | set(exp_map.keys()) | set(ext_map.keys()) | set(inc_map.keys())
    )

    month_labels = []
    monthly_contributions = []
    monthly_fines = []
    monthly_expenses = []
    balance_trend = []
    running_balance = 0.0

    for mkey in all_months:
        c_val = contrib_map.get(mkey, 0.0)
        f_val = fine_map.get(mkey, 0.0)
        d_val = ext_map.get(mkey, 0.0)
        i_val = inc_map.get(mkey, 0.0)
        e_val = exp_map.get(mkey, 0.0)
        running_balance += c_val + f_val + d_val + i_val - e_val

        month_labels.append(_month_label(mkey))
        monthly_contributions.append(round(c_val + d_val + i_val, 2))
        monthly_fines.append(round(f_val, 2))
        monthly_expenses.append(round(e_val, 2))
        balance_trend.append(round(running_balance, 2))

    cat_labels = [r["category_name"] for r in exp_cat_rows if float(r["total_spent"]) > 0]
    cat_amounts = [round(float(r["total_spent"]), 2) for r in exp_cat_rows if float(r["total_spent"]) > 0]

    return {
        "month_labels": month_labels,
        "monthly_contributions": monthly_contributions,
        "monthly_fines": monthly_fines,
        "monthly_expenses": monthly_expenses,
        "balance_trend": balance_trend,
        "category_labels": cat_labels,
        "category_amounts": cat_amounts,
    }


def get_dashboard_data(role, member_id):
    """Assemble role-appropriate summary KPIs, charts, and recent activity."""
    summary = get_financial_summary()
    counts = get_member_counts()
    monthly_rate = get_decimal_setting("monthly_contribution")
    charts = get_chart_datasets()

    community_dues = get_all_pending_dues()
    is_admin = role == "ADMIN"

    if is_admin:
        recent_transactions = list_contributions_filtered(limit=6)
        my_dues = None
    else:
        recent_transactions = list_contributions_filtered(member_id=member_id, limit=6)
        member_row = get_member_by_id(member_id)
        my_dues = get_member_pending_dues(member_row)

    recent_expenses = list_expenses_filtered(limit=6)
    announcements = query_all(
        """
        SELECT announcement_id, title, body, created_at
        FROM announcements
        WHERE is_active = TRUE
        ORDER BY created_at DESC
        LIMIT 3
        """
    )

    return {
        "is_admin": is_admin,
        "counts": counts,
        "monthly_rate": monthly_rate,
        "summary": summary,
        "community_pending_amount": community_dues["total_pending_amount"],
        "community_pending_months": community_dues["total_pending_months"],
        "my_dues": my_dues,
        "charts": charts,
        "recent_transactions": recent_transactions,
        "recent_expenses": recent_expenses,
        "announcements": announcements,
    }
