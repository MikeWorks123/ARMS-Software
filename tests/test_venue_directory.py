import tempfile
import unittest
from datetime import timedelta

from sqlalchemy import inspect

from app import create_app
from app.event_models import ManagedEvent
from app.event_workflow import manila_now
from app.models import ActivityLog, Department, InventoryItem, User
from app.venue_models import Venue, VenueBlackout, VenueResource, VenueSpace, VenueSuggestion
from extensions import db


class VenueDirectoryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = create_app({
            "TESTING": True, "SECRET_KEY": "test-venues", "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "UPLOAD_FOLDER": folder.name, "WTF_CSRF_ENABLED": False,
        })
        with self.app.app_context():
            self.addCleanup(db.engine.dispose)
            db.create_all()
            department = Department(name="Operations")
            db.session.add(department)
            db.session.flush()
            users = [
                User(name="Admin", email="venue-admin@example.test", role="admin", department_id=department.id),
                User(name="Finance", email="venue-finance@example.test", duty="finance", department_id=department.id),
                User(name="Requester", email="venue-requester@example.test", department_id=department.id),
            ]
            db.session.add_all(users + [InventoryItem(name="Training chairs", unit="pcs", is_active=True)])
            db.session.commit()
            self.identities = {user.name: user.get_id() for user in users}
        self.client = self.app.test_client()

    def login(self, name):
        with self.client.session_transaction() as session:
            session["_user_id"] = self.identities[name]
            session["_fresh"] = True

    def register(self, **changes):
        values = dict(name="Conference Centre", address="Manila", kind="External", capacity="100",
                      payment_method="Bank transfer", rental_fee="2000.00", deposit="1000.00",
                      opens_at="08:00", closes_at="18:00", setup_minutes="15", teardown_minutes="10")
        values.update(changes)
        return self.client.post("/venues/new", data=values)

    def test_directory_roles_and_encrypted_payment_disclosure(self):
        self.login("Requester")
        self.assertEqual(self.register().status_code, 403)
        self.login("Admin")
        self.assertEqual(self.register(account_name="Example account", account_number="8765-4321").status_code, 302)
        with self.app.app_context():
            venue = Venue.query.one()
            self.assertIn("payment_account", inspect(venue).unloaded)
            self.assertNotIn(b"8765-4321", venue.payment_account)
            self.assertNotIn(b"Example account", venue.payment_account)
        self.login("Requester")
        self.assertIn(b"Conference Centre", self.client.get("/venues/").data)
        self.assertNotIn(b"Example account", self.client.get("/venues/1").data)
        self.assertEqual(self.client.get("/venues/1/edit").status_code, 403)
        self.assertEqual(self.client.get("/venues/1/payment").status_code, 403)
        self.assertEqual(self.client.post("/venues/1/payment").status_code, 403)
        self.login("Finance")
        initial = self.client.get("/venues/1/payment")
        self.assertEqual(initial.status_code, 200)
        self.assertNotIn(b"8765-4321", initial.data)
        revealed = self.client.post("/venues/1/payment")
        self.assertIn(b"8765-4321", revealed.data)
        self.assertEqual(revealed.headers["Cache-Control"], "no-store")
        with self.app.app_context():
            audit = ActivityLog.query.filter_by(action="VENUE_ACCOUNT_VIEWED").one()
            self.assertNotIn("8765-4321", audit.details)
        self.assertEqual(self.client.post("/venues/1/manage", data={"action": "status", "active": "0"}).status_code, 403)

    def test_admin_maintains_room_resources_and_suggestions(self):
        self.login("Requester")
        suggested = self.client.post("/venues/suggest", data={
            "name": "Conference Centre", "address": "Manila", "kind": "External", "note": "Meeting venue",
        })
        self.assertEqual(suggested.status_code, 302)
        self.assertEqual(self.client.get("/venues/suggestions").status_code, 403)
        self.login("Admin")
        self.assertIn(b"Register suggested venue", self.client.get("/venues/suggestions").data)
        suggested_registration = self.client.post("/venues/new?suggestion=1", data={
            "name": "Conference Centre", "address": "Manila", "kind": "External",
            "capacity": "100", "payment_method": "Cash",
        })
        self.assertEqual(suggested_registration.status_code, 302)
        form = "/venues/1/manage"
        self.client.post(form, data={"action": "room", "name": "Meeting room", "capacity": 101, "active": "on"})
        self.client.post(form, data={"action": "room", "name": "Meeting room", "capacity": 60, "active": "on"})
        self.client.post(form, data={"action": "resource", "name": "Chairs", "quantity": 40, "unit": "pcs",
                                     "space_id": 1, "inventory_id": 1, "included": "on", "active": "on"})
        with self.app.app_context():
            self.assertEqual(VenueSpace.query.one().capacity, 60)
            resource = VenueResource.query.one()
            self.assertEqual(resource.inventory_id, 1)
            self.assertEqual(resource.quantity, 40)
            self.assertEqual(VenueSuggestion.query.one().status, "Registered")
        detail = self.client.get("/venues/1")
        self.assertIn(b"Meeting room", detail.data)
        self.assertIn(b"Chairs", detail.data)
        self.assertEqual(self.client.get("/venues/1/edit").status_code, 200)
        self.client.post(form, data={"action": "status", "active": "0"})
        self.login("Requester")
        self.assertEqual(self.client.get("/venues/1").status_code, 404)
        self.assertNotIn(b"Conference Centre", self.client.get("/venues/").data)

    def test_blackout_does_not_displace_approved_events(self):
        self.login("Admin")
        self.assertEqual(self.register().status_code, 302)
        day = manila_now().date() + timedelta(days=4)
        with self.app.app_context():
            from datetime import datetime, time, timezone
            from app.services.fleet_dashboard import MANILA

            def instant(hour):
                return datetime.combine(day, time(hour), tzinfo=MANILA).astimezone(timezone.utc)

            organizer = User.query.filter_by(name="Requester").one()
            admin = User.query.filter_by(name="Admin").one()
            db.session.add(ManagedEvent(
                reference_no="EVT-BLACKOUT", name="Booked event", purpose="Training", venue="Conference Centre",
                venue_key="conference centre", venue_id=1, starts_at=instant(10), ends_at=instant(11),
                blocking_starts_at=instant(9), blocking_ends_at=instant(12), expected_attendance=20,
                requester_id=organizer.id, department_id=organizer.department_id, department_approver_id=admin.id,
                visibility="Company", status="Approved",
            ))
            db.session.commit()
        path = "/venues/1/manage"
        overlapping = self.client.post(path, data={"action": "blackout", "reason": "Maintenance",
            "starts_at": f"{day}T09:30", "ends_at": f"{day}T10:00"}, follow_redirects=True)
        self.assertIn(b"An approved event overlaps this blackout", overlapping.data)
        self.client.post(path, data={"action": "blackout", "reason": "Maintenance",
            "starts_at": f"{day}T12:00", "ends_at": f"{day}T13:00"})
        with self.app.app_context():
            self.assertEqual(VenueBlackout.query.count(), 1)
            self.assertEqual(ManagedEvent.query.one().status, "Approved")
