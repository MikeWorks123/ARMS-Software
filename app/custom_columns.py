from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError

from app.custom_models import CustomColumn, CustomColumnView
from app.requests.validation import positive_integer, text_field
from app.services.custom_fields import (
    COLLECTIONS, FIELD_TYPES, can_edit_record, can_manage_list, can_view_list, definitions, form_values,
    record_for, record_key, save_values, stored_values, visible_columns,
)
from app.services.events import record
from extensions import db

custom_columns = Blueprint("custom_columns", __name__)


def require_list(key):
    if key not in COLLECTIONS:
        abort(404)
    if not can_view_list(key):
        abort(403)
    return COLLECTIONS[key]


@custom_columns.route("/lists/<key>/columns", methods=["GET", "POST"])
@login_required
def manage(key):
    config = require_list(key)
    if request.method == "POST":
        try:
            action = request.form.get("action")
            if action in ("new", "toggle") and not can_manage_list(key):
                abort(403)
            if action == "new":
                add_column(key)
            elif action == "toggle":
                column = CustomColumn.query.filter_by(
                    id=positive_integer(request.form.get("column_id"), "column"), collection=key
                ).with_for_update().first_or_404()
                column.active = not column.active
                record("CUSTOM_COLUMN_STATUS", f"{config.label} · {column.label} · {'Active' if column.active else 'Archived'}")
            elif action == "view":
                change_view(key)
            else:
                abort(400)
            db.session.commit()
            flash("Column settings saved.", "success")
        except (ValueError, IntegrityError) as exc:
            db.session.rollback()
            flash("A column with that name already exists." if isinstance(exc, IntegrityError) else str(exc), "error")
        return redirect(url_for("custom_columns.manage", key=key))
    all_columns = definitions(key, archived=True)
    active = [column for column in all_columns if column.active]
    visible = visible_columns(key, active)
    preferences = visible + [column for column in active if column not in visible]
    return render_template("custom_columns.html", key=key, config=config, all_columns=all_columns,
                           preferences=preferences, visible_ids={column.id for column in visible},
                           field_types=FIELD_TYPES, can_manage=can_manage_list(key))


def add_column(key):
    label = text_field(request.form.get("label"), "a column name", 80)
    kind = request.form.get("kind")
    if kind not in FIELD_TYPES:
        raise ValueError("Choose a column type.")
    choices = []
    if kind == "choice":
        choices = [text_field(line, "a choice", 80) for line in request.form.get("choices", "").splitlines() if line.strip()]
        if not 1 <= len(choices) <= 30 or len({choice.casefold() for choice in choices}) != len(choices):
            raise ValueError("Enter between 1 and 30 distinct choices.")
    db.session.add(CustomColumn(collection=key, label=label, label_key=label.casefold(),
                                kind=kind, choices=choices))
    record("CUSTOM_COLUMN_ADDED", f"{COLLECTIONS[key].label} · {label} · {FIELD_TYPES[kind]}")


def change_view(key):
    active = definitions(key)
    by_id = {column.id for column in active}
    ordered = []
    for column in active:
        try:
            index = int(request.form.get(f"order_{column.id}", ""))
        except ValueError:
            raise ValueError("Enter a position for each column.") from None
        if not 1 <= index <= 10000:
            raise ValueError("Choose a position between 1 and 10000.")
        ordered.append((index, column.id))
    visible = {value for value in request.form.getlist("show", type=int) if value in by_id}
    view = db.session.get(CustomColumnView, (current_user.id, key), with_for_update=True)
    if view is None:
        view = CustomColumnView(user_id=current_user.id, collection=key)
        db.session.add(view)
    view.order_ids = [column_id for _, column_id in sorted(ordered)]
    view.hidden_ids = sorted(by_id - visible)


@custom_columns.route("/lists/<key>/record/<path:identifier>/fields", methods=["GET", "POST"])
@login_required
def fields(key, identifier):
    config = require_list(key)
    try:
        item = record_for(key, identifier, lock=request.method == "POST")
    except ValueError:
        abort(404)
    if not can_edit_record(key, item):
        abort(403)
    columns = definitions(key)
    if request.method == "POST":
        try:
            changed = save_values(key, item, form_values(key, request.form))
            if changed:
                labels = ", ".join(column.label for column in columns if column.id in changed)
                record("CUSTOM_FIELDS_UPDATED", f"{config.label} · {identifier} · {labels}",
                       request_id=item.id if key == "requests" else None)
            db.session.commit()
            flash("Custom fields saved.", "success")
            return redirect(url_for(config.endpoint))
        except (ValueError, IntegrityError) as exc:
            db.session.rollback()
            flash(str(exc) if isinstance(exc, ValueError) else "The record changed. Try again.", "error")
    key_value = record_key(key, item)
    values = stored_values([key_value], columns).get(key_value, {})
    label = next((getattr(item, attr, None) for attr in
                  ("reference_no", "reference", "full_name", "name", "plate_number", "code")
                  if getattr(item, attr, None)), key_value)
    return render_template("custom_edit.html", columns=columns, values=values, config=config, record_label=label)
