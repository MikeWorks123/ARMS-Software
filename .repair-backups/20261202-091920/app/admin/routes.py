
from flask import Blueprint, send_file, abort
from flask_login import login_required, current_user
from app.services.reports import export_requests

admin = Blueprint("admin", __name__)

@admin.route("/reports/export")
@login_required
def export_report():
    if current_user.role not in ("admin", "super_admin"):
        abort(403)

    output = export_requests()

    return send_file(
        output,
        as_attachment=True,
        download_name="requesthub_report.xlsx",
        mimetype=(
            "application/vnd.openxmlformats-officedocument."
            "spreadsheetml.sheet"
        )
    )
