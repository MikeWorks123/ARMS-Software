from pathlib import Path
import re
import tempfile
import unittest

from app import create_app
from app.data_ops import parse_import
from app.models import InventoryItem, User
from app.stock_models import PurchaseLine, PurchaseOrder
from extensions import db


class InventoryUnitTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app = create_app({
            "TESTING": True, "SECRET_KEY": "test-only", "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "UPLOAD_FOLDER": str(Path(temp.name) / "uploads"), "WTF_CSRF_ENABLED": False,
            "POWER_AUTOMATE_URL": "", "MS_CLIENT_ID": None,
        })
        with self.app.app_context():
            self.addCleanup(db.engine.dispose)
            db.create_all()
            db.session.add_all([
                User(id=1, name="Stock admin", email="stock@example.test", role="admin"),
                User(id=2, name="Requester", email="requester@example.test"),
                InventoryItem(id=1, name="Legacy liner", sku="LEG", unit="pads", quantity_on_hand=3),
                InventoryItem(id=2, name="Paper", sku="P-1", unit="packs", quantity_on_hand=0),
            ])
            db.session.commit()
        self.login(1)

    def login(self, user_id):
        self.client = self.app.test_client()
        with self.app.app_context():
            identity = db.session.get(User, user_id).get_id()
        with self.client.session_transaction() as session:
            session["_user_id"] = identity
            session["_fresh"] = True

    def save_item(self, key, **overrides):
        path = f"/catalog/inventory/{key}/edit"
        page = self.client.get(path)
        version = re.search(rb'name="version" value="([^"]+)"', page.data)[1].decode()
        data = {
            "version": version, "name": "Paper", "sku": "P-1", "unit": "box", "unit_cost": "0",
            "active": "1", "reorder_level": "5", "adjustment": "0", "reason": "Correct specification",
        }
        return self.client.post(path, data=data | overrides, follow_redirects=True)

    def test_options_and_details_persist_and_legacy_unit_remains(self):
        listing = self.client.get("/admin/inventory")
        self.assertIn(b'href="/admin/inventory/new">Add supply</a>', listing.data)
        self.assertNotIn(b'name="quantity_on_hand"', listing.data)
        page = self.client.get("/admin/inventory/new")
        self.assertIn(b'href="/admin/inventory">Cancel</a>', page.data)
        for label in ("Pc/s", "Box/es", "Pack/s", "Roll/s", "Unit/s", "User/s", "Gal/s", "Ltr/s",
                      "Pail/s", "Bundle/s", "Meter/s", "Ream/s", "Yard/s", "Lot/s"):
            self.assertIn(label.encode(), page.data)
        response = self.client.post("/admin/inventory", data={
            "name": "Card sleeves", "sku": "CARDS", "unit": "Box/es", "quantity_on_hand": "1",
            "additional_details": "50 sleeves per box",
        }, follow_redirects=True)
        self.assertIn(b"50 sleeves per box", response.data)
        self.assertIn(b"Choose an active inventory unit", self.client.post("/admin/inventory", data={
            "name": "Arbitrary", "unit": "unlisted", "quantity_on_hand": "0",
        }, follow_redirects=True).data)
        self.assertIn(b"pads (current unit)", self.client.get("/catalog/inventory/1/edit").data)
        updated = self.save_item(1, name="Legacy liner", sku="LEG", unit="pads", additional_details="Liners")
        self.assertIn(b"Details saved.", updated.data)
        bad = self.save_item(1, name="Legacy liner", sku="LEG", unit="box")
        self.assertIn(b"Bring on-hand stock", bad.data)
        with self.app.app_context():
            self.assertEqual(db.session.get(InventoryItem, 1).unit, "pads")
            item = InventoryItem.query.filter_by(sku="CARDS").one()
            self.assertEqual((item.unit, item.additional_details), ("box", "50 sleeves per box"))

    def test_custom_unit_and_csv_compatibility(self):
        self.login(2)
        self.assertEqual(self.client.get("/admin/inventory/units").status_code, 403)
        self.assertEqual(self.client.get("/admin/inventory/new").status_code, 403)
        self.assertEqual(self.client.post("/admin/inventory/new").status_code, 403)
        self.login(1)
        response = self.client.post("/admin/inventory/units", data={
            "action": "create", "label": "Sheet/s",
        }, follow_redirects=True)
        self.assertIn(b"Unit added.", response.data)
        headers = "sku,name,unit,quantity_on_hand,reorder_level,unit_cost"
        with self.app.app_context():
            rows, errors = parse_import("inventory", headers + "\nNEW,Stock,Sheet/s,1,5,0\n")
            self.assertFalse(errors)
            saved_code = rows[0]["unit"]
            rows, errors = parse_import("inventory", headers + ",additional_details\nNEW,Stock,Pc/s,1,5,0,New detail\n")
            self.assertFalse(errors)
            self.assertEqual((rows[0]["unit"], rows[0]["additional_details"]), ("pcs", "New detail"))
        self.client.post("/admin/inventory/units", data={"action": "status", "code": saved_code, "active": "0"})
        with self.app.app_context():
            _, errors = parse_import("inventory", headers + "\nNEW,Stock,Sheet/s,1,5,0\n")
            self.assertIn("Choose an active inventory unit", errors[0])

    def test_open_orders_block_incompatible_unit_change_and_drafts_revalidate(self):
        with self.app.app_context():
            order = PurchaseOrder(reference="PO-X", supplier="Supplier", creator_id=1, status="Ordered")
            db.session.add(order)
            db.session.flush()
            db.session.add(PurchaseLine(order=order, inventory_id=2, unit="packs", quantity=8, received=0))
            db.session.commit()
            order_id = order.id
        blocked = self.save_item(2)
        self.assertIn(b"outstanding purchase quantities", blocked.data)
        with self.app.app_context():
            db.session.get(PurchaseOrder, order_id).status = "Draft"
            db.session.commit()
        self.assertIn(b"Details saved.", self.save_item(2).data)
        placed = self.client.post(f"/stock/orders/{order_id}/place", follow_redirects=True)
        self.assertIn(b"Remove and re-add the affected line", placed.data)
        with self.app.app_context():
            self.assertEqual(db.session.get(PurchaseOrder, order_id).status, "Draft")
            self.assertEqual(db.session.get(PurchaseOrder, order_id).lines[0].unit, "packs")
            self.assertEqual(db.session.get(InventoryItem, 2).unit, "box")
