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
    """Build monthly collection, expense by category, and balance trend datasets in 2 queries."""
    monthly_rows = query_all(
        """
        SELECT 'contrib' AS kind, for_month AS ym, amount_collected AS amt FROM v_monthly_collection
        UNION ALL
        SELECT 'fine' AS kind, for_month AS ym, fines_collected AS amt FROM v_monthly_fines
        UNION ALL
        SELECT 'expense' AS kind, expense_month AS ym, total_spent AS amt FROM v_monthly_expenses
        UNION ALL
        SELECT 'ext' AS kind, DATE_FORMAT(donation_date, '%%Y-%%m-01') AS ym, SUM(amount) AS amt
        FROM external_donations
        WHERE status = 'VERIFIED'
        GROUP BY DATE_FORMAT(donation_date, '%%Y-%%m-01')
        UNION ALL
        SELECT 'inc' AS kind, DATE_FORMAT(payment_date, '%%Y-%%m-01') AS ym, SUM(amount) AS amt
        FROM income_records
        WHERE status = 'ACTIVE' AND external_donation_id IS NULL
        GROUP BY DATE_FORMAT(payment_date, '%%Y-%%m-01')
        """
    )
    exp_cat_rows = query_all(
        "SELECT category_name, total_spent FROM v_expense_by_category ORDER BY total_spent DESC, category_name ASC"
    )

    contrib_map = {}
    fine_map = {}
    exp_map = {}
    ext_map = {}
    inc_map = {}
    target_maps = {
        "contrib": contrib_map,
        "fine": fine_map,
        "expense": exp_map,
        "ext": ext_map,
        "inc": inc_map,
    }
    for r in monthly_rows:
        mkey = _month_key(r["ym"])
        target_maps[r["kind"]][mkey] = float(r["amt"] or 0)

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
    combined = query_one(
        """
        SELECT
            s.total_contributions,
            s.total_fines,
            s.total_external_donations,
            s.total_other_income,
            s.total_income,
            s.total_expenses,
            s.available_balance,
            (SELECT COUNT(*) FROM members) AS total_members,
            (SELECT COUNT(*) FROM members WHERE status = 'ACTIVE') AS active_members
        FROM v_financial_summary s
        """
    )
    if combined:
        summary = {
            "total_contributions": combined["total_contributions"],
            "total_fines": combined["total_fines"],
            "total_external_donations": combined["total_external_donations"],
            "total_other_income": combined["total_other_income"],
            "total_income": combined["total_income"],
            "total_expenses": combined["total_expenses"],
            "available_balance": combined["available_balance"],
        }
        counts = {
            "total_members": int(combined["total_members"] or 0),
            "active_members": int(combined["active_members"] or 0),
        }
    else:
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
