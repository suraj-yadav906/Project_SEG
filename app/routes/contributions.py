"""Contributions, fines, pending dues, reversals, and receipt routes."""

from datetime import date
from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for
from flask_babel import gettext as _

from app.services.auth_service import admin_required, login_required
from app.services.claim_service import (
    approve_payment_claim,
    build_upi_payment_uri,
    list_claims,
    reject_payment_claim,
    submit_batch_payment_claim,
    submit_payment_claim,
)
from app.services.finance_service import (
    get_all_pending_dues,
    get_contribution_receipt,
    get_financial_summary,
    get_member_pending_dues,
    get_payment_transaction_detail,
    list_contributions_filtered,
    list_payment_transactions,
    record_contribution,
    record_multi_member_contribution,
    reverse_contribution,
    reverse_payment_transaction,
)
from app.services.member_service import get_member_by_id, list_active_members_brief
from app.services.settings_service import get_all_settings

contributions_bp = Blueprint("contributions", __name__, url_prefix="/contributions")


@contributions_bp.route("/")
@login_required
def index():
    """
    ADMIN: view all contributions with filters and quick action to record payments.
    MEMBER: view ONLY their own contribution history and pending dues.
    """
    role = session.get("role")
    summary = get_financial_summary()

    if role == "ADMIN":
        month_str = request.args.get("month", "").strip()
        status = request.args.get("status", "").strip().upper()
        historical = request.args.get("historical", "").strip()
        q = request.args.get("q", "").strip()
        rows = list_contributions_filtered(
            month_str=month_str, status=status, q=q, historical=historical, limit=150
        )
        return render_template(
            "contributions/index.html",
            is_admin=True,
            contributions=rows,
            summary=summary,
            month_str=month_str,
            status=status,
            historical=historical,
            q=q,
            my_dues=None,
        )

    my_member = get_member_by_id(session["member_id"])
    my_dues = get_member_pending_dues(my_member)
    rows = list_contributions_filtered(member_id=session["member_id"], limit=200)
    return render_template(
        "contributions/index.html",
        is_admin=False,
        contributions=rows,
        summary=summary,
        month_str="",
        status="",
        q="",
        my_dues=my_dues,
    )


@contributions_bp.route("/record", methods=["GET", "POST"])
@admin_required
def record_payment():
    """Admin form to record a monthly contribution with automatic fine calculation."""
    settings = get_all_settings()
    members = list_active_members_brief()

    default_month = request.args.get("month", date.today().strftime("%Y-%m"))
    default_member = request.args.get("member_id", "")

    form_data = {
        "member_id": default_member,
        "for_month": default_month,
        "payment_date": date.today().isoformat(),
        "payment_method": "CASH",
        "reference_id": "",
        "is_historical": False,
        "historical_source": "",
        "remarks": "",
    }

    if request.method == "POST":
        form_data = {
            "member_id": request.form.get("member_id", ""),
            "for_month": request.form.get("for_month", ""),
            "payment_date": request.form.get("payment_date", ""),
            "payment_method": request.form.get("payment_method", "CASH"),
            "reference_id": request.form.get("reference_id", ""),
            "is_historical": bool(request.form.get("is_historical")),
            "historical_source": request.form.get("historical_source", ""),
            "remarks": request.form.get("remarks", ""),
        }
        result, errors = record_contribution(form_data, session["user_id"])
        if errors:
            for err in errors:
                flash(err, "danger")
        else:
            if result["fine_amount"] > 0:
                flash(
                    _(
                        "Recorded ₹%(amt)s + ₹%(fine)s late fine for %(name)s (%(month)s).",
                        amt=result["amount"],
                        fine=result["fine_amount"],
                        name=result["full_name"],
                        month=result["for_month"].strftime("%b %Y"),
                    ),
                    "success",
                )
            else:
                flash(
                    _(
                        "Recorded ₹%(amt)s contribution for %(name)s (%(month)s).",
                        amt=result["amount"],
                        name=result["full_name"],
                        month=result["for_month"].strftime("%b %Y"),
                    ),
                    "success",
                )
            return redirect(
                url_for("contributions.receipt", contribution_id=result["contribution_id"])
            )

    return render_template(
        "contributions/record.html",
        members=members,
        form_data=form_data,
        settings=settings,
    )


