from flask_login import current_user

from app.models import ActivityLog, Notification
from extensions import db


def record(action, details, request_id=None, actor=None):
    if actor is None and current_user and current_user.is_authenticated:
        actor = current_user.id
    db.session.add(ActivityLog(action=action, details=details, user_id=actor, request_id=request_id))


def notify(user_id, request_id, message):
    db.session.add(Notification(user_id=user_id, request_id=request_id, message=message[:500]))
