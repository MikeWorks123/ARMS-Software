from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from app import create_app
from app.models import Handover, InventoryItem, ServiceRequest, User
from app.stock_models import PurchaseOrder, StockMovement
from extensions import db


class StockWorkflowTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = create_app({
            "TESTING": True, "SECRET_KEY": "test-only", "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "UPLOAD_FOLDER": str(Path(folder.name) / "uploads"), "WTF_CSRF_ENABLED": False,
            "POWER_AUTOMATE_URL": "", "MS_CLIENT_ID": None,
        })
        self.client = self.app.test_client()
        with self.app.app_context():
            self.addCleanup(db.engine.dispose)
            db.create_all()
            db.session.add_all([
                User(id=1, name="Employee", email="employee@test.invalid"),
                User(id=2, name="Supply Admin", email="supplies@test.invalid", role="admin"),
                InventoryItem(id=1, name="Paper", sku="P-1", unit="packs", quantity_on_hand=10, unit_cost=5.5),
                InventoryItem(id=2, name="Pens", sku="P-2", unit="pcs", quantity_on_hand=0),
            ])
            db.session.commit()

    def sign_in(self, user_id):
        with self.app.app_context():
            identity = db.session.get(User, user_id).get_id()
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["_user_id"] = identity
            session["_fresh"] = True

    def balances(self, inventory_id=1):
        with self.app.app_context():
            item = db.session.get(InventoryItem, inventory_id)
            return item.quantity_on_hand, item.reserved_quantity

    def test_approval_partial_pickup_release_and_return(self):
        self.sign_in(1)
        response = self.client.post("/requests/new/supplies", data={
            "title": "Office paper", "required_date": "2026-01-01", "inventory_item_id": "1", "quantity": "6",
        })
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            item = ServiceRequest.query.one()
            key, step = item.id, item.review_steps[0].id
            line = item.supplies_details.items[0]
            line_id = line.id
            self.assertEqual(line.unit_cost, Decimal("5.50"))
        self.assertEqual(self.balances(), (10, 6))

        self.assertEqual(self.client.get("/stock").status_code, 403)
        release = f"/stock/requests/{key}/release"
        self.assertEqual(self.client.post(release, data={"version": 0, "reason": "Employee attempt"}).status_code, 403)
        self.sign_in(2)
        approve = f"/requests/{key}/action/decide"
        response = self.client.post(approve, data={"step_id": step, "decision": "Approved"}, follow_redirects=True)
        self.assertIn(b"Approved", response.data)
        self.assertEqual(self.balances(), (10, 6))
        self.assertIn(b"Office paper", self.client.get(response.request.path).data)

        pickup = f"/requests/{key}/action/pickup"
        values = {"version": 0, "line_id": line_id, "quantity": 2, "person": "R. Employee"}
        self.assertIn(b"Request updated", self.client.post(pickup, data=values, follow_redirects=True).data)
        self.assertEqual(self.balances(), (8, 4))
        self.client.post(pickup, data=values)
        self.assertEqual(self.balances(), (8, 4))
        self.assertIn(b"Release uncollected balance", self.client.get(response.request.path).data)
        self.client.post(release, data={"version": 1, "reason": "Collected only what was needed."})
        self.assertEqual(self.balances(), (8, 0))

        return_url = f"/stock/requests/{key}/return"
        values = {"version": 1, "line_id": line_id, "quantity": 1, "person": "R. Employee", "reason": "Unopened."}
        self.client.post(return_url, data=values)
        self.assertEqual(self.balances(), (9, 0))
        self.client.post(return_url, data=values)
        self.client.post(return_url, data={**values, "version": 2, "quantity": 2})
        self.assertEqual(self.balances(), (9, 0))
        with self.app.app_context():
            self.assertEqual(db.session.get(ServiceRequest, key).status, "Completed")
            self.assertEqual(Handover.query.filter_by(kind="Supply Return").count(), 1)
            self.assertEqual(
                [row.kind for row in StockMovement.query.order_by(StockMovement.id)],
                ["Reserved", "Issued", "Released", "Supply return"],
            )

    def test_multiple_order_lines_partial_receipts_and_stale_physical_count(self):
        self.sign_in(2)
        create = self.client.post("/stock/orders/new", data={
            "supplier": "Office Depot", "inventory_id": 1, "quantity": 4, "expected": "2027-01-01",
        })
        self.assertEqual(create.status_code, 302)
        detail = create.location
        self.client.post(detail + "/add", data={"inventory_id": 2, "quantity": 1})
        self.client.post(detail + "/place")
        with self.app.app_context():
            lines = [line.id for line in PurchaseOrder.query.one().lines]
        receives = detail + "/receive"
        first = {"line_id": lines[0], "received": 0, "quantity": 2, "delivery": "D1"}
        self.assertIn(b"Partially received", self.client.post(receives, data=first, follow_redirects=True).data)
        self.assertEqual(self.balances(), (12, 0))
        self.client.post(receives, data=first)
        self.client.post(receives, data={**first, "received": 2, "quantity": 3})
        self.assertEqual(self.balances(), (12, 0))
        self.client.post(receives, data={**first, "received": 2, "delivery": "D2"})
        self.client.post(receives, data={"line_id": lines[1], "received": 0, "quantity": 1, "delivery": "D2"})
        self.assertEqual(self.balances(), (14, 0))
        self.assertEqual(self.balances(2), (1, 0))
        with self.app.app_context():
            self.assertEqual(PurchaseOrder.query.one().status, "Received")
        self.assertIn(b"Office Depot", self.client.get("/stock?order_search=Office").data)

        count_path = "/stock/items/1/count"
        count = {"on_hand": 12, "reserved": 0, "counted": 13, "reason": "Cycle count"}
        self.assertIn(b"Stock changed", self.client.post(count_path, data=count).data)
        self.assertEqual(self.balances(), (14, 0))
        self.assertIn(b"Physical count recorded", self.client.post(
            count_path, data={**count, "on_hand": 14}, follow_redirects=True,
        ).data)
        self.assertEqual(self.balances(), (13, 0))
        with self.app.app_context():
            row = StockMovement.query.filter_by(kind="Physical count").one()
            self.assertEqual((row.on_hand_before, row.on_hand_after, row.actor_id), (14, 13, 2))
