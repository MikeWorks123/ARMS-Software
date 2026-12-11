import tempfile
import unittest
from datetime import timedelta

from app import create_app
from app.event_models import ManagedEvent
from app.event_workflow import manila_now
from app.models import Department, User
from app.venue_models import Venue
from extensions import db


class EventPagesTests(unittest.TestCase):
    def setUp(self):
        uploads = tempfile.TemporaryDirectory()
        self.addCleanup(uploads.cleanup)
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test", "SQLALCHEMY_DATABASE_URI": "sqlite://",
                               "UPLOAD_FOLDER": uploads.name, "WTF_CSRF_ENABLED": False})
        with self.app.app_context():
            self.addCleanup(db.engine.dispose)
            db.create_all()
            department = Department(name="Operations")
            db.session.add(department)
            db.session.flush()
            people = [
                User(name="Organizer", email="organizer@example.test", department_id=department.id),
                User(name="Approver", email="manager@example.test", department_id=department.id, duty="manager"),
                User(name="Viewer", email="viewer@example.test"),
                User(name="Admin", email="administrator@example.test", role="admin"),
            ]
            places = [Venue(name=name, name_key=name.casefold(), address="Manila", kind="Internal",
                            capacity=60, payment_method="Not applicable")
                      for name in ("Training room", "Board room", "Room B")]
            db.session.add_all(people + places)
            db.session.commit()
            self.venues = {place.name: str(place.id) for place in places}
            self.identities = {person.name: person.get_id() for person in people}
        self.client = self.app.test_client()

    def login(self, name):
        with self.client.session_transaction() as session:
            session["_user_id"] = self.identities[name]
            session["_fresh"] = True

    def test_public_calendar_limited_details_and_private_wishlist_flow(self):
        day = manila_now().date() + timedelta(days=5)
        for visibility, venue in (("Company", "Training room"), ("Private", "Board room")):
            self.login("Organizer")
            data = {"name": f"{visibility} workshop", "purpose": "Internal discussion details", "venue_id": self.venues[venue],
                    "starts_at": f"{day}T13:00", "ends_at": f"{day}T14:00", "expected_attendance": 12,
                    "visibility": visibility, "budget_estimate": "1400",
                    "wish_key[]": "item", "wish_name_item": "Display stand",
                    "wish_quantity_item": "2", "wish_essential_item": "on"}
            created = self.client.post("/events/new", data=data)
            self.assertEqual(created.status_code, 302)
            detail_path = created.location
            self.login("Approver")
            self.assertEqual(self.client.post(f"{detail_path}/approve").status_code, 302)
            self.login("Admin")
            self.assertEqual(self.client.post(f"{detail_path}/approve").status_code, 302)
            self.assertIn(b"Essential items pending", self.client.get(detail_path).data)
        queue = self.client.get("/events/wishlist")
        self.assertEqual(queue.status_code, 200)
        self.assertIn(b"Pending Manager", queue.data)
        self.assertIn(b"Display stand", queue.data)
        self.assertEqual(self.client.get("/events/analytics").status_code, 200)
        self.assertIn(b"Company workshop", self.client.get("/events/export").data)
        calendar_url = f"/events/calendar?view=agenda&date={day.isoformat()}"
        self.login("Viewer")
        calendar = self.client.get(calendar_url)
        self.assertIn(b"Company workshop", calendar.data)
        self.assertNotIn(b"Private workshop", calendar.data)
        self.assertNotIn(b"Internal discussion details", calendar.data)
        self.assertEqual(self.client.get(detail_path).status_code, 404)
        self.assertEqual(self.client.get("/events/wishlist").status_code, 403)

    def test_template_is_applied_and_linked_to_new_event(self):
        self.login("Admin")
        created = self.client.post("/events/templates", data={
            "action": "create", "name": "Training", "purpose": "Orientation",
            "venue": "Room B", "setup_minutes": "20", "teardown_minutes": "10",
            "task_titles": "Prepare projector\nConfirm attendees",
        })
        self.assertEqual(created.status_code, 302)
        self.login("Organizer")
        self.assertIn(b"Orientation", self.client.get("/events/new?template=1").data)
        day = manila_now().date() + timedelta(days=8)
        response = self.client.post("/events/new", data={"name": "Orientation", "purpose": "New hire training",
            "venue_id": self.venues["Room B"], "starts_at": f"{day}T10:00", "ends_at": f"{day}T11:00",
            "expected_attendance": 10, "visibility": "Private", "template_id": "1"})
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            event = ManagedEvent.query.one()
            self.assertEqual([task.title for task in event.tasks], ["Prepare projector", "Confirm attendees"])
        page = self.client.get(response.location)
        self.assertIn(b"Prepare projector", page.data)
