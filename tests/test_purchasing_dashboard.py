from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest

from app import create_app
from app.models import ActivityLog, InventoryItem, User
from app.services.purchasing_dashboard import purchasing_dashboard
from app.stock_models import PurchaseLine, PurchaseOrder, StockMovement
from extensions import db


def utc(year, month, day, hour=0):
    return datetime(year, month, day, hour, tzinfo=timezone.utc)


class PurchasingDashboardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "test-only",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "UPLOAD_FOLDER": str(Path(temp.name) / "uploads"),
            "POWER_AUTOMATE_URL": "",
            "MS_CLIENT_ID": None,
        })
        with self.app.app_context():
            self.addCleanup(db.engine.dispose)
            db.create_all()
            db.session.add_all([
                User(id=1, name="Buyer", email="buyer@example.test", role="admin"),
                InventoryItem(id=1, name="Paper", sku="PP", unit="ream", quantity_on_hand=4, reorder_level=5),
                InventoryItem(id=2, name="Labels", sku="LB", unit="roll", quantity_on_hand=15, reorder_level=3),
            ])
            db.session.commit()

    def add_order(self, reference, status, created_at, placed_at, lines):
        order = PurchaseOrder(
            reference=reference, supplier="Vendor", status=status,
            creator_id=1, created_at=created_at,
        )
        db.session.add(order)
        db.session.flush()
        for item_id, unit, quantity, received in lines:
            db.session.add(PurchaseLine(
                order_id=order.id, inventory_id=item_id, unit=unit, quantity=quantity, received=received,
            ))
        if placed_at:
            db.session.add(ActivityLog(
                action="STOCK_ORDER_UPDATED", details=f"{reference}: place.", created_at=placed_at,
            ))
        return order.id

    def add_movement(self, order_id, item_id, date, quantity, kind="Purchase received"):
        db.session.add(StockMovement(
            inventory_id=item_id, order_id=order_id, kind=kind,
            on_hand_before=10, on_hand_after=10+quantity,
            reserved_before=0, reserved_after=0, reason="Shipment", occurred_at=date,
        ))

    def test_manila_placement_and_actual_receipts_with_historical_units(self):
        with self.app.app_context():
            order = self.add_order("O-1", "Partially received", utc(2026, 6, 1), utc(2026, 12, 31, 17),
                                   [(1, "box", 10, 4), (2, "roll", 3, 1)])
            old = self.add_order("O-2", "Received", utc(2026, 12, 1), None, [(1, "ream", 8, 8)])
            self.add_order("O-3", "Cancelled", utc(2027, 2, 1), None, [(1, "ream", 99, 0)])
            self.add_order("O-4", "Cancelled", utc(2027, 2, 1), utc(2027, 2, 1), [(2, "roll", 7, 0)])
            self.add_order("O-5", "Draft", utc(2027, 3, 1), None, [(1, "ream", 500, 0)])
            self.add_order("O-6", "Ordered", utc(2027, 4, 1), None, [(2, "roll", 5, 0)])
            self.add_movement(order, 1, utc(2026, 12, 31, 18), 3)
            self.add_movement(order, 1, utc(2027, 3, 1), 1)
            self.add_movement(order, 2, utc(2027, 1, 3), 1)
            self.add_movement(old, 1, utc(2026, 12, 1), 8)
            self.add_movement(None, 1, utc(2027, 3, 1), 20, kind="Manual receipt")
            db.session.commit()

            panel = purchasing_dashboard(2027)
            self.assertEqual(panel["kpis"], {
                "orders": 3, "receipts": 3, "prior_orders": 1, "prior_receipts": 1,
                "open_orders": 2, "outstanding_lines": 3, "low_stock_items": 1,
            })
            self.assertEqual(panel["created_date_fallback"], 1)
            self.assertEqual([(row["orders"], row["receipts"]) for row in panel["months"][:4]],
                             [(1, 2), (1, 0), (0, 1), (1, 0)])
            self.assertEqual(panel["years"][-2:], [
                {"label": "2026", "orders": 1, "receipts": 1},
                {"label": "2027", "orders": 3, "receipts": 3},
            ])
            rows = {(row["sku"], row["unit"]): row for row in panel["items"]}
            boxes = rows["PP", "box"]
            self.assertEqual((boxes["ordered"], boxes["received"], boxes["outstanding"], boxes["available"]),
                             (10, 4, 6, None))
            reams = rows["PP", "ream"]
            self.assertEqual((reams["ordered"], reams["prior_ordered"], reams["prior_received"], reams["available"]),
                             (0, 8, 8, 4))
            rolls = rows["LB", "roll"]
            self.assertEqual((rolls["ordered"], rolls["received"], rolls["outstanding"]), (15, 1, 7))
            self.assertEqual(panel["item_monthly"], [])
            json.dumps(panel)

            item_panel = purchasing_dashboard(2027, item_id=1, compare=False)
            self.assertIsNone(item_panel["prior_year"])
            self.assertEqual(item_panel["kpis"]["orders"], 1)
            self.assertEqual(item_panel["kpis"]["receipts"], 2)
            self.assertEqual(item_panel["kpis"]["open_orders"], 1)
            self.assertEqual([row["unit"] for row in item_panel["item_monthly"]], ["box", "ream"])
            self.assertEqual(item_panel["item_monthly"][0]["months"][0]["received"], 3)
            self.assertIsNone(item_panel["item_monthly"][0]["months"][0]["prior_received"])
