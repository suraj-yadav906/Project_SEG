"""Admin-only member management routes."""

from datetime import date
from flask import Blueprint, Response, flash, redirect, render_template, request, session, url_for
from flask_babel import gettext as _

from app.services.auth_service import admin_required
from app.services.member_service import (
    approve_member_registration,
    bulk_generate_member_accounts,
    create_member,
    get_member_by_id,
    import_members_from_csv,
    list_members_paginated,
    list_registration_requests,
    preview_next_member_code,
    reject_member_registration,
    toggle_member_status,
    update_member,
)
from app.services.report_service import build_csv_bytes

members_bp = Blueprint("members", __name__, url_prefix="/members")


@members_bp.route("/")
@admin_required
def list_members():
    """Search, filter, sort, and paginate members (Admin only)."""
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "").strip().upper()
    ward = request.args.get("ward", "").strip()
    sort = request.args.get("sort", "code_asc").strip()
    try:
        page = int(request.args.get("page", "1"))
    except ValueError:
        page = 1

    data = list_members_paginated(q=q, status=status, ward=ward, sort=sort, page=page, per_page=15)
    new_member_creds = session.pop("new_member_creds", None)

    return render_template(
        "members/list.html",
        members=data["rows"],
        total=data["total"],
        page=data["page"],
        total_pages=data["total_pages"],
        wards=data["wards"],
        q=q,
        status=status,
        ward=ward,
        sort=sort,
        new_member_creds=new_member_creds,
    )


@members_bp.route("/new", methods=["GET", "POST"])
@admin_required
def create_member_view():
    """Register a new SEG member and auto-generate Member ID + temporary password."""
    form_data = {
        "full_name": "",
        "fathers_name": "",
        "phone": "",
        "area_or_ward": "",
        "address": "",
        "registration_date": date.today().isoformat(),
        "role": "MEMBER",
    }

    if request.method == "POST":
        form_data = {
            "full_name": request.form.get("full_name", ""),
            "fathers_name": request.form.get("fathers_name", ""),
            "phone": request.form.get("phone", ""),
            "area_or_ward": request.form.get("area_or_ward", ""),
            "address": request.form.get("address", ""),
            "registration_date": request.form.get("registration_date", ""),
            "role": request.form.get("role", "MEMBER"),
        }
        created, errors = create_member(form_data, session["user_id"])
        if errors:
            for err in errors:
                flash(err, "danger")
        else:
            session["new_member_creds"] = created
            flash(
                _("Member %(code)s registered successfully.", code=created["member_code"]),
                "success",
            )
            return redirect(url_for("members.list_members"))

    return render_template(
        "members/form.html",
        mode="create",
        next_code=preview_next_member_code(),
        form_data=form_data,
        member=None,
    )


@members_bp.route("/<int:member_id>/edit", methods=["GET", "POST"])
@admin_required
def edit_member_view(member_id):
    """Edit an existing member's details."""
    member = get_member_by_id(member_id)
    if not member:
        flash(_("Member not found."), "danger")
        return redirect(url_for("members.list_members"))

    form_data = {
        "full_name": member["full_name"],
        "fathers_name": member["fathers_name"],
        "phone": member["phone"] or "",
        "area_or_ward": member["area_or_ward"] or "",
        "address": member.get("address") or "",
        "registration_date": str(member["registration_date"]),
        "role": member.get("role") or "MEMBER",
    }

    if request.method == "POST":
        form_data = {
            "full_name": request.form.get("full_name", ""),
            "fathers_name": request.form.get("fathers_name", ""),
            "phone": request.form.get("phone", ""),
            "area_or_ward": request.form.get("area_or_ward", ""),
            "address": request.form.get("address", ""),
            "registration_date": request.form.get("registration_date", ""),
            "role": member.get("role") or "MEMBER",
        }
        errors = update_member(member_id, form_data, session["user_id"])
        if errors:
            for err in errors:
                flash(err, "danger")
        else:
            flash(_("Member %(code)s updated.", code=member["member_code"]), "success")
            return redirect(url_for("members.list_members"))

    return render_template(
        "members/form.html",
        mode="edit",
        next_code=member["member_code"],
        form_data=form_data,
        member=member,
    )


@members_bp.route("/<int:member_id>/toggle-status", methods=["POST"])
@admin_required
def toggle_status_view(member_id):
    """Mark a member INACTIVE or ACTIVE (never delete)."""
    new_status, err = toggle_member_status(member_id, session["user_id"])
    if err:
        flash(err, "danger")
    else:
        flash(_("Member status changed to %(status)s.", status=new_status), "success")
    return redirect(url_for("members.list_members"))


