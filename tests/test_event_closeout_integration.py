from datetime import timedelta
from decimal import Decimal
from tempfile import TemporaryDirectory
import unittest

from app import create_app
from app.event_attendance_models import EventAttendee, EventRegistration
from app.event_expense_models import EventExpense
from app.event_models import ManagedEvent
from app.models import Department, User, utcnow
from extensions import db


class EventCloseoutIntegrationTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test", "SQLALCHEMY_DATABASE_URI": "sqlite://",
                               "UPLOAD_FOLDER": folder.name, "WTF_CSRF_ENABLED": False})
        self.client = self.app.test_client()
        with self.app.app_context():
            self.addCleanup(db.engine.dispose)
            db.create_all()
            department = Department(name="Event Finance Test")
            db.session.add(department)
            db.session.flush()
            owner = User(name="Organizer", email="owner@example.test", department_id=department.id)
            manager = User(name="Department Manager", email="manager@example.test", duty="manager",
                           department_id=department.id)
            admin = User(name="Admin", email="admin@example.test", role="admin")
            outsider = User(name="Outsider", email="outsider@example.test")
            db.session.add_all([owner, manager, admin, outsider])
            db.session.flush()
            start = utcnow() - timedelta(days=2)
            end = start + timedelta(hours=3)
            event = ManagedEvent(reference_no="EVT-CLOSEOUT-FIXTURE", name="Training", purpose="Test workflows",
                                 venue="Legacy venue", venue_key="legacy venue", starts_at=start, ends_at=end,
                                 blocking_starts_at=start, blocking_ends_at=end, expected_attendance=10,
                                 requester_id=owner.id, department_id=department.id, department_approver_id=manager.id,
                                 budget_estimate=2000, budget_approved=2000, visibility="Private", status="Approved")
            db.session.add(event)
            db.session.flush()
            db.session.add(EventRegistration(event_id=event.id, mode="Invite only", capacity=10,
                                             deadline_at=start - timedelta(hours=1), accepting=False))
            db.session.add(EventAttendee(event_id=event.id, guest_name="External test attendee", status="Confirmed",
                                         checkin_code="9876543210987654", checked_in_at=start, checked_in_by_id=admin.id,
                                         checkin_method="Roster"))
            db.session.add(EventExpense(event_id=event.id, creator_id=owner.id, phase="During", category="Meals",
                                         description="Catering minimum", status="Verified", source_type="Manual",
                                         incurred_on=start.date(), quantity=5, unit_cost=350, amount=1750))
            db.session.commit()
            self.admin = admin.get_id()
            self.outsider = outsider.get_id()
            self.event_id = event.id

    def sign_in(self, identity):
        with self.client.session_transaction() as session:
            session["_user_id"] = identity
            session["_fresh"] = True

    def close_request(self):
        response = self.client.post(f"/events/{self.event_id}/close", data={"actual_cost": "1", "note": "Reconciled."})
        self.assertIn(response.status_code, (302, 303))
        with self.client.session_transaction() as session:
            return " ".join(message for _, message in session.pop("_flashes", []))

    def test_direct_close_checks_roster_and_ledger_and_uses_verified_actual(self):
        self.sign_in(self.outsider)
        self.assertEqual(self.client.get(f"/events/{self.event_id}/budget-expenses/export").status_code, 404)
        self.sign_in(self.admin)
        self.assertIn("Finalize the attendance roster", self.close_request())
        finalize = self.client.post(f"/events/{self.event_id}/attendance", data={"action": "finalize"})
        self.assertIn(finalize.status_code, (302, 303))
        self.assertIn("unpaid verified invoices", self.close_request())
        with self.app.app_context():
            db.session.get(EventExpense, 1).status = "Paid"
            db.session.commit()
        self.assertIn("Event updated", self.close_request())
        with self.app.app_context():
            event = db.session.get(ManagedEvent, self.event_id)
            self.assertEqual(event.status, "Closed")
            self.assertEqual(event.actual_cost, Decimal("1750.00"))
        report = self.client.get(f"/events/{self.event_id}/budget-expenses/export")
        self.assertEqual(report.status_code, 200)
        self.assertIn(b"Actual per attendee", report.data)
        self.assertIn(b"1750.00", report.data)
        self.assertNotIn(b"External test attendee", report.data)
