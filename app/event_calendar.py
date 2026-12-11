from calendar import Calendar, month_abbr
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone


MANILA = timezone(timedelta(hours=8), "Asia/Manila")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


@dataclass(frozen=True)
class CalendarWindow:
    view: str
    anchor: date
    start_at: datetime
    end_at: datetime
    title: str
    previous: date | None
    next: date | None


def local_event_time(value):
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(MANILA)


def event_datetime(value):
    if value is None:
        return "—"
    return local_event_time(value).strftime("%d %b %Y, %I:%M %p")


def _range_title(start, last):
    start_title = f"{month_abbr[start.month]} {start.day}"
    if start.year != last.year:
        start_title += f", {start.year}"
    return f"{start_title} – {month_abbr[last.month]} {last.day}, {last.year}"


def calendar_window(view, anchor, today):
    view = view if view in ("month", "week", "agenda") else "month"
    try:
        anchor = date.fromisoformat(anchor) if anchor else today
    except (TypeError, ValueError):
        anchor = today
    if not 2001 <= anchor.year <= 2099:
        anchor = today
    if view == "month":
        first = anchor.replace(day=1)
        following = (first + timedelta(days=32)).replace(day=1)
        if following <= today:
            first = today.replace(day=1)
            following = (first + timedelta(days=32)).replace(day=1)
        weeks = Calendar().monthdatescalendar(first.year, first.month)
        start, stop = weeks[0][0], weeks[-1][-1] + timedelta(days=1)
        previous = (first - timedelta(days=1)).replace(day=1) if first > today else None
        return CalendarWindow(view, first, _utc_day(start), _utc_day(stop), first.strftime("%B %Y"),
                              previous, following if following.year <= 2099 else None)
    step = timedelta(days=7 if view == "week" else 30)
    start = anchor - timedelta(days=anchor.weekday()) if view == "week" else anchor
    if start + step <= today or (view == "agenda" and start < today):
        start = today - timedelta(days=today.weekday()) if view == "week" else today
    stop = start + step
    previous = start - step if start > today else None
    return CalendarWindow(view, start, _utc_day(start), _utc_day(stop), _range_title(start, stop - timedelta(days=1)),
                          previous, stop if stop.year <= 2099 else None)


def _utc_day(value):
    return datetime.combine(value, time.min, tzinfo=MANILA).astimezone(timezone.utc)


def calendar_rows(events, window, today):
    """Display overlapping calendar days without attributing an exact midnight end to the next day."""
    first = local_event_time(window.start_at).date()
    stop = local_event_time(window.end_at).date()
    events_by_day = {}
    for event in events:
        start = local_event_time(event.starts_at)
        end = local_event_time(event.ends_at)
        day = max(first, today, start.date())
        while day < stop and datetime.combine(day, time.min, tzinfo=MANILA) < end:
            events_by_day.setdefault(day, []).append({
                "event": event,
                "time": start.strftime("%I:%M %p") if day == start.date() else "Continues",
            })
            day += timedelta(days=1)
    days = []
    day = first
    while day < stop:
        entries = events_by_day.get(day, [])
        entries.sort(key=lambda entry: (entry["event"].starts_at, entry["event"].id))
        days.append({
            "date": day,
            "label": f"{day.strftime('%A, %B')} {day.day}, {day.year}",
            "today": day == today,
            "can_add": day > today,
            "in_month": day.month == window.anchor.month,
            "events": entries,
        })
        day += timedelta(days=1)
    return {
        "weekdays": WEEKDAYS,
        "days": days,
        "weeks": [days[i:i + 7] for i in range(0, len(days), 7)],
    }