@members_bp.route("/import", methods=["GET", "POST"])
@admin_required
def import_members_view():
    """Import multiple members from a validated UTF-8 CSV file."""
    created_list = []
    if request.method == "POST":
        uploaded = request.files.get("csv_file")
        if not uploaded or not uploaded.filename:
            flash(_("Please choose a CSV file to upload."), "danger")
            return render_template("members/import.html", created_list=created_list)

        if not uploaded.filename.lower().endswith(".csv"):
            flash(_("Only .csv files are accepted."), "danger")
            return render_template("members/import.html", created_list=created_list)

        file_bytes = uploaded.read()
        created_list, errors = import_members_from_csv(file_bytes, session["user_id"])
        if errors:
            for err in errors[:15]:
                flash(err, "danger")
            if len(errors) > 15:
                flash(_("And %(extra)s more validation error(s). Please fix the CSV and re-upload.", extra=len(errors) - 15), "danger")
        else:
            flash(
                _("Imported %(count)s member(s) successfully.", count=len(created_list)),
                "success",
            )

    return render_template("members/import.html", created_list=created_list)


@members_bp.route("/import-template")
@admin_required
def import_template():
    """Download a sample UTF-8 CSV template for member import."""
    sample_csv = (
        "\ufefffull_name,fathers_name,phone,area_or_ward,registration_date,role\n"
        "Ramesh Mahto,Bhola Mahto,9876543213,Ward 1,2026-01-10,MEMBER\n"
        "सुनीता देवी,रामप्रसाद महतो,9876543214,Ward 2,2026-01-10,MEMBER\n"
    )
    return Response(
        sample_csv,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=seg_members_template.csv"},
    )


@members_bp.route("/registrations")
@admin_required
def registrations_queue():
    """Admin queue for approving or rejecting public member self-registration requests."""
    status = request.args.get("status", "PENDING").strip().upper()
    if status not in ("PENDING", "APPROVED", "REJECTED", "ALL"):
        status = "PENDING"
    rows = list_registration_requests(status="" if status == "ALL" else status)
    approved_creds = session.pop("approved_reg_creds", None)
    return render_template(
        "members/registrations.html",
        registrations=rows,
        status=status,
        approved_creds=approved_creds,
    )


@members_bp.route("/registrations/<int:registration_id>/approve", methods=["POST"])
@admin_required
def approve_registration_view(registration_id):
    """Approve a self-registered member request and generate their Member ID + temporary password."""
    res, err = approve_member_registration(registration_id, session["user_id"])
    if err:
        flash(err, "danger")
    else:
        session["approved_reg_creds"] = res
        flash(
            _("Approved %(name)s! Assigned Member ID: %(code)s.", name=res["full_name"], code=res["member_code"]),
            "success",
        )
    return redirect(url_for("members.registrations_queue"))


@members_bp.route("/registrations/<int:registration_id>/reject", methods=["POST"])
@admin_required
def reject_registration_view(registration_id):
    """Reject a self-registration request with a written note."""
    reason = request.form.get("reason", "")
    err = reject_member_registration(registration_id, reason, session["user_id"])
    flash(err or _("Registration request rejected."), "danger" if err else "info")
    return redirect(url_for("members.registrations_queue"))


@members_bp.route("/bulk-generate", methods=["GET", "POST"])
@admin_required
def bulk_generate_view():
    """Pre-generate 50 / 60 / N unique Member IDs + temporary passwords for initial member onboarding."""
    generated = session.get("last_bulk_generated") or []
    if request.method == "POST":
        count = request.form.get("count", "60")
        ward = request.form.get("default_ward", "")
        note = request.form.get("assigned_note", "")
        created, errors = bulk_generate_member_accounts(
            count, session["user_id"], default_ward=ward, assigned_note=note
        )
        if errors:
            for err in errors:
                flash(err, "danger")
        else:
            session["last_bulk_generated"] = created
            generated = created
            flash(
                _(
                    "Generated %(n)s Member IDs (%(first)s to %(last)s) with unique temporary passwords.",
                    n=len(created),
                    first=created[0]["member_code"],
                    last=created[-1]["member_code"],
                ),
                "success",
            )

    return render_template(
        "members/bulk_generate.html",
        next_code=preview_next_member_code(),
        generated=generated,
    )


@members_bp.route("/bulk-generate/download.csv")
@admin_required
def bulk_generate_csv():
    """Download the just-generated one-time credential distribution sheet as UTF-8 CSV."""
    generated = session.get("last_bulk_generated") or []
    if not generated:
        flash(_("No recently generated credential batch found in this session."), "warning")
        return redirect(url_for("members.bulk_generate_view"))

    data = build_csv_bytes(
        ["Member ID", "Temporary Password", "Role", "Default Ward", "First Login Instructions"],
        [
            [
                g["member_code"],
                g["temp_password"],
                g["role"],
                g["ward"],
                "Sign in at /auth/login, change password immediately, and verify your profile.",
            ]
            for g in generated
        ],
    )
    return Response(
        data,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=seg_initial_credentials.csv"},
    )
