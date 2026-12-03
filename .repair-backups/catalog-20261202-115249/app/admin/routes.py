
from flask import Blueprint, send_file, abort, render_template
from flask_login import login_required, current_user
from app.services.reports import export_requests
from app.models import InventoryItem

admin = Blueprint("admin", __name__)

@admin.get("/inventory")
@login_required
def inventory():
    if current_user.role not in ("admin", "super_admin", "staff"):
        abort(403)
    items = InventoryItem.query.filter_by(is_active=True).order_by(InventoryItem.name).all()
    return render_template("inventory.html", items=items)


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
