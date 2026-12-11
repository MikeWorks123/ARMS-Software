from datetime import timedelta
import unittest
from unittest.mock import patch

from werkzeug.exceptions import Forbidden

from app import create_app
from app.event_models import ManagedEvent
from app.event_workflow import create_event, decide_event, event_permissions, manila_now, revise_event, visible_events
from app.models import Department, Notification, User, utcnow
from app.review_support_models import ReviewDelegation
from app.venue_models import Venue
from extensions import db


class EventApprovalTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            "TESTING": True, "SECRET_KEY": "event-approval-test",
            "SQLALCHEMY_DATABASE_URI": "sqlite://", "POWER_AUTOMATE_URL": "", "MS_CLIENT_ID": None,
        })
        self.context = self.app.app_context()
        self.context.push()
        self.addCleanup(db.engine.dispose)
        self.addCleanup(self.context.pop)
        db.create_all()
        team = Department(name="Admin Services")
        another = Department(name="Operations")
        self.organizer = User(name="Organizer", email="organizer@example.test", role="requester", department=team)
        self.primary = User(name="Manager", email="manager@example.test", role="staff", duty="manager", department=team)
        self.backup = User(name="Deputy", email="deputy@example.test", role="admin", department=team)
        self.outsider = User(name="Outsider", email="outsider@example.test", role="staff", department=another)
        self.inventory = User(name="Inventory", email="inventory@example.test", role="staff", duty="supplies")
        self.admin = User(name="Admin Manager", email="admin@example.test", role="admin")
        self.venue = Venue(name="Room Alpha", name_key="room alpha", address="Manila",
                           kind="Internal", capacity=50, payment_method="Not applicable")
        db.session.add_all([self.organizer, self.primary, self.backup, self.outsider, self.inventory, self.admin, self.venue])
        db.session.commit()
        self.start = (manila_now() + timedelta(days=2)).replace(hour=9, minute=0, second=0, microsecond=0)

    def form(self, *, start=None, end=None, setup=0, teardown=0):
        start = start or self.start
        end = end or start + timedelta(hours=1)
        return {
            "name": "Training", "purpose": "Orientation", "venue_id": str(self.venue.id),
            "starts_at": start.strftime("%Y-%m-%dT%H:%M"),
            "ends_at": end.strftime("%Y-%m-%dT%H:%M"),
            "setup_minutes": str(setup), "teardown_minutes": str(teardown), "expected_attendance": "20",
            "budget_estimate": "300.00", "visibility": "Private",
        }

    def test_departments_coverage_separation_and_linked_alerts(self):
        for backup in (self.backup, self.outsider):
            db.session.add(ReviewDelegation(primary_id=self.primary.id, backup_id=backup.id,
                starts_at=utcnow() - timedelta(days=1), ends_at=utcnow() + timedelta(days=1), reason="Training"))
        event = create_event(self.organizer, self.form())
        db.session.commit()
        self.assertEqual(event.status, "Pending Department")
        self.assertIsNotNone(Notification.query.filter_by(event_id=event.id, user_id=self.backup.id).first())
        self.assertIsNone(Notification.query.filter_by(event_id=event.id, user_id=self.outsider.id).first())
        self.assertIsNone(visible_events(self.outsider).filter_by(id=event.id).first())
        self.assertTrue(event_permissions(event, self.backup)["review"])
        self.assertFalse(event_permissions(event, self.admin)["review"])
        self.assertFalse(event_permissions(event, self.organizer)["review"])
        decide_event(event, self.backup, "approve", {})
        db.session.commit()
        self.assertFalse(event_permissions(event, self.backup)["review"])
        with self.assertRaises(Forbidden):
            decide_event(event, self.backup, "approve", {})
        decide_event(event, self.admin, "approve", {})
        db.session.commit()
        self.assertEqual(event.status, "Approved")
        self.assertEqual(event.budget_approved, event.budget_estimate)
        self.assertIsNone(visible_events(self.inventory).filter_by(id=event.id).first())
        self.assertEqual([item.action for item in event.histories],
                         ["admin_approved", "department_approved", "submitted"])

    def test_pending_overlap_is_rechecked_on_approval(self):
        first = create_event(self.organizer, self.form(teardown=20))
        overlap = create_event(self.organizer, self.form(start=self.start + timedelta(minutes=85), setup=10))
        adjacent = create_event(self.organizer, self.form(start=self.start + timedelta(minutes=90), setup=10))
        for event in (first, overlap, adjacent):
            decide_event(event, self.primary, "approve", {})
        db.session.commit()
        decide_event(first, self.admin, "approve", {})
        db.session.commit()
        with self.assertRaisesRegex(ValueError, "already reserved"):
            decide_event(overlap, self.admin, "approve", {})
        db.session.rollback()
        self.assertEqual(db.session.get(ManagedEvent, overlap.id).status, "Pending Admin")
        decide_event(adjacent, self.admin, "approve", {})
        db.session.commit()
        self.assertEqual(adjacent.status, "Approved")

    def test_no_current_date_and_overdue_requests_can_be_rescheduled(self):
        today = manila_now().replace(hour=23, minute=0)
        with self.assertRaisesRegex(ValueError, "tomorrow"):
            create_event(self.organizer, self.form(start=today))
        event = create_event(self.organizer, self.form())
        db.session.commit()
        day_after_event = self.start + timedelta(days=1)
        with patch("app.event_workflow.manila_now", return_value=day_after_event):
            self.assertTrue(event_permissions(event, self.organizer)["revise"])
            revise_event(event, self.organizer, self.form(start=day_after_event + timedelta(days=2)))
        db.session.commit()
        self.assertEqual(event.status, "Pending Department")
        self.assertEqual(event.histories[0].action, "resubmitted")

