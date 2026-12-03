from datetime import date, datetime, time, timedelta

from flask import abort, request
from sqlalchemy import or_


def search(query, *columns, key="search"):
    term = request.args.get(key, "").strip()[:200]
    if term:
        query = query.filter(or_(*(column.icontains(term, autoescape=True) for column in columns)))
    return query


def dates(query, column):
    bounds = []
    for key in ("from", "to"):
        value = request.args.get(key)
        try:
            bounds.append(date.fromisoformat(value) if value else None)
        except ValueError:
            abort(400, description="Enter a valid date.")
    start, end = bounds
    if start and end and end < start:
        abort(400, description="End date must follow start date.")
    if start:
        query = query.filter(column >= datetime.combine(start, time.min))
    if end and end < date.max:
        query = query.filter(column < datetime.combine(end + timedelta(days=1), time.min))
    return query


def paginate(query):
    return query.paginate(page=max(1, request.args.get("page", 1, type=int)), per_page=20, error_out=False)
