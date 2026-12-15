"""Interactive dashboard routes for Admin and Member roles."""

from flask import Blueprint, render_template, session
from app.services.auth_service import login_required
from app.services.dashboard_service import get_dashboard_data

dashboard_bp = Blueprint("dashboard", __name__, url_prefix="/dashboard")


@dashboard_bp.route("/")
@login_required
def index():
    """Render Admin or Member dashboard with financial KPIs and Chart.js charts."""
    data = get_dashboard_data(session.get("role"), session.get("member_id"))
    return render_template("dashboard/index.html", **data)
