import hashlib
import hmac
import json
import re
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

from openpyxl import load_workbook
from requests import Timeout

from app import create_app
from app.models import ApprovalHistory, ApprovalRule, Department, InventoryItem, ServiceRequest, User, Vehicle
from extensions import db


class RequestHubTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app = create_app(dict(
            TESTING=True, SECRET_KEY="test-only", SQLALCHEMY_DATABASE_URI="sqlite://",
            UPLOAD_FOLDER=str(Path(temp.name) / "uploads"), POWER_AUTOMATE_URL="",
            POWER_AUTOMATE_CALLBACK_SECRET="test-hook", MS_CLIENT_ID=None,
        ))
        self.client = self.app.test_client()
        with self.app.app_context():
            self.addCleanup(db.engine.dispose)
            db.create_all()
            department = Department(name="Operations")
            user = User(name="Requester", email="employee@example.test", department=department)
            user.set_password("test-password")
            admin = User(name="Admin", email="admin@example.test", role="admin")
            admin.set_password("admin-password")
            db.session.add_all([
                user, admin, Vehicle(id=1, plate_number="ABC123", vehicle_name="Office van", capacity=5),
                InventoryItem(id=1, name="Paper", unit="packs", quantity_on_hand=4),
                InventoryItem(id=2, name="Pens", unit="pcs", quantity_on_hand=3),
            ])
            db.session.commit()

    def token(self, path):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        return re.search(rb'name="csrf_token" value="([^"]+)"', response.data)[1].decode()

    def sign_in(self, email="employee@example.test", password="test-password"):
        result = self.client.post("/auth/login", data=dict(
            email=email, password=password, csrf_token=self.token("/auth/login")))
        self.assertEqual(result.status_code, 302)
        self.assertTrue(result.location.endswith("/requests/"))

    def submit(self, kind, **fields):
        path = f"/requests/new/{kind}"
        fields["csrf_token"] = self.token(path)
        return self.client.post(path, data=fields)

    def vehicle(self, **overrides):
        fields = dict(vehicle_id="1", title="Fleet visit", destination="Depot", purpose="Inspection",
                      departure_at="2027-01-15T10:00", return_at="2027-01-15T11:00", passengers="2")
        return self.submit("vehicle", **(fields | overrides))

    def callback(self, request_id, decision="Approved", stage=1, final=True):
        body = json.dumps(dict(request_id=request_id, stage=stage, decision=decision, final_stage=final)).encode()
        sig = hmac.new(b"test-hook", body, hashlib.sha256).hexdigest()
        return self.client.post("/integrations/power-automate/callback", data=body,
                                headers={"X-RequestHub-Signature": sig}, content_type="application/json")

    def configure_flow(self):
        self.app.config["POWER_AUTOMATE_URL"] = "https://flow.example.test"
        with self.app.app_context():
            db.session.add(ApprovalRule(request_type="vehicle", stage=1, approver_role="fleet"))
            db.session.commit()

    def test_entry_login_logout_and_csrf(self):
        self.assertTrue(self.client.get("/").location.endswith("/auth/login"))
        self.assertEqual(self.client.post("/auth/login", data={}).status_code, 400)
        self.assertNotIn(b"Continue with Microsoft", self.client.get("/auth/login").data)
        self.sign_in()
        self.assertIn(b"Operations", self.client.get("/requests/").data)
        self.assertTrue(self.client.get("/").location.endswith("/requests/"))
        self.assertEqual(self.client.post("/auth/logout", data={"csrf_token": self.token("/requests/")}).status_code, 302)
        self.assertEqual(self.client.get("/requests/").status_code, 302)

    def test_vehicle_and_travel(self):
        self.sign_in()
        result = self.vehicle(driver_required="on")
        self.assertEqual(result.status_code, 302)
        self.assertIn(b"Driver requested", self.client.get(result.location).data)
        self.vehicle(departure_at="2027-01-15T11:00", return_at="2027-01-15T12:00")
        result = self.submit("travel", title="Site visit", destination="Manila", purpose="Audit",
                             departure_date="2027-01-15", return_date="2027-01-16", estimated_cost="15.25",
                             accommodation="on")
        self.assertEqual(result.status_code, 302)
        self.assertIn(b"15.25", self.client.get(result.location).data)
        with self.app.app_context():
            rows = ServiceRequest.query.order_by(ServiceRequest.id).all()
            self.assertEqual(len(rows), 3)
            self.assertFalse(rows[1].vehicle_details.driver_required)
            self.assertTrue(rows[2].travel_details.accommodation)

    def test_supplies_catalog_rows_and_free_text_rejected(self):
        self.sign_in()
        result = self.submit("supplies", title="Order", required_date="2027-01-15",
                             inventory_item_id=["1", "2"], quantity=["2", "3"])
        self.assertEqual(result.status_code, 302)
        page = self.client.get(result.location).data
        self.assertIn(b"Paper", page)
        self.assertIn(b"Pens", page)
        legacy = self.submit("supplies", title="Order 2", required_date="2027-01-15",
                             items_json=json.dumps([dict(item_name="Folder", quantity="1")]))
        self.assertEqual(legacy.status_code, 400)

    def test_validation_preserves_input_and_writes_nothing(self):
        self.sign_in()
        self.assertEqual(self.vehicle(passengers="0").status_code, 400)
        self.assertEqual(self.vehicle(return_at="2027-01-15T09:00").status_code, 400)
        bad = self.submit("supplies", title="Keep this title", required_date="2027-01-15",
                          item_name="Paper", quantity="-1", unit="pcs")
        self.assertEqual(bad.status_code, 400)
        self.assertIn(b'Keep this title', bad.data)
        self.assertEqual(self.submit("travel", title="Visit", destination="Depot", purpose="Work",
                                    departure_date="2027-01-15", return_date="2027-01-16",
                                    estimated_cost="NaN").status_code, 400)
        with self.app.app_context():
            self.assertEqual(ServiceRequest.query.count(), 0)

    def test_visibility_filters_and_disabled_sessions(self):
        self.sign_in()
        self.vehicle()
        self.assertIn(b"Fleet visit", self.client.get("/requests/list?search=Fleet").data)
        self.assertNotIn(b"Fleet visit", self.client.get("/requests/list?type=travel").data)
        with self.app.app_context():
            user = User.query.filter_by(role="admin").one()
            user.role = "other"
            item = ServiceRequest.query.one()
            item.status = "Approved"
            db.session.commit()
            key = item.id
        self.assertIn(b"Depot", self.client.get("/requests/vehicles/availability").data)
        self.client = self.app.test_client()
        self.sign_in("admin@example.test", "admin-password")
        for path in ("/requests/", "/requests/list", "/requests/vehicles/availability"):
            page = self.client.get(path)
            self.assertEqual(page.status_code, 200)
            self.assertNotIn(b"Fleet visit", page.data)
            self.assertNotIn(b"Depot", page.data)
        self.assertEqual(self.client.get(f"/requests/track/{key}").status_code, 403)
        self.assertEqual(self.client.get("/admin/reports/export").status_code, 403)
        self.assertEqual(self.client.get("/admin/inventory").status_code, 403)
        with self.app.app_context():
            User.query.filter_by(role="other").one().is_active = False
            db.session.commit()
        self.assertEqual(self.client.get("/requests/").status_code, 302)

    def test_admin_pages_and_excel(self):
        self.sign_in("admin@example.test", "admin-password")
        self.vehicle(title="=Example")
        self.assertIn(b"Stock levels", self.client.get("/admin/inventory").data)
        response = self.client.get("/admin/reports/export")
        self.assertEqual(response.status_code, 200)
        sheet = load_workbook(BytesIO(response.data)).active
        self.assertEqual(sheet["C2"].value, "=Example")
        self.assertEqual(sheet["C2"].data_type, "s")

    def test_callback_during_dispatch_and_retries(self):
        self.configure_flow()
        self.sign_in()
        def fast_callback(url, json, timeout):
            response = self.callback(json["request_id"])
            self.assertEqual(response.status_code, 200)
            return Mock()
        with patch("app.integrations.power_automate.requests.post", side_effect=fast_callback):
            self.assertEqual(self.vehicle().status_code, 302)
        with self.app.app_context():
            item = ServiceRequest.query.one()
            self.assertEqual((item.status, item.workflow_status), ("Approved", "Completed"))
            key = item.id
        self.assertEqual(self.callback(key).status_code, 200)
        self.assertEqual(self.callback(key, decision="Rejected").status_code, 409)
        with self.app.app_context():
            self.assertEqual(ApprovalHistory.query.count(), 1)

    def test_timeout_accepts_late_callback(self):
        self.configure_flow()
        self.sign_in()
        with patch("app.integrations.power_automate.requests.post", side_effect=Timeout):
            self.assertEqual(self.vehicle().status_code, 302)
        with self.app.app_context():
            item = ServiceRequest.query.one()
            self.assertEqual(item.workflow_status, "Trigger Failed")
            key = item.id
        self.assertEqual(self.callback(key, final=False).status_code, 200)
        self.assertEqual(self.callback(key, stage=2).json["status"], "Approved")

    def test_vehicle_availability_by_seats_dates_and_service_status(self):
        self.sign_in()
        with self.app.app_context():
            db.session.add_all([Vehicle(plate_number="SMALL", capacity=1),
                                Vehicle(plate_number="SHOP", capacity=6, is_active=False),
                                Vehicle(plate_number="SECOND", capacity=4)])
            db.session.commit()
        def options(start, end):
            return self.client.get("/requests/vehicles/options", query_string={
                "departure_at": start, "return_at": end, "passengers": "2"}).json["vehicles"]
        start, end = "2027-01-15T10:00", "2027-01-15T11:00"
        self.assertEqual(len(options(start, end)), 2)
        self.assertEqual(self.vehicle().status_code, 302)
        self.assertEqual([v["id"] for v in options(start, end)], [4])
        self.assertEqual(self.vehicle().status_code, 400)
        self.assertEqual(self.vehicle(vehicle_id="2").status_code, 400)
        self.assertEqual(self.vehicle(vehicle_id="3").status_code, 400)
        self.assertEqual(len(options(end, "2027-01-15T12:00")), 2)
        with self.app.app_context():
            item = ServiceRequest.query.one()
            item.status = "Pending Approval"
            db.session.commit()
            key = item.id
        self.assertEqual(self.callback(key, decision="Rejected").status_code, 200)
        self.assertEqual(len(options(start, end)), 2)

    def test_supply_limits_and_settlement(self):
        self.sign_in()
        def order(ids, amounts):
            return self.submit("supplies", title="Order", required_date="2027-01-15",
                               inventory_item_id=ids, quantity=amounts)
        self.assertEqual(order(["1", "1"], ["3", "2"]).status_code, 400)
        self.assertEqual(order(["1", "2"], ["2", "4"]).status_code, 400)
        self.assertEqual(order(["1"], ["4"]).status_code, 302)
        self.assertNotIn(b"Paper", self.client.get("/requests/new/supplies").data)
        self.assertEqual(order(["1"], ["1"]).status_code, 400)
        for decision in ("Rejected", "Approved"):
            with self.app.app_context():
                item = ServiceRequest.query.order_by(ServiceRequest.id.desc()).first()
                item.status = "Pending Approval"
                db.session.commit()
                key = item.id
            self.assertEqual(self.callback(key, decision=decision).status_code, 200)
            self.assertEqual(self.callback(key, decision=decision).status_code, 200)
            with self.app.app_context():
                paper = db.session.get(InventoryItem, 1)
                self.assertEqual(paper.reserved_quantity, 0)
                self.assertEqual(paper.quantity_on_hand, 4 if decision == "Rejected" else 0)
            if decision == "Rejected":
                self.assertEqual(order(["1"], ["4"]).status_code, 302)
        self.assertNotIn(b"Paper", self.client.get("/requests/new/supplies").data)

    def test_catalog_management_and_permissions(self):
        self.sign_in()
        token = self.token("/requests/")
        for path in ("/admin/inventory", "/admin/vehicles", "/admin/inventory/1/receive",
                     "/admin/vehicles/1/availability"):
            self.assertEqual(self.client.post(path, data={"csrf_token": token}).status_code, 403)
        self.client = self.app.test_client()
        self.sign_in("admin@example.test", "admin-password")
        token = self.token("/admin/inventory")
        def admin_post(path, **values):
            return self.client.post(path, data=values | {"csrf_token": token}, follow_redirects=True)
        response = admin_post("/admin/inventory", name="Folders", sku="FLD", unit="packs", quantity_on_hand="0")
        self.assertIn(b"Supply item added", response.data)
        self.assertNotIn(b"Folders", self.client.get("/requests/new/supplies").data)
        self.assertIn(b"Stock received", admin_post("/admin/inventory/3/receive", quantity="3").data)
        self.assertIn(b"Folders", self.client.get("/requests/new/supplies").data)
        self.assertIn(b"Availability updated", admin_post("/admin/inventory/3/availability", active="0").data)
        self.assertNotIn(b"Folders", self.client.get("/requests/new/supplies").data)
        self.assertIn(b"Vehicle added", admin_post("/admin/vehicles", vehicle_name="Shuttle", plate_number="SH1",
                                                  vehicle_type="Van", capacity="9").data)
        self.assertIn(b"already exists", admin_post("/admin/vehicles", vehicle_name="Other", plate_number="sh1",
                                                   vehicle_type="Car", capacity="3").data)
        self.assertIn(b"Out of service", admin_post("/admin/vehicles/2/availability", active="0").data)

    def test_disabled_callback_and_microsoft(self):
        self.app.config["POWER_AUTOMATE_CALLBACK_SECRET"] = None
        self.assertEqual(self.callback(1).status_code, 401)
        self.assertEqual(self.client.get("/auth/microsoft").status_code, 302)
        self.assertEqual(self.client.get("/auth/microsoft/callback").status_code, 302)

    def test_microsoft_tenant_and_account_binding(self):
        client = Mock()
        self.app.config["MS_TENANT_ID"] = "test-company"
        self.app.extensions["requesthub_microsoft"] = client
        for claims in [
            {"tid": "another-tenant", "oid": "a", "preferred_username": "employee@example.test"},
            {"tid": "test-company", "preferred_username": "employee@example.test"},
        ]:
            client.authorize_access_token.return_value = {"userinfo": claims}
            self.assertTrue(self.client.get("/auth/microsoft/callback").location.endswith("/auth/login"))
        claims = {"tid": "test-company", "oid": "employee-id", "preferred_username": "employee@example.test"}
        client.authorize_access_token.return_value = {"userinfo": claims}
        self.assertTrue(self.client.get("/auth/microsoft/callback").location.endswith("/requests/"))
        self.client = self.app.test_client()
        client.authorize_access_token.return_value = {"userinfo": claims | {"oid": "other-id"}}
        self.assertTrue(self.client.get("/auth/microsoft/callback").location.endswith("/auth/login"))
