import io
import tempfile
import unittest
from datetime import timedelta

from app import create_app
from app.models import ActivityLog, Department, Notification, ReviewStep, ServiceRequest, User, utcnow
from app.review_support_models import ReviewCoverageState, ReviewDelegation
from extensions import db


class ReviewSupportTests(unittest.TestCase):
    def setUp(self):
        uploads = tempfile.TemporaryDirectory()
        self.addCleanup(uploads.cleanup)
        self.app = create_app(dict(
            TESTING=True,
            SECRET_KEY="test-only",
            SQLALCHEMY_DATABASE_URI="sqlite://",
            UPLOAD_FOLDER=uploads.name,
            WTF_CSRF_ENABLED=False,
            MS_CLIENT_ID=None,
        ))
        with self.app.app_context():
            self.addCleanup(db.engine.dispose)
            db.create_all()
            department = Department(name="Operations")
            db.session.add_all([
                User(id=1, name="Requester", email="requester@example.test", department=department),
                User(id=2, name="Primary", email="primary@example.test", department=department, duty="manager"),
                User(id=3, name="Backup", email="backup@example.test", department=department),
                User(id=4, name="Unrelated", email="someone@example.test", department=Department(name="Sales")),
                User(id=5, name="Admin", email="admin@example.test", role="admin"),
                User(id=6, name="Finance", email="finance@example.test", duty="finance"),
            ])
            db.session.flush()
            self.item = 1
            db.session.add(ServiceRequest(
                id=self.item, reference_no="RH-COVERAGE", requester_id=1, department_id=department.id,
                request_type="travel", title="Delegated request", status="Pending Approval",
            ))
            db.session.add(ServiceRequest(
                id=2, reference_no="RH-OTHER", requester_id=1, department_id=department.id,
                request_type="vehicle", title="Other request", status="Submitted",
            ))
            db.session.flush()
            db.session.add(ReviewStep(
                id=1, request_id=1, stage=1, department_id=department.id, duty="manager",
                state="Waiting", waiting_since=utcnow() - timedelta(hours=60),
            ))
            db.session.commit()

    def as_user(self, user_id):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["_user_id"] = f"{user_id}:1"
            session["_fresh"] = True
        return client

    def delegate(self, primary, backup, start, end):
        return self.as_user(5).post("/admin/approval-coverage", data={
            "action": "delegate",
            "primary_id": primary,
            "backup_id": backup,
            "starts_at": start.isoformat(timespec="minutes")[:-6],
            "ends_at": end.isoformat(timespec="minutes")[:-6],
            "reason": "Leave coverage",
        })

    def test_scheduled_delegate_preserves_department_scope_and_blocks_self_approval(self):
        now = utcnow()
        path = "/requests/track/1"
        outside_department = self.as_user(4)
        backup = self.as_user(3)
        self.assertEqual(outside_department.get(path).status_code, 403)
        self.assertEqual(backup.get(path).status_code, 403)
        self.delegate(2, 4, now - timedelta(days=3), now - timedelta(days=2))
        future = self.delegate(2, 4, now + timedelta(days=2), now + timedelta(days=3))
        self.assertEqual(future.status_code, 303)
        self.assertEqual(outside_department.get(path).status_code, 403)
        self.assertEqual(self.delegate(2, 3, now - timedelta(minutes=10), now + timedelta(hours=2)).status_code, 303)
        self.assertEqual(backup.get(path).status_code, 200)
        self.assertEqual(outside_department.get(path).status_code, 403)
        employee = self.as_user(1)
        self.assertEqual(employee.post("/requests/1/action/decide", data={"step_id": 1, "decision": "Approved"}).status_code, 403)

    def test_revoked_backup_immediately_loses_coverage(self):
        now = utcnow()
        self.delegate(2, 3, now - timedelta(hours=1), now + timedelta(hours=1))
        self.assertEqual(self.as_user(3).get("/requests/track/1").status_code, 200)
        with self.app.app_context():
            delegation_id = ReviewDelegation.query.one().id
        self.as_user(5).post("/admin/approval-coverage", data={
            "action": "revoke", "delegation_id": delegation_id, "reason": "The reviewer returned.",
        })
        self.assertEqual(self.as_user(3).get("/requests/track/1").status_code, 403)

    def test_finance_visibility_and_admin_with_finance_duty(self):
        with self.app.app_context():
            db.session.get(ReviewStep, 1).duty = "finance"
            db.session.get(User, 5).duty = "finance"
            db.session.commit()
        finance = self.as_user(6)
        self.assertIn(b"Delegated request", finance.get("/approvals").data)
        self.assertEqual(finance.get("/requests/track/1").status_code, 200)
        self.assertEqual(finance.get("/requests/track/2").status_code, 403)
        self.assertIn(b"Delegated request", self.as_user(5).get("/approvals").data)

    def test_reassignment_and_escalation_audited_once(self):
        admin = self.as_user(5)
        url = "/admin/approval-coverage"
        payload = {"action": "reassign", "request_id": 1, "step_id": 1, "assignee_id": 1, "reason": "No primary"}
        admin.post(url, data=payload)
        with self.app.app_context():
            self.assertIsNone(db.session.get(ReviewCoverageState, 1))
        admin.post(url, data={**payload, "assignee_id": 3})
        self.assertEqual(self.as_user(3).get("/requests/track/1").status_code, 200)
        self.assertIn(b"Delegated request", self.as_user(3).get("/approvals").data)
        self.assertNotIn(b"Delegated request", self.as_user(2).get("/approvals").data)
        admin.post(url, data={"action": "escalate"})
        cli = self.app.test_cli_runner().invoke(args=["review-support", "escalate"])
        self.assertEqual(cli.exit_code, 0, cli.output)
        self.assertIn("Escalated 0", cli.output)
        with self.app.app_context():
            self.assertEqual(ActivityLog.query.filter_by(action="APPROVAL_ESCALATED").count(), 1)
            self.assertEqual(ActivityLog.query.filter_by(action="APPROVAL_REASSIGNED").count(), 1)
            self.assertEqual(Notification.query.filter(Notification.message.contains("48 hours")).count(), 1)

    def test_comments_and_attachments_follow_request_access(self):
        owner = self.as_user(1)
        stranger = self.as_user(4)
        self.assertEqual(owner.post("/requests/1/comments", data={"body": "Quote for this visit"}).status_code, 303)
        self.assertEqual(stranger.post("/requests/1/comments", data={"body": "Unexpected"}).status_code, 404)
        self.assertIn(b"Quote for this visit", owner.get("/requests/track/1").data)
        file_type = "multipart/form-data"
        invalid = owner.post("/requests/1/attachments", data={"file": (io.BytesIO(b"<html>"), "quote.pdf")},
                             content_type=file_type, follow_redirects=True)
        self.assertIn(b"file content does not match", invalid.data)
        valid = owner.post("/requests/1/attachments", data={"file": (io.BytesIO(b"%PDF-1.7"), "quote.pdf")},
                           content_type=file_type)
        self.assertEqual(valid.status_code, 303)
        download = owner.get("/requests/1/attachments/1")
        self.assertEqual(download.status_code, 200)
        self.assertIn("attachment", download.headers["Content-Disposition"])
        self.assertEqual(download.headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("no-store", download.headers["Cache-Control"])
        download.close()
        self.assertEqual(stranger.get("/requests/1/attachments/1").status_code, 404)
        finance_download = self.as_user(6).get("/requests/1/attachments/1")
        self.assertEqual(finance_download.status_code, 200)
        finance_download.close()
        self.assertEqual(owner.get("/requests/2/attachments/1").status_code, 404)