@contributions_bp.route("/multi-record", methods=["GET", "POST"])
@admin_required
def multi_record():
    """Admin form to record one payment made on behalf of multiple members (member-wise allocation)."""
    settings = get_all_settings()
    members = list_active_members_brief()
    default_month = date.today().strftime("%Y-%m")

    form_data = {
        "payer_member_id": "",
        "payer_name": "",
        "payer_phone": "",
        "payment_date": date.today().isoformat(),
        "payment_method": "CASH",
        "reference_id": "",
        "is_historical": False,
        "historical_source": "",
        "notes": "",
        "common_month": default_month,
    }
    selected_rows = []

    if request.method == "POST":
        form_data = {
            "payer_member_id": request.form.get("payer_member_id", ""),
            "payer_name": request.form.get("payer_name", ""),
            "payer_phone": request.form.get("payer_phone", ""),
            "payment_date": request.form.get("payment_date", ""),
            "payment_method": request.form.get("payment_method", "CASH"),
            "reference_id": request.form.get("reference_id", ""),
            "is_historical": bool(request.form.get("is_historical")),
            "historical_source": request.form.get("historical_source", ""),
            "notes": request.form.get("notes", ""),
            "common_month": request.form.get("common_month", default_month),
        }
        member_ids = request.form.getlist("alloc_member_id")
        months = request.form.getlist("alloc_for_month")
        items = []
        for idx, mid in enumerate(member_ids):
            if not str(mid).strip():
                continue
            mth = months[idx] if idx < len(months) and months[idx].strip() else form_data["common_month"]
            items.append({"member_id": mid, "for_month": mth})
            selected_rows.append({"member_id": mid, "for_month": mth})

        result, errors = record_multi_member_contribution(form_data, items, session["user_id"])
        if errors:
            for err in errors:
                flash(err, "danger")
        else:
            flash(
                _(
                    "Recorded multi-member payment %(tx)s (₹%(amt)s across %(n)s member(s)).",
                    tx=result["tx_code"],
                    amt=result["total_amount"],
                    n=len(result["allocations"]),
                ),
                "success",
            )
            return redirect(
                url_for("contributions.transaction_detail", transaction_id=result["transaction_id"])
            )

    return render_template(
        "contributions/multi_record.html",
        members=members,
        settings=settings,
        form_data=form_data,
        selected_rows=selected_rows,
    )


@contributions_bp.route("/transactions")
@admin_required
def transactions_list():
    """List multi-member batch payment transactions."""
    rows = list_payment_transactions(limit=150)
    return render_template("contributions/transactions.html", transactions=rows)


@contributions_bp.route("/transactions/<int:transaction_id>")
@login_required
def transaction_detail(transaction_id):
    """View member-wise allocation receipt for a multi-member payment transaction."""
    tx = get_payment_transaction_detail(transaction_id)
    if not tx:
        flash(_("Payment transaction not found."), "danger")
        return redirect(url_for("contributions.index"))
    is_admin = session.get("role") == "ADMIN"
    member_ids_in_tx = {a["member_id"] for a in tx["allocations"]}
    if not is_admin and session.get("member_id") != tx.get("payer_member_id") and session.get("member_id") not in member_ids_in_tx:
        abort(403)
    return render_template("contributions/transaction_detail.html", tx=tx, is_admin=is_admin)


@contributions_bp.route("/transactions/<int:transaction_id>/reverse", methods=["POST"])
@admin_required
def reverse_transaction_view(transaction_id):
    """Reverse an entire multi-member payment transaction with written reason."""
    reason = request.form.get("reason", "")
    err = reverse_payment_transaction(transaction_id, reason, session["user_id"])
    flash(err or _("Multi-member payment transaction reversed."), "danger" if err else "success")
    return redirect(url_for("contributions.transaction_detail", transaction_id=transaction_id))


