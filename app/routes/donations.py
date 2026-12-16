"""Admin routes for External Non-Member Donations & General Income Management."""

from datetime import date
from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_babel import gettext as _
from werkzeug.security import check_password_hash

from app.db import get_client_ip, get_db, query_one
from app.services.auth_service import admin_required
from app.services.donation_service import (
    DONOR_TYPES,
    INCOME_CATEGORIES,
    list_external_donations,
    list_income_records,
    record_income,
    reject_external_donation,
    reverse_external_donation,
    reverse_income_record,
    submit_external_donation,
    verify_external_donation,
)
from app.services.finance_service import (
    get_financial_summary,
    record_historical_member_months,
)
from app.services.member_service import list_active_members_brief
from app.services.reset_service import reset_financial_tables

donations_bp = Blueprint("donations", __name__, url_prefix="/finance")


@donations_bp.route("/external-donations", methods=["GET", "POST"])
@admin_required
def external_donations():
    """Admin dashboard to view, record, verify, reject, or reverse external donations separately."""
    form_data = {
        "donor_name": "",
        "donor_type": "INDIVIDUAL",
        "organization_name": "",
        "phone": "",
        "email": "",
        "address": "",
        "amount": "",
        "donation_date": date.today().isoformat(),
        "purpose": "",
        "payment_method": "CASH",
        "reference_id": "",
        "is_historical": False,
        "historical_source": "",
        "remarks": "",
    }

    if request.method == "POST":
        form_data = {k: request.form.get(k, "") for k in form_data}
        form_data["is_historical"] = bool(request.form.get("is_historical"))
        res, errors = submit_external_donation(
            form_data, recorded_by_user_id=session["user_id"], default_status="VERIFIED"
        )
        if errors:
            for err in errors:
                flash(err, "danger")
        else:
            flash(
                _("External donation %(rcpt)s (₹%(amt)s) recorded.", rcpt=res["receipt_no"], amt=res["amount"]),
                "success",
            )
            return redirect(url_for("donations.external_donations"))

    status_filter = request.args.get("status", "").strip().upper()
    donor_type_filter = request.args.get("donor_type", "").strip().upper()
    historical = request.args.get("historical", "").strip()
    q = request.args.get("q", "").strip()

    rows = list_external_donations(
        status=status_filter,
        donor_type=donor_type_filter,
        q=q,
        historical=historical,
    )
    summary = get_financial_summary()
    return render_template(
        "finance/external_donations.html",
        donations=rows,
        donor_types=DONOR_TYPES,
        form_data=form_data,
        status_filter=status_filter,
        donor_type_filter=donor_type_filter,
        historical=historical,
        q=q,
        summary=summary,
    )


@donations_bp.route("/external-donations/<int:donation_id>/verify", methods=["POST"])
@admin_required
def verify_donation_view(donation_id):
    """Verify a pending public external donation."""
    err = verify_external_donation(donation_id, session["user_id"])
    flash(err or _("External donation verified and added to balance."), "danger" if err else "success")
    return redirect(url_for("donations.external_donations"))


@donations_bp.route("/external-donations/<int:donation_id>/reject", methods=["POST"])
@admin_required
def reject_donation_view(donation_id):
    """Reject a pending external donation with reason."""
    reason = request.form.get("reason", "")
    err = reject_external_donation(donation_id, reason, session["user_id"])
    flash(err or _("External donation rejected."), "danger" if err else "info")
    return redirect(url_for("donations.external_donations"))


@donations_bp.route("/external-donations/<int:donation_id>/reverse", methods=["POST"])
@admin_required
def reverse_donation_view(donation_id):
    """Reverse a verified external donation with audit trail."""
    reason = request.form.get("reason", "")
    err = reverse_external_donation(donation_id, reason, session["user_id"])
    flash(err or _("External donation reversed."), "danger" if err else "success")
    return redirect(url_for("donations.external_donations"))


@donations_bp.route("/income", methods=["GET", "POST"])
@admin_required
def income_records():
    """Admin ledger for Individual Donations, Special Contributions, and Other Income."""
    form_data = {
        "category": "SPECIAL_CONTRIBUTION",
        "contributor_name": "",
        "member_id": "",
        "amount": "",
        "payment_date": date.today().isoformat(),
        "payment_method": "CASH",
        "reference_id": "",
        "is_historical": False,
        "historical_source": "",
        "remarks": "",
    }
    if request.method == "POST":
        form_data = {k: request.form.get(k, "") for k in form_data}
        form_data["is_historical"] = bool(request.form.get("is_historical"))
        res, errors = record_income(form_data, session["user_id"])
        if errors:
            for err in errors:
                flash(err, "danger")
        else:
            flash(_("Income record %(tx)s (₹%(amt)s) saved.", tx=res["tx_no"], amt=res["amount"]), "success")
            return redirect(url_for("donations.income_records"))

    category_filter = request.args.get("category", "").strip().upper()
    status_filter = request.args.get("status", "").strip().upper()
    historical = request.args.get("historical", "").strip()
    q = request.args.get("q", "").strip()

    rows = list_income_records(
        category=category_filter,
        status=status_filter,
        q=q,
        historical=historical,
    )
    members = list_active_members_brief()
    summary = get_financial_summary()
    return render_template(
        "finance/income_records.html",
        records=rows,
        categories=[c for c in INCOME_CATEGORIES if c[0] != "EXTERNAL_DONATION"],
        members=members,
        form_data=form_data,
        category_filter=category_filter,
        status_filter=status_filter,
        historical=historical,
        q=q,
        summary=summary,
    )


