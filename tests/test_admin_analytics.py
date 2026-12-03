from datetime import datetime, timezone
import unittest

from app import create_app
from app.models import InventoryItem, User, Vehicle
from app.stock_models import PurchaseLine, PurchaseOrder
from extensions import db


class AdminAnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            "TESTING": True, "SECRET_KEY": "analytics-test", "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "WTF_CSRF_ENABLED": False, "POWER_AUTOMATE_URL": "", "MS_CLIENT_ID": None,
        })
        with self.app.app_context():
            self.addCleanup(db.engine.dispose)
            db.create_all()
            for name, role, duty in (("admin", "admin", None), ("buyer", "requester", "supplies"),
                                     ("dispatcher", "requester", "fleet"), ("employee", "requester", None)):
                user = User(name=name, email=f"{name}@example.test", role=role, duty=duty)
                user.set_password("analytics-password")
                db.session.add(user)
            db.session.commit()
            admin = User.query.filter_by(role="admin").one()
            item = InventoryItem(name="Folders", sku="F-1", unit="box", quantity_on_hand=0)
            order = PurchaseOrder(reference="PO-TEST", supplier="Supplier", status="Ordered", creator_id=admin.id,
                                  created_at=datetime(2026, 1, 2, tzinfo=timezone.utc))
            vehicle = Vehicle(vehicle_name="Van", plate_number="RH-42", capacity=5)
            db.session.add_all((item, order, vehicle))
            db.session.flush()
            self.item_id, self.vehicle_id = item.id, vehicle.id
            db.session.add(PurchaseLine(order_id=order.id, inventory_id=item.id, unit="box", quantity=12))
            db.session.commit()

    def session_for(self, name):
        client = self.app.test_client()
        response = client.post("/auth/login", data={"email": f"{name}@example.test", "password": "analytics-password"})
        self.assertEqual(response.status_code, 302)
        return client

    def test_roles_and_year_validation(self):
        self.assertEqual(self.app.test_client().get("/admin/analytics").status_code, 302)
        self.assertEqual(self.session_for("employee").get("/admin/analytics").status_code, 403)
        buyer = self.session_for("buyer")
        self.assertEqual(buyer.get("/admin/analytics?section=fleet").status_code, 403)
        dispatcher = self.session_for("dispatcher")
        self.assertEqual(dispatcher.get("/admin/analytics?section=purchasing").status_code, 403)
        self.assertIn(b"Vehicle breakdown", dispatcher.get("/admin/analytics").data)
        admin = self.session_for("admin")
        self.assertEqual(admin.get("/admin/analytics?year=9999").status_code, 400)
        self.assertEqual(admin.get("/admin/analytics?section=fleet&vehicle=99999").status_code, 404)

    def test_active_charts_and_item_drilldown(self):
        client = self.session_for("admin")
        purchasing = client.get("/admin/analytics?year=2026")
        self.assertEqual(purchasing.status_code, 200)
        self.assertIn(b"Yearly purchase quantities by item", purchasing.data)
        self.assertIn(b"Most ordered items", purchasing.data)
        self.assertIn(b"<td>12</td>", purchasing.data)
        selected = client.get(f"/admin/analytics?year=2026&item={self.item_id}")
        self.assertIn(b"Monthly quantities", selected.data)
        past = client.get("/admin/analytics?year=2025")
        self.assertNotIn(b"Most ordered items", past.data)
        self.assertIn(b"<td>box</td><td>0</td><td>0</td>", past.data)
        fleet = client.get(f"/admin/analytics?year=2026&section=fleet&vehicle={self.vehicle_id}")
        self.assertIn(b"RH-42", fleet.data)
        self.assertIn(b"No matched odometer readings", fleet.data)