@contributions_bp.route("/pending-dues")
@login_required
def pending_dues():
    """
    ADMIN: see pending dues across all active members.
    MEMBER: see ONLY their own pending dues.
    """
    if session.get("role") == "ADMIN":
        q = request.args.get("q", "").strip()
        ward = request.args.get("ward", "").strip()
        dues_data = get_all_pending_dues(q=q, ward=ward)
        return render_template(
            "contributions/pending_dues.html",
            is_admin=True,
            dues_rows=dues_data["rows"],
            total_pending_months=dues_data["total_pending_months"],
            total_pending_amount=dues_data["total_pending_amount"],
            q=q,
            ward=ward,
            my_dues=None,
        )

    member = get_member_by_id(session["member_id"])
    my_dues = get_member_pending_dues(member)
    return render_template(
        "contributions/pending_dues.html",
        is_admin=False,
        dues_rows=[],
        total_pending_months=my_dues["pending_count"],
        total_pending_amount=my_dues["pending_amount"],
        q="",
        ward="",
        my_dues=my_dues,
    )


@contributions_bp.route("/member/<int:member_id>")
@login_required
def member_history(member_id):
    """View contribution history & pending dues for one member (self or Admin only)."""
    if session.get("role") != "ADMIN" and session.get("member_id") != member_id:
        abort(403)

    member = get_member_by_id(member_id)
    if not member:
        flash(_("Member not found."), "danger")
        return redirect(url_for("contributions.index"))

    dues = get_member_pending_dues(member)
    history = list_contributions_filtered(member_id=member_id, limit=300)
    return render_template(
        "contributions/member_history.html",
        member=member,
        dues=dues,
        history=history,
    )


@contributions_bp.route("/<int:contribution_id>/reverse", methods=["POST"])
@admin_required
def reverse_view(contribution_id):
    """Reverse a mistaken contribution with a written reason in one atomic transaction."""
    reason = request.form.get("reason", "")
    err = reverse_contribution(contribution_id, reason, session["user_id"])
    if err:
        flash(err, "danger")
    else:
        flash(_("Contribution reversed. You may now enter the corrected payment if needed."), "success")

    next_url = request.referrer or ""
    if next_url:
        from urllib.parse import urlparse
        parsed = urlparse(next_url)
        if not parsed.netloc or parsed.netloc == request.host:
            target = parsed.path or url_for("contributions.index")
            if parsed.query:
                target = f"{target}?{parsed.query}"
            return redirect(target)
    return redirect(url_for("contributions.index"))


@contributions_bp.route("/<int:contribution_id>/receipt")
@login_required
def receipt(contribution_id):
    """Printable receipt for a contribution (Admin or the owning member only)."""
    row = get_contribution_receipt(contribution_id)
    if not row:
        flash(_("Receipt not found."), "danger")
        return redirect(url_for("contributions.index"))

    if session.get("role") != "ADMIN" and session.get("member_id") != row["member_id"]:
        abort(403)

    return render_template("contributions/receipt.html", receipt=row)


