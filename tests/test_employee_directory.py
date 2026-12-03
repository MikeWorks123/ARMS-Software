from datetime import datetime, timezone
import unittest

from app import create_app
from app.employee_models import Employee
from app.models import User
from extensions import db


class EmployeeDirectoryTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            "TESTING": True, "SECRET_KEY": "directory-test", "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "WTF_CSRF_ENABLED": False, "POWER_AUTOMATE_URL": "", "MS_CLIENT_ID": None,
        })
        with self.app.app_context():
            self.addCleanup(db.engine.dispose)
            db.create_all()
            for name, role in (("Administrator", "admin"), ("Requester", "requester")):
                user = User(name=name, email=f"{role}@example.test", role=role)
                user.set_password("directory-password")
                db.session.add(user)
            db.session.add_all([
                Employee(employee_id="0007", full_name="Jordan Rivera", work_email="jordan@example.test",
                         department="Operations", job_title="Field Specialist", supervisor_employee_id="0002",
                         employment_status="Active", source_updated_at=datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc)),
                Employee(employee_id="0002", full_name="Alex Cruz", department="Operations",
                         employment_status="Active"),
                Employee(employee_id="0070", full_name="Robin Li", department="Finance",
                         employment_status="Inactive", supervisor_employee_id="external-33",
                         supervisor_name="Sam Lee"),
            ])
            db.session.add_all(
                Employee(employee_id=f"X-{index:02}", full_name=f"Test Employee {index:02}",
                         department="Support", employment_status="Active")
                for index in range(22)
            )
            db.session.commit()

    def sign_in(self, role):
        client = self.app.test_client()
        response = client.post(
            "/auth/login", data={"email": f"{role}@example.test", "password": "directory-password"}
        )
        self.assertEqual(response.status_code, 302)
        return client

    def test_directory_is_admin_only_and_read_only(self):
        anonymous = self.app.test_client()
        self.assertEqual(anonymous.get("/admin/employees").status_code, 302)
        self.assertEqual(self.sign_in("requester").get("/admin/employees").status_code, 403)
        admin = self.sign_in("admin")
        self.assertEqual(admin.post("/admin/employees", data={"employee_id": "new"}).status_code, 405)
        self.assertIn(b"Employee Directory", admin.get("/admin/employees").data)
        with self.app.app_context():
            self.assertEqual(Employee.query.count(), 25)
            self.assertEqual(User.query.count(), 2)

    def test_filters_preserve_ids_and_resolve_supervisor(self):
        admin = self.sign_in("admin")
        response = admin.get("/admin/employees?search=0007&department=Operations&status=Active")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Jordan Rivera", response.data)
        self.assertIn(b"<td>0007</td>", response.data)
        self.assertIn(b"<td>Alex Cruz</td>", response.data)
        self.assertIn(b"01 Dec 2026 08:00", response.data)
        self.assertNotIn(b"Robin Li", response.data)
        inactive = admin.get("/admin/employees?status=Inactive")
        self.assertIn(b"Robin Li", inactive.data)
        self.assertIn(b"Sam Lee", inactive.data)
        self.assertNotIn(b"Jordan Rivera", inactive.data)
        title = admin.get("/admin/employees?search=Field+Specialist")
        self.assertIn(b"Jordan Rivera", title.data)

    def test_pagination_preserves_filters(self):
        client = self.sign_in("admin")
        first = client.get("/admin/employees?department=Support")
        self.assertIn(b"department=Support&amp;page=2", first.data)
        self.assertNotIn(b"Test Employee 21", first.data)
        second = client.get("/admin/employees?department=Support&page=2")
        self.assertIn(b"Test Employee 21", second.data)
