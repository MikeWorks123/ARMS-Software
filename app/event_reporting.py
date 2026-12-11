import csv
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO, StringIO

from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import login_required
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.data_ops import export_file, safe_csv_cell
from app.event_models import EventTemplate, ManagedEvent
from app.event_views import choice_filters, event_query, events, manila_midnight, readiness_label
from app.event_workflow import local_time, manila_now
from app.requests.validation import positive_integer, text_field
from app.services.access import require
from app.services.events import record
from extensions import db


@events.get("/analytics")
@login_required
def analytics():
    require("admin")
    year = request.args.get("year", default=manila_now().year, type=int)
    if not 2001 <= year <= 2099:
        abort(400, description="Choose a year between 2001 and 2099.")
    records = event_query().filter(
        ManagedEvent.starts_at >= manila_midnight(date(year, 1, 1)),
        ManagedEvent.starts_at < manila_midnight(date(year + 1, 1, 1)),
    ).options(selectinload(ManagedEvent.inventory_lines)).all()
    months = Counter(local_time(event.starts_at).month for event in records)
    scale = max(months.values(), default=1)
    month_data = [(date(year, month, 1).strftime("%b"), months[month], 100 * months[month] // scale)
                  for month in range(1, 13)]
    approval_hours = [(local_time(event.approved_at) - local_time(event.created_at)).total_seconds() / 3600
                      for event in records if event.approved_at]
    shortage_events = 0
    requested_items = Counter()
    for event in records:
        current_lines = [line for line in event.inventory_lines if line.active]
        if any(line.wishlist is not None for line in current_lines):
            shortage_events += 1
        requested_items.update((line.description, line.unit or "") for line in current_lines)
    start = date(year, 1, 1).isoformat()
    stop = date(year, 12, 31).isoformat()
    filters = {"from_date": start, "to_date": stop, "department": request.args.get("department")}
    stats = {
        "requests": len(records),
        "approved": sum(event.status in ("Approved", "Closed") for event in records),
        "hours": round(sum(approval_hours) / len(approval_hours), 1) if approval_hours else None,
        "last_minute": sum(local_time(event.starts_at) - local_time(event.created_at) <= timedelta(days=7)
                           for event in records),
        "shortages": shortage_events,
        "approved_budget": sum((event.budget_approved or Decimal("0") for event in records
                                if event.status in ("Approved", "Closed")), Decimal("0")),
        "actual": sum((event.actual_cost or Decimal("0") for event in records), Decimal("0")),
    }
    departments, _ = choice_filters()
    return render_template("event_analytics.html", year=year, months=month_data, stats=stats, filters=filters,
                           top_items=requested_items.most_common(8), departments=departments, can_manage=True)


@events.get("/export")
@login_required
def export():
    require("admin")
    rows = event_query().order_by(ManagedEvent.starts_at, ManagedEvent.id).all()
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(("Reference", "Event", "Venue", "Start (Manila)", "End (Manila)", "Department",
                     "Admin coordinator", "Status", "Resource readiness", "Estimated (PHP)",
                     "Approved (PHP)", "Actual (PHP)"))
    for event in rows:
        values = (event.reference_no, event.name, event.venue,
                  local_time(event.starts_at).isoformat(), local_time(event.ends_at).isoformat(),
                  event.department.name, event.assignee.name if event.assignee else "", event.status,
                  readiness_label(event), event.budget_estimate, event.budget_approved, event.actual_cost)
        writer.writerow([safe_csv_cell(value) for value in values])
    return export_file(BytesIO(output.getvalue().encode("utf-8-sig")), "requesthub-events.csv", "text/csv")


@events.route("/templates", methods=["GET", "POST"])
@login_required
def templates():
    require("admin")
    if request.method == "POST":
        try:
            action = request.form.get("action")
            if action == "set-status":
                key = positive_integer(request.form.get("template_id"), "template")
                entry = EventTemplate.query.filter_by(id=key).with_for_update().first_or_404()
                state = request.form.get("active")
                if state not in ("0", "1"):
                    raise ValueError("Select a template status.")
                entry.active = state == "1"
                activity = "EVENT_TEMPLATE_STATUS_CHANGED"
            elif action == "create":
                name = text_field(request.form.get("name"), "a template name", 100)
                purpose = text_field(request.form.get("purpose"), "a default purpose", 1000, required=False)
                venue = text_field(request.form.get("venue"), "a preferred venue", 160, required=False)
                setup, teardown = (_duration_setting(key) for key in ("setup_minutes", "teardown_minutes"))
                items = [text_field(line, "a checklist item", 160) for line in
                         (request.form.get("task_titles") or "").splitlines() if line.strip()]
                if len(items) > 30:
                    raise ValueError("Enter no more than 30 checklist items.")
                entry = EventTemplate(name=name, purpose=purpose, venue=venue or None, setup_minutes=setup,
                                      teardown_minutes=teardown, task_titles=items, active=True)
                db.session.add(entry)
                activity = "EVENT_TEMPLATE_ADDED"
            else:
                raise ValueError("Choose a template action.")
            record(activity, entry.name)
            db.session.commit()
            flash("Event template saved.", "success")
            return redirect(url_for("events.templates"))
        except (ValueError, IntegrityError) as error:
            db.session.rollback()
            flash(str(error) if isinstance(error, ValueError) else "An event template already uses that name.", "error")
    rows = EventTemplate.query.order_by(EventTemplate.name).all()
    return render_template("event_templates.html", templates=rows, can_manage=True)


def _duration_setting(key):
    value = request.form.get(key, "").strip()
    minutes = positive_integer(value, key.replace("_", " ")) if value not in ("", "0") else 0
    if minutes > 1440:
        raise ValueError("Setup and teardown may each take at most 1,440 minutes.")
    return minutes