@contributions_bp.route("/pay", methods=["GET", "POST"])
@login_required
def pay_upi():
    """Member (and Admin) page with dynamic UPI QR code + single or multi-member payment claim submission."""
    settings = get_all_settings()
    member = get_member_by_id(session["member_id"])
    dues = get_member_pending_dues(member)
    active_members = list_active_members_brief()

    default_month = request.args.get("month", "").strip()
    if not default_month:
        if dues["pending_months"]:
            default_month = dues["pending_months"][0].strftime("%Y-%m")
        else:
            default_month = date.today().strftime("%Y-%m")

    form_data = {
        "for_month": default_month,
        "payment_date": date.today().isoformat(),
        "payment_method": "UPI",
        "reference_id": "",
        "notes": "",
        "pay_mode": "single",
    }

    if request.method == "POST":
        pay_mode = request.form.get("pay_mode", "single").strip()
        form_data = {
            "for_month": request.form.get("for_month", ""),
            "payment_date": request.form.get("payment_date", ""),
            "payment_method": request.form.get("payment_method", "UPI"),
            "reference_id": request.form.get("reference_id", ""),
            "notes": request.form.get("notes", ""),
            "pay_mode": pay_mode,
        }
        if pay_mode == "multi":
            extra_member_ids = request.form.getlist("batch_member_ids")
            items = [{"member_id": mid, "for_month": form_data["for_month"]} for mid in extra_member_ids if str(mid).strip()]
            claim, errors = submit_batch_payment_claim(
                session["member_id"], form_data, items, session["user_id"]
            )
            if errors:
                for err in errors:
                    flash(err, "danger")
            else:
                flash(
                    _(
                        "Multi-member payment proof submitted for %(cnt)s member(s) (%(month)s). An SEG Admin will verify and allocate it soon.",
                        cnt=claim["member_count"],
                        month=claim["for_month"].strftime("%b %Y"),
                    ),
                    "success",
                )
                return redirect(url_for("contributions.pay_upi"))
        else:
            claim, errors = submit_payment_claim(
                session["member_id"], form_data, session["user_id"]
            )
            if errors:
                for err in errors:
                    flash(err, "danger")
            else:
                flash(
                    _(
                        "Payment proof submitted for %(month)s. An SEG Admin will verify and approve it soon.",
                        month=claim["for_month"].strftime("%b %Y"),
                    ),
                    "success",
                )
                return redirect(url_for("contributions.pay_upi"))

    my_claims = list_claims(member_id=session["member_id"], status="", limit=50)
    initial_note = f"{member['member_code']} {default_month}"
    initial_upi_uri = build_upi_payment_uri(
        settings.get("upi_vpa", ""),
        settings.get("upi_payee_name", ""),
        settings.get("monthly_contribution", "50"),
        initial_note,
    )

    return render_template(
        "contributions/pay_upi.html",
        member=member,
        dues=dues,
        active_members=active_members,
        settings=settings,
        form_data=form_data,
        my_claims=my_claims,
        initial_upi_uri=initial_upi_uri,
    )


@contributions_bp.route("/claims")
@admin_required
def claims_queue():
    """Admin verification queue for member-submitted UPI / Bank payment claims."""
    status = request.args.get("status", "PENDING").strip().upper()
    if status not in ("PENDING", "APPROVED", "REJECTED", "ALL"):
        status = "PENDING"
    query_status = "" if status == "ALL" else status
    claims = list_claims(status=query_status, limit=200)
    return render_template(
        "contributions/claims.html",
        claims=claims,
        status=status,
    )


@contributions_bp.route("/claims/<int:claim_id>/approve", methods=["POST"])
@admin_required
def approve_claim_view(claim_id):
    """1-click Admin approval: records contribution + fine and marks claim APPROVED."""
    result, err = approve_payment_claim(claim_id, session["user_id"])
    if err:
        flash(err, "danger")
        return redirect(url_for("contributions.claims_queue"))

    flash(
        _(
            "Approved claim for %(name)s (%(code)s) — %(month)s recorded cleanly.",
            name=result["full_name"],
            code=result["member_code"],
            month=result["for_month"].strftime("%b %Y"),
        ),
        "success",
    )
    return redirect(url_for("contributions.claims_queue"))


@contributions_bp.route("/claims/<int:claim_id>/reject", methods=["POST"])
@admin_required
def reject_claim_view(claim_id):
    """Reject a pending payment claim with a written explanation."""
    reason = request.form.get("reason", "")
    err = reject_payment_claim(claim_id, reason, session["user_id"])
    if err:
        flash(err, "danger")
    else:
        flash(_("Payment claim rejected with note."), "info")
    return redirect(url_for("contributions.claims_queue"))
