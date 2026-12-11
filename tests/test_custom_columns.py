from io import BytesIO
import unittest

from openpyxl import load_workbook

from app import create_app
from app.custom_models import CustomColumn
from app.models import InventoryItem, ServiceRequest, User
from extensions import db


class CustomColumnsTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            "TESTING": True, "SECRET_KEY": "custom-column-keys", "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "WTF_CSRF_ENABLED": False, "POWER_AUTOMATE_URL": "", "MS_CLIENT_ID": None,
        })
        with self.app.app_context():
            self.addCleanup(db.engine.dispose)
            db.create_all()
            for name, role in (("admin", "admin"), ("staff", "staff"), ("employee", "requester"),
                               ("colleague", "requester")):
                user = User(name=name, email=name + "@example.test", role=role)
                user.set_password("temporary-password")
                db.session.add(user)
            db.session.commit()

    def sign_in(self, name):
        client = self.app.test_client()
        response = client.post("/auth/login", data={"email": f"{name}@example.test", "password": "temporary-password"})
        self.assertEqual(response.status_code, 302)
        return client

    def column(self, client, key, label, kind="text", choices=""):
        response = client.post(f"/lists/{key}/columns", data={
            "action": "new", "label": label, "kind": kind, "choices": choices,
        })
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            return CustomColumn.query.filter_by(collection=key, label=label).one().id

    def test_inventory_form_validates_fields_and_exports_filtered_rows(self):
        admin = self.sign_in("admin")
        brand = self.column(admin, "inventory", "Brand", "choice", "Finden\nOther")
        pack = self.column(admin, "inventory", "Pack size", "number")
        args = {"unit": "box", "quantity_on_hand": "20", f"custom_{brand}": "Finden", f"custom_{pack}": "12"}
        self.assertIn(b"Pack size", admin.get("/admin/inventory/new").data)
        failed = admin.post("/admin/inventory/new", data=args | {"name": "Invalid toner", f"custom_{pack}": "n/a"})
        self.assertEqual(failed.status_code, 400)
        self.assertIn(b"valid number", failed.data)
        self.assertIn(b'value="Invalid toner"', failed.data)
        self.assertIn(b'<option selected>Finden</option>', failed.data)
        self.assertIn(b'value="box" selected', failed.data)
        created = admin.post("/admin/inventory/new", data=args | {"name": "Printer toner"})
        self.assertEqual(created.location, "/admin/inventory")
        admin.post("/admin/inventory", data=args | {"name": "Marker", f"custom_{brand}": "Other"})
        with self.app.app_context():
            self.assertEqual(InventoryItem.query.count(), 2)
        query = f"?custom_inventory={brand}&value_inventory=Finden"
        listing = admin.get("/admin/inventory" + query)
        self.assertIn(b"Printer toner", listing.data)
        self.assertNotIn(b"Marker", listing.data)
        exported = admin.get("/data/export/inventory" + query)
        self.assertIn(b'"Brand","Pack size"', exported.data)
        self.assertIn(b'"Finden","12"', exported.data)
        self.assertNotIn(b"Marker", exported.data)

    def test_personal_visibility_order_and_permission(self):
        admin = self.sign_in("admin")
        staff = self.sign_in("staff")
        first = self.column(admin, "inventory", "Room")
        second = self.column(admin, "inventory", "Cabinet")
        third = self.column(admin, "inventory", "Storage floor")
        deny = staff.post("/lists/inventory/columns", data={"action": "new", "label": "Private", "kind": "text"})
        self.assertEqual(deny.status_code, 403)
        result = staff.post("/lists/inventory/columns", data={
            "action": "view", "show": [first, second], f"order_{first}": "2", f"order_{second}": "1", f"order_{third}":"3",
        })
        self.assertEqual(result.status_code, 302)
        view = staff.get("/admin/inventory").data
        self.assertLess(view.index(b">Cabinet</th>"), view.index(b">Room</th>"))
        self.assertNotIn(b">Storage floor</th>", view)
        self.assertIn(b">Storage floor</th>", admin.get("/admin/inventory").data)
        admin.post("/lists/inventory/columns", data={"action": "toggle", "column_id": second})
        self.assertNotIn(b">Cabinet</th>", admin.get("/admin/inventory").data)

    def test_request_submission_and_export_scope(self):
        admin = self.sign_in("admin")
        employee = self.sign_in("employee")
        colleague = self.sign_in("colleague")
        note = self.column(admin, "requests", "Internal code")
        form = {"title":"Office visit", "destination":"HQ", "purpose":"Meeting",
                "departure_date":"2027-01-01", "return_date":"2027-01-02", f"custom_{note}":"=LEFT(42)"}
        result = employee.post("/requests/new/travel", data=form)
        self.assertEqual(result.status_code, 302)
        self.assertIn(b"=LEFT(42)", employee.get(result.location).data)
        with self.app.app_context():
            request_id = ServiceRequest.query.one().id
        self.assertEqual(colleague.get(f"/lists/requests/record/{request_id}/fields").status_code, 404)
        self.assertEqual(employee.get(f"/lists/requests/record/{request_id}/fields").status_code, 403)
        sheet = load_workbook(BytesIO(employee.get("/data/export/requests").data)).active
        self.assertEqual(sheet["I1"].value, "Internal code")
        self.assertEqual(sheet["I2"].value, "=LEFT(42)")
        self.assertEqual(sheet["I2"].data_type, "s")
        other = load_workbook(BytesIO(colleague.get("/data/export/requests").data)).active
        self.assertEqual(other.max_row, 1)
