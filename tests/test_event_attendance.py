import re
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from app import create_app
from app.event_attendance import attendance_counts, attendance_ready_for_closeout
from app.event_attendance_models import EventAttendee, EventAttendanceLog, EventInvite
from app.event_models import ManagedEvent
from app.event_workflow import local_time
from app.models import Department, User, utcnow
from extensions import db


class EventAttendanceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.app = create_app({
            "TESTING": True, "SECRET_KEY": "attendance-test-secret", "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "UPLOAD_FOLDER": str(Path(temporary.name) / "uploads"), "WTF_CSRF_ENABLED": False, "POWER_AUTOMATE_URL": "",
        })
        self.starts_at = utcnow() + timedelta(days=3)
        self.ends_at = self.starts_at + timedelta(hours=2)
        with self.app.app_context():
            self.addCleanup(db.engine.dispose)
            db.create_all()
            team = Department(name="Registration team")
            people = {
                "organizer": User(name="Event organizer", email="organizer@example.test", department=team),
                "admin": User(name="Admin", email="admin@example.test", role="admin", department=team),
                "first": User(name="First employee", email="first@example.test", department=team),
                "second": User(name="Second employee", email="second@example.test", department=team),
            }
            db.session.add_all(people.values())
            db.session.flush()
            event = ManagedEvent(
                name="Internal workshop", purpose="Private staff discussion", venue="Room Alpha", venue_key="room alpha",
                reference_no="EVT-ATTEND", starts_at=self.starts_at, ends_at=self.ends_at, blocking_starts_at=self.starts_at,
                blocking_ends_at=self.ends_at, expected_attendance=12, status="Approved", department_id=team.id,
                department_approver_id=people["admin"].id, requester_id=people["organizer"].id, visibility="Company",
            )
            db.session.add(event)
            db.session.commit()
            self.event_id = event.id
            self.user_ids = {name: user.id for name, user in people.items()}
            self.login_ids = {name: user.get_id() for name, user in people.items()}

    def as_user(self, name):
        browser = self.app.test_client()
        with browser.session_transaction() as session:
            session["_user_id"] = self.login_ids[name]
            session["_fresh"] = True
        return browser

    def route(self, ending):
        return f"/events/{self.event_id}/{ending}"

    def counts(self):
        with self.app.app_context():
            return attendance_counts(self.event_id)

    def setup_registration(self, *, capacity=1, mode="Open employees", allow_external=False):
        form = {"action": "settings", "mode": mode, "capacity": str(capacity), "accepting": "on",
                "deadline_at": local_time(self.starts_at).strftime("%Y-%m-%dT%H:%M")}
        if allow_external:
            form["allow_external"] = "on"
        return self.as_user("admin").post(self.route("attendance"), data=form, follow_redirects=True)

    def test_capacity_and_automatic_waitlist_promotion(self):
        self.assertIn(b"capacity cannot exceed", self.setup_registration(capacity=13).data)
        self.assertIn(b"Registration settings saved", self.setup_registration().data)
        first = self.as_user("first")
        second = self.as_user("second")
        self.assertEqual(first.get(self.route("attendance")).status_code, 404)
        registered = first.post(self.route("register"), data={"action": "register"}, follow_redirects=True)
        self.assertIn(b"Attendance pass", registered.data)
        self.assertIn(b"data:image/svg+xml;base64,", registered.data)
        waiting = second.post(self.route("register"), data={"action": "register"}, follow_redirects=True)
        self.assertIn(b"Waitlisted", waiting.data)
        self.assertNotIn(b"Attendance pass", waiting.data)
        capacity = self.counts()
        self.assertEqual((capacity["registered"], capacity["waitlisted"]), (1, 1))
        first.post(self.route("register"), data={"action": "cancel"})
        promoted = second.get(self.route("register"))
        self.assertIn(b"Attendance pass", promoted.data)
        self.assertEqual(self.counts()["cancelled"], 1)

    def test_private_guest_link_is_scoped_hashed_and_revocable(self):
        with self.app.app_context():
            db.session.get(ManagedEvent, self.event_id).visibility = "Private"
            db.session.commit()
        self.assertIn(b"Registration settings saved", self.setup_registration(mode="Invite only", allow_external=True).data)
        outsider = self.as_user("first")
        self.assertEqual(outsider.get(self.route("register")).status_code, 404)
        admin = self.as_user("admin")
        created = admin.post(self.route("attendance"), data={"action": "invite-guest", "label": "Vendor seat",
            "expires_at": local_time(self.ends_at).strftime("%Y-%m-%dT%H:%M")})
        token = re.search(rb"/event-invite#([A-Za-z0-9_-]{43})", created.data).group(1).decode()
        self.assertIn("no-store", created.headers["Cache-Control"])
        with self.app.app_context():
            invitation = EventInvite.query.one()
            invitation_id = invitation.id
            self.assertEqual(len(invitation.token_hash), 64)
            self.assertNotEqual(invitation.token_hash, token)
        guest = self.app.test_client()
        opened = guest.post("/event-invite", data={"action": "open", "invite_token": token})
        self.assertEqual(opened.status_code, 200)
        self.assertEqual(opened.headers["Referrer-Policy"], "no-referrer")
        self.assertIn(b"Internal workshop", opened.data)
        self.assertNotIn(b"Private staff discussion", opened.data)
        self.assertNotIn(b"Attendance roster", opened.data)
        self.assertNotIn(b"Vendor seat", opened.data)
        registered = guest.post("/event-invite", data={"action": "register", "invite_token": token,
                                                       "guest_name": "Guest Reader", "organization": "Partner"})
        self.assertIn(b"Attendance pass", registered.data)
        self.assertEqual(self.counts()["external_registered"], 1)
        admin.post(self.route("attendance"), data={"action": "revoke-guest", "invite_id": invitation_id})
        revoked = guest.post("/event-invite", data={"action": "open", "invite_token": token})
        self.assertEqual(revoked.status_code, 404)
        self.assertNotIn(b"Internal workshop", revoked.data)
        self.assertEqual(self.counts()["external_registered"], 1)

    def test_qr_replay_and_closeout_lock(self):
        self.setup_registration(capacity=2)
        for employee in ("first", "second"):
            self.as_user(employee).post(self.route("register"), data={"action": "register"})
        admin = self.as_user("admin")
        with self.app.app_context():
            attendee = EventAttendee.query.filter_by(user_id=self.user_ids["first"]).one()
            attendee_id = attendee.id
            code = attendee.checkin_code
        during_event = local_time(self.starts_at) + timedelta(minutes=5)
        with patch("app.event_attendance_service.utcnow", return_value=during_event):
            admin.post(self.route("attendance"), data={"action": "scan", "checkin_code": code})
            duplicate = admin.post(self.route("attendance"), data={"action": "scan", "checkin_code": code},
                                   follow_redirects=True)
            self.assertIn(b"already checked in", duplicate.data)
        with self.app.app_context():
            self.assertEqual(EventAttendanceLog.query.filter_by(action="checked_in").count(), 1)
            with self.assertRaisesRegex(ValueError, "Finalize"):
                attendance_ready_for_closeout(db.session.get(ManagedEvent, self.event_id))
        after_event = local_time(self.ends_at) + timedelta(minutes=1)
        with patch("app.event_attendance_service.utcnow", return_value=after_event):
            admin.post(self.route("attendance"), data={"action": "finalize"})
            report = self.counts()
            self.assertEqual((report["present"], report["no_show"]), (1, 1))
            locked = admin.post(self.route("attendance"), data={"action": "undo-check-in", "attendee_id": attendee_id,
                                                                 "reason": "Correction after lock"}, follow_redirects=True)
            self.assertIn(b"Attendance is finalized", locked.data)
            with self.app.app_context():
                event = db.session.get(ManagedEvent, self.event_id)
                attendance_ready_for_closeout(event)
                event.status = "Closed"
                db.session.commit()
            blocked = admin.post(self.route("attendance"), data={"action": "reopen", "reason": "Testing"},
                                 follow_redirects=True)
            self.assertIn(b"Only finalized attendance on an approved event", blocked.data)
