"""Admin routes for External Non-Member Donations & General Income Management."""

from datetime import date
from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_babel import gettext as _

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
from app.services.finance_service import get_financial_summary
from app.services.member_service import list_active_members_brief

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
