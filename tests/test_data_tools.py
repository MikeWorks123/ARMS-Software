import csv
import re
import tempfile
import unittest
from io import BytesIO, StringIO
from pathlib import Path

from openpyxl import load_workbook

from app import create_app
from app.models import Department, InventoryItem, ServiceRequest, User, Vehicle
from extensions import db


class DataToolsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.app = create_app({
            "TESTING": True, "SECRET_KEY": "test-only", "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "UPLOAD_FOLDER": str(Path(temporary.name) / "uploads"), "WTF_CSRF_ENABLED": False,
            "POWER_AUTOMATE_URL": "", "MS_CLIENT_ID": None,
        })
        with self.app.app_context():
            self.addCleanup(db.engine.dispose)
            db.create_all()
            department = Department(id=1, name="Finance")
            db.session.add_all([
                department,
                User(id=1, name="Admin", email="admin@example.test", role="admin"),
                User(id=2, name="Worker", email="worker@example.test", department=department),
                User(id=3, name="Staff", email="staff@example.test", role="staff"),
                InventoryItem(id=1, name="  =1+2", sku="EQ-01", unit="pcs", quantity_on_hand=4),
                InventoryItem(id=2, name="Hidden", sku="OLD-01", unit="pcs", is_active=False),
                Vehicle(id=1, vehicle_name="Van", plate_number="AA", capacity=8),
                Vehicle(id=2, vehicle_name="Sedan", plate_number="AB", capacity=4),
                ServiceRequest(reference_no="D-A", title="Another person's travel", request_type="travel", requester_id=1),
                ServiceRequest(reference_no="D-B", title="My travel", request_type="travel", requester_id=2),
                ServiceRequest(reference_no="D-C", title="My supplies", request_type="supplies", requester_id=2),
            ])
            db.session.commit()
        self.sign_in(1)

    def sign_in(self, user_id):
        with self.app.app_context():
            identity = db.session.get(User, user_id).get_id()
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["_user_id"] = identity
            session["_fresh"] = True

    def preview(self, kind, content):
        return self.client.post("/data/import", data={
            "kind": kind, "action": "preview", "file": (BytesIO(content.encode("utf-8")), "rows.csv"),
        })

    def confirm(self, kind, token):
        return self.client.post("/data/import", data={
            "kind": kind, "action": "commit", "preview_token": token,
        }, follow_redirects=True)

    def test_csv_preview_and_commit_require_exact_signed_rows(self):
        columns = "sku,name,unit,quantity_on_hand,reorder_level,unit_cost\n"
        invalid = self.preview("inventory", columns + "X,Clip,pcs,5,0,0.10\nX,Duplicate,pcs,1,0,0\n")
        self.assertIn(b"Duplicate sku.", invalid.data)
        self.assertNotIn(b'preview_token', invalid.data)
        valid = self.preview("inventory", columns + "X,Clip,pcs,5,0,0.10\n")
        token = re.search(rb'name="preview_token" value="([^"]+)"', valid.data)[1].decode()
        self.assertIn(b"1 inventory records ready", valid.data)
        with self.app.app_context():
            self.assertIsNone(InventoryItem.query.filter_by(sku="X").first())
        self.assertIn(b"Preview the file again", self.confirm("vehicles", token).data)
        self.assertIn(b"This preview expired or changed", self.confirm("inventory", token + "changed").data)
        self.assertIn(b"Imported 1 inventory records", self.confirm("inventory", token).data)
        self.assertIn(b"Duplicate sku.", self.confirm("inventory", token).data)
        with self.app.app_context():
            self.assertEqual(InventoryItem.query.filter_by(sku="X").one().quantity_on_hand, 5)

    def test_imported_users_have_no_password_until_admin_sets_one(self):
        extra = self.preview("users", "email,name,employee_no,department,password\np@example.test,Person,N25,Finance,bad\n")
        self.assertIn(b"exact column headers", extra.data)
        valid = self.preview("users", "email,name,employee_no,department\np@example.test,Person,N25,Finance\n")
        token = re.search(rb'name="preview_token" value="([^"]+)"', valid.data)[1].decode()
        self.assertIn(b"Imported 1 users records", self.confirm("users", token).data)
        with self.app.app_context():
            user = User.query.filter_by(email="p@example.test").one()
            user_id = user.id
            self.assertFalse(user.is_active)
            self.assertIsNone(user.password_hash)
        fields = {"action": "access", "user_id": user_id, "role": "requester", "active": "1", "reason": "Onboarded"}
        response = self.client.post("/admin/people", data=fields, follow_redirects=True)
        self.assertIn(b"Set an initial password before activating", response.data)
        self.client.post("/admin/people", data={**fields, "initial_password": "example-initial-password"})
        with self.app.app_context():
            user = db.session.get(User, user_id)
            self.assertTrue(user.is_active)
            self.assertTrue(user.check_password("example-initial-password"))

    def test_filtered_exports_match_viewer_access_and_neutralize_formulas(self):
        inventory = self.client.get("/admin/inventory?search=EQ-01&stock=available")
        self.assertIn(b"Export matching CSV", inventory.data)
        self.assertNotIn(b"Hidden", inventory.data)
        export = self.client.get("/data/export/inventory?search=EQ-01&stock=available&page=2")
        self.assertIn("no-store", export.headers["Cache-Control"])
        rows = list(csv.DictReader(StringIO(export.data.decode("utf-8-sig"))))
        self.assertEqual([row["name"] for row in rows], ["'  =1+2"])
        vehicle_export = self.client.get("/data/export/vehicles?seats=6")
        self.assertIn(b"Van", vehicle_export.data)
        self.assertNotIn(b"Sedan", vehicle_export.data)
        users_export = self.client.get("/data/export/users?department=1&active=1")
        self.assertIn(b"worker@example.test", users_export.data)
        self.assertNotIn(b"admin@example.test", users_export.data)
        self.assertNotIn(b"password", users_export.data)

        self.sign_in(3)
        staff_export = self.client.get("/data/export/inventory")
        self.assertIn(b"EQ-01", staff_export.data)
        self.assertNotIn(b"OLD-01", staff_export.data)
        self.assertEqual(self.client.get("/data/import?kind=inventory").status_code, 403)
        self.assertEqual(self.client.get("/data/export/users").status_code, 403)
        self.sign_in(2)
        self.assertEqual(self.client.get("/data/export/inventory").status_code, 403)
        workbook = load_workbook(BytesIO(self.client.get("/data/export/requests?type=travel").data))
        titles = [row[2] for row in list(workbook.active.values)[1:]]
        self.assertEqual(titles, ["My travel"])
