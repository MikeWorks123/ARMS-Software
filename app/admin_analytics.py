from collections import defaultdict
from datetime import datetime

from flask import Blueprint, abort, render_template, request
from flask_login import login_required

from app.models import Vehicle
from app.services.access import allowed
from app.services.fleet_dashboard import MANILA, fleet_metrics
from app.services.purchasing_dashboard import purchasing_dashboard

admin_analytics = Blueprint("admin_analytics", __name__)

SECTIONS = (("purchasing", "supplies", "Purchasing"), ("fleet", "fleet", "Fleet"))


def chart(kind, title, note, labels, series, digits=0, category="Period"):
    datasets = [{"label": label, "values": list(values)} for label, values in series]
    return {
        "kind": kind,
        "has_values": any(value > 0 for dataset in datasets for value in dataset["values"]),
        "title": title,
        "note": note,
        "labels": list(labels),
        "series": datasets,
        "digits": digits,
        "category": category,
    }


def purchasing_charts(data):
    months = data["months"]
    years = data["years"]
    charts = [
        chart("line", "Purchasing activity by month",
              "Orders are counted when placed. Receipt entries use the date stock was received.",
              (row["label"] for row in months),
              [("Orders placed", [row["orders"] for row in months]),
               ("Receipt entries", [row["receipts"] for row in months])]),
        chart("column", "Purchasing activity by year",
              "Order and receipt entry counts for the five years ending in the selected year.",
              (row["label"] for row in years),
              [("Orders placed", [row["orders"] for row in years]),
               ("Receipt entries", [row["receipts"] for row in years])]),
    ]
    grouped = defaultdict(list)
    for row in data["items"]:
        if row["ordered"]:
            grouped[row["unit"]].append(row)
    if data["item_id"] is None and grouped:
        unit, items = min(grouped.items(), key=lambda pair: (-len(pair[1]), pair[0]))
        ranked = sorted(items, key=lambda row: (-row["ordered"], row["name"], row["item_id"]))[:8]
        charts.append(chart("bar", f"Most ordered items · {unit}",
                            "Up to eight items in the most common ordered unit. The table below includes every recorded unit.",
                            (f"{row['name']} · {row['sku']}" if row["sku"] else row["name"] for row in ranked),
                            [("Quantity ordered", [row["ordered"] for row in ranked])], category="Item"))
    for item in data["item_monthly"]:
        values = item["months"]
        charts.append(chart("column", f"Monthly quantities · {item['unit']}",
                            "The same item is shown by recorded unit. Order and receipt dates may fall in different years.",
                            (row["label"] for row in values),
                            [("Quantity ordered", [row["ordered"] for row in values]),
                             ("Quantity received", [row["received"] for row in values])]))
    return charts


def fleet_charts(data):
    months = data["months"]
    monthly = data["monthly"]
    ranked = sorted((row for row in data["vehicles"] if row["completed"]),
                    key=lambda row: (-row["completed"], row["plate"]))[:8]
    return [
        chart("line", "Trips by month",
              "Bookings use scheduled departure and exclude cancellations and rejections. Completed trips use the recorded return date.",
              months, [("Bookings", monthly["booked"]), ("Completed", monthly["completed"])]),
        chart("column", "Recorded vehicle hours",
              "Hours between checkout and return for trips returned in each month.",
              months, [("Hours", monthly["hours"])], digits=1),
        chart("column", "Maintenance and incidents",
              "Service records and reported incidents grouped by their recorded dates.",
              months, [("Maintenance records", monthly["maintenance"]), ("Reported incidents", monthly["incidents"])]),
        chart("bar", "Most trips completed by vehicle",
              "Up to eight vehicles ranked by trips with a recorded return.",
              (row["plate"] for row in ranked),
              [("Completed trips", [row["completed"] for row in ranked])], category="Vehicle"),
    ]


@admin_analytics.get("/admin/analytics")
@login_required
def dashboard():
    sections = [(key, label) for key, area, label in SECTIONS if allowed(area)]
    if not sections:
        abort(403)
    section = request.args.get("section") or sections[0][0]
    if section not in dict(sections):
        abort(403)

    this_year = datetime.now(MANILA).year
    raw_year = request.args.get("year", str(this_year))
    if len(raw_year) != 4 or not raw_year.isascii() or not raw_year.isdecimal():
        abort(400, description="Enter a four-digit reporting year.")
    year = int(raw_year)
    if not 2000 <= year <= 9998:
        abort(400, description="Choose a year between 2000 and 9998.")

    if section == "fleet":
        record_id = request.args.get("vehicle", type=int)
        if record_id is not None:
            db_vehicle = Vehicle.query.filter_by(id=record_id).first()
            if db_vehicle is None:
                abort(404)
        choices = Vehicle.query.order_by(Vehicle.plate_number, Vehicle.id).all()
        data = fleet_metrics(year, record_id)
        charts = fleet_charts(data)
    else:
        record_id = request.args.get("item", type=int)
        data = purchasing_dashboard(year, record_id)
        choices = data["item_choices"]
        if record_id is not None and all(item["id"] != record_id for item in choices):
            abort(404)
        charts = purchasing_charts(data)

    return render_template("admin_analytics.html", section=section, sections=sections, year=year,
                           record_id=record_id, choices=choices, data=data, charts=charts)
