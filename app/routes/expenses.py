"""Expense register, recording, categories, receipt downloads, and reversals."""

from datetime import date
import os
from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from flask_babel import gettext as _

from app.services.auth_service import admin_required, login_required
from app.services.expense_service import (
    create_category,
    get_expense_by_id,
    list_admin_approvers,
    list_categories,
    list_expenses_filtered,
    preview_next_expense_serial,
    record_expense,
    reverse_expense,
    toggle_category_status,
)
from app.services.finance_service import get_financial_summary
from app.services.settings_service import get_decimal_setting

expenses_bp = Blueprint("expenses", __name__, url_prefix="/expenses")


@expenses_bp.route("/")
@login_required
def index():
    """Community expense register visible to all logged-in members for full transparency."""
    cat_raw = request.args.get("category_id", "").strip()
    try:
        category_id = int(cat_raw) if cat_raw else None
    except ValueError:
        category_id = None
    status = request.args.get("status", "").strip().upper()
    month_str = request.args.get("month", "").strip()
    historical = request.args.get("historical", "").strip()
    q = request.args.get("q", "").strip()

    rows = list_expenses_filtered(
        category_id=category_id,
        status=status,
        q=q,
        month_str=month_str,
        historical=historical,
        limit=150,
    )
    categories = list_categories(active_only=False)
    summary = get_financial_summary()

    return render_template(
        "expenses/index.html",
        expenses=rows,
        categories=categories,
        summary=summary,
        category_id=category_id,
        status=status,
        month_str=month_str,
        historical=historical,
        q=q,
        is_admin=(session.get("role") == "ADMIN"),
    )


@expenses_bp.route("/record", methods=["GET", "POST"])
@admin_required
def record_view():
    """Admin-only form to record a community expense with optional receipt upload."""
    categories = list_categories(active_only=True)
    approvers = list_admin_approvers()
    summary = get_financial_summary()
    threshold = get_decimal_setting("large_expense_threshold")

    default_approver = str(session["user_id"])
    for a in approvers:
        if a["user_id"] != session["user_id"]:
            default_approver = str(a["user_id"])
            break

    form_data = {
        "description": "",
        "amount": "",
        "expense_date": date.today().isoformat(),
        "category_id": "",
        "beneficiary_name": "",
        "beneficiary_category": "",
        "approved_by": default_approver,
        "receipt_ref": "",
        "notes": "",
        "is_historical": False,
        "historical_source": "",
        "acknowledge_self_approval": False,
    }
    needs_warning = False

    if request.method == "POST":
        form_data = {
            "description": request.form.get("description", ""),
            "amount": request.form.get("amount", ""),
            "expense_date": request.form.get("expense_date", ""),
            "category_id": request.form.get("category_id", ""),
            "beneficiary_name": request.form.get("beneficiary_name", ""),
            "beneficiary_category": request.form.get("beneficiary_category", ""),
            "approved_by": request.form.get("approved_by", ""),
            "receipt_ref": request.form.get("receipt_ref", ""),
            "notes": request.form.get("notes", ""),
            "is_historical": bool(request.form.get("is_historical")),
            "historical_source": request.form.get("historical_source", ""),
            "acknowledge_self_approval": bool(request.form.get("acknowledge_self_approval")),
        }
        receipt_file = request.files.get("receipt_file")
        result, errors, needs_warning = record_expense(
            data=form_data,
            file_storage=receipt_file,
            recorded_by_user_id=session["user_id"],
            upload_folder=current_app.config["UPLOAD_FOLDER"],
            allowed_exts=current_app.config["ALLOWED_RECEIPT_EXTENSIONS"],
        )
        if needs_warning:
            flash(
                _(
                    "Warning: Expenses of ₹%(thr)s or more require a second Admin's approval unless you acknowledge self-approval below.",
                    thr=threshold,
                ),
                "warning",
            )
        elif errors:
            for err in errors:
                flash(err, "danger")
        else:
            flash(
                _("Expense %(serial)s (₹%(amt)s) recorded successfully.", serial=result["serial_no"], amt=result["amount"]),
                "success",
            )
            return redirect(url_for("expenses.index"))

    return render_template(
        "expenses/record.html",
        categories=categories,
        approvers=approvers,
        summary=summary,
        threshold=threshold,
        next_serial=preview_next_expense_serial(),
        form_data=form_data,
        needs_warning=needs_warning,
    )


@expenses_bp.route("/<int:expense_id>/reverse", methods=["POST"])
@admin_required
def reverse_view(expense_id):
    """Reverse an active expense atomically with a written reason."""
    reason = request.form.get("reason", "")
    err = reverse_expense(expense_id, reason, session["user_id"])
    if err:
        flash(err, "danger")
    else:
        flash(_("Expense reversed successfully."), "success")
    return redirect(url_for("expenses.index"))


@expenses_bp.route("/<int:expense_id>/receipt-file")
@login_required
def download_receipt_file(expense_id):
    """Serve an uploaded receipt safely from outside the web root."""
    expense = get_expense_by_id(expense_id)
    if not expense or not expense.get("receipt_file"):
        abort(404)

    safe_name = os.path.basename(expense["receipt_file"])
    full_path = os.path.join(current_app.config["UPLOAD_FOLDER"], safe_name)
    if not os.path.isfile(full_path):
        abort(404)

    return send_from_directory(
        current_app.config["UPLOAD_FOLDER"],
        safe_name,
        as_attachment=False,
    )


@expenses_bp.route("/categories", methods=["GET", "POST"])
@admin_required
def categories_view():
    """Admin page to view, add, and toggle expense categories."""
    if request.method == "POST":
        err = create_category(request.form.get("name", ""), session["user_id"])
        if err:
            flash(err, "danger")
        else:
            flash(_("Expense category added."), "success")
        return redirect(url_for("expenses.categories_view"))

    categories = list_categories(active_only=False)
    return render_template("expenses/categories.html", categories=categories)


@expenses_bp.route("/categories/<int:category_id>/toggle", methods=["POST"])
@admin_required
def toggle_category_view(category_id):
    """Activate or deactivate an expense category."""
    err = toggle_category_status(category_id, session["user_id"])
    if err:
        flash(err, "danger")
    else:
        flash(_("Category status updated."), "success")
    return redirect(url_for("expenses.categories_view"))