@donations_bp.route("/income/<int:income_id>/reverse", methods=["POST"])
@admin_required
def reverse_income_view(income_id):
    """Reverse an active income record with written reason."""
    reason = request.form.get("reason", "")
    err = reverse_income_record(income_id, reason, session["user_id"])
    flash(err or _("Income record reversed."), "danger" if err else "success")
    return redirect(url_for("donations.income_records"))


@donations_bp.route("/historical-funds", methods=["GET", "POST"])
@admin_required
def historical_funds():
    """Dedicated Admin console to add verified money collection from October 2022 onwards."""
    members = list_active_members_brief()
    summary = get_financial_summary()

    lump_form = {
        "fund_type": "SPECIAL_CONTRIBUTION",
        "contributor_name": "SEG Oct 2022+ Collection",
        "amount": "",
        "payment_date": "2022-10-01",
        "payment_method": "CASH",
        "reference_id": "",
        "historical_source": "Society Cash Register (Oct 2022 onwards)",
        "remarks": "",
    }
    range_form = {
        "member_id": "",
        "from_month": "2022-10",
        "to_month": date.today().strftime("%Y-%m"),
        "payment_date": date.today().isoformat(),
        "payment_method": "CASH",
        "reference_id": "",
        "historical_source": "Society Register (Oct 2022 onwards)",
    }

    if request.method == "POST":
        action = request.form.get("action", "lump_sum")
        if action == "lump_sum":
            lump_form = {k: request.form.get(k, "") for k in lump_form}
            fund_type = lump_form["fund_type"]
            if fund_type == "EXTERNAL_DONATION":
                res, errors = submit_external_donation(
                    {
                        "donor_name": lump_form["contributor_name"],
                        "donor_type": "WELL_WISHER",
                        "amount": lump_form["amount"],
                        "donation_date": lump_form["payment_date"],
                        "purpose": lump_form["remarks"] or "Historical Oct 2022+ Collection",
                        "payment_method": lump_form["payment_method"],
                        "reference_id": lump_form["reference_id"],
                        "is_historical": True,
                        "historical_source": lump_form["historical_source"],
                        "remarks": lump_form["remarks"],
                    },
                    recorded_by_user_id=session["user_id"],
                    default_status="VERIFIED",
                )
                if errors:
                    for err in errors:
                        flash(err, "danger")
                else:
                    flash(
                        _("Added historical external fund %(rcpt)s (₹%(amt)s).", rcpt=res["receipt_no"], amt=res["amount"]),
                        "success",
                    )
                    return redirect(url_for("donations.historical_funds"))
            else:
                res, errors = record_income(
                    {
                        "category": fund_type,
                        "contributor_name": lump_form["contributor_name"],
                        "amount": lump_form["amount"],
                        "payment_date": lump_form["payment_date"],
                        "payment_method": lump_form["payment_method"],
                        "reference_id": lump_form["reference_id"],
                        "is_historical": True,
                        "historical_source": lump_form["historical_source"],
                        "remarks": lump_form["remarks"],
                    },
                    session["user_id"],
                )
                if errors:
                    for err in errors:
                        flash(err, "danger")
                else:
                    flash(
                        _("Added historical fund %(tx)s (₹%(amt)s) to society balance.", tx=res["tx_no"], amt=res["amount"]),
                        "success",
                    )
                    return redirect(url_for("donations.historical_funds"))

        elif action == "member_range":
            range_form = {k: request.form.get(k, "") for k in range_form}
            res, errors = record_historical_member_months(range_form, session["user_id"])
            if errors:
                for err in errors:
                    flash(err, "danger")
            else:
                flash(
                    _(
                        "Recorded %(m)s historical month(s) (₹%(amt)s) for %(name)s (%(code)s).",
                        m=res["months_recorded"],
                        amt=res["total_amount"],
                        name=res["full_name"],
                        code=res["member_code"],
                    ),
                    "success",
                )
                return redirect(url_for("donations.historical_funds"))

    hist_income = list_income_records(historical="1", status="ACTIVE", limit=50)
    hist_donations = list_external_donations(historical="1", status="VERIFIED", limit=50)
    return render_template(
        "finance/historical_funds.html",
        members=members,
        summary=summary,
        lump_form=lump_form,
        range_form=range_form,
        hist_income=hist_income,
        hist_donations=hist_donations,
    )


@donations_bp.route("/reset-fresh", methods=["POST"])
@admin_required
def reset_fresh():
    """Password-protected Admin reset to clear all financial collections/expenses for an accurate fresh start."""
    confirm_text = (request.form.get("confirm_phrase") or "").strip().upper()
    admin_password = request.form.get("admin_password") or ""

    if confirm_text != "FRESH START":
        flash(_("Please type FRESH START exactly to confirm clearing financial data."), "danger")
        return redirect(url_for("donations.historical_funds"))

    user_row = query_one(
        "SELECT user_id, password_hash FROM users WHERE user_id = %s",
        (session["user_id"],),
    )
    if not user_row or not check_password_hash(user_row["password_hash"], admin_password):
        flash(_("Incorrect Admin password. Financial reset was cancelled."), "danger")
        return redirect(url_for("donations.historical_funds"))

    try:
        conn = get_db()
        reset_financial_tables(conn, acting_user_id=session["user_id"], ip_address=get_client_ip())
        flash(_("All test/old financial collections, donations, and expenses have been cleared. Balance is now ₹0.00."), "success")
    except Exception as exc:
        flash(
            _("Database user lacks trigger/delete privileges for web reset (%(err)s). Run python scripts/reset_financial_data.py --yes with your admin DB credentials.", err=str(exc)),
            "warning",
        )
    return redirect(url_for("donations.historical_funds"))
