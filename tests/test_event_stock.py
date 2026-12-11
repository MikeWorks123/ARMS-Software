from datetime import timedelta
import unittest

from werkzeug.datastructures import MultiDict

from app import create_app
from app.event_models import ManagedEvent
from app.event_stock import (
    add_event_line, check_event_closeout, essential_items_pending, move_line, release_event_stock,
    replace_event_lines, reserve_event_stock, source_wishlist, wishlist_review,
)
from app.inventory_units import change_inventory_unit
from app.models import Department, InventoryItem, User, utcnow
from app.stock_models import PurchaseLine, PurchaseOrder, StockMovement
from extensions import db


class EventStockTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "event-stock-test",
                               "SQLALCHEMY_DATABASE_URI": "sqlite://", "UPLOAD_FOLDER": "uploads"})
        context = self.app.app_context()
        context.push()
        self.addCleanup(context.pop)
        db.create_all()
        dept = Department(name="Operations")
        self.admin = User(name="Admin", email="admin@example.test", role="admin")
        self.approver = User(name="Manager", email="manager@example.test", department=dept, duty="manager")
        self.person = User(name="Organizer", email="organizer@example.test", department=dept)
        self.stock = InventoryItem(name="Tripod", quantity_on_hand=6, unit="pcs", is_active=True)
        db.session.add_all([self.admin, self.approver, self.person, self.stock])
        db.session.commit()

    def event(self, number):
        start = utcnow() + timedelta(days=5)
        end = start + timedelta(hours=2)
        event = ManagedEvent(
            reference_no=f"EV-TEST-{number}", name="Equipment briefing", purpose="Training",
            venue=f"Training Room {number}", venue_key=f"training room {number}",
            starts_at=start, ends_at=end, blocking_starts_at=start, blocking_ends_at=end,
            expected_attendance=20, requester=self.person, department=self.person.department,
            department_approver=self.approver, visibility="Company", status="Approved",
        )
        db.session.add(event)
        db.session.flush()
        return event

    def test_partial_shortage_and_normal_stock_share_reservations(self):
        event, competing = self.event(1), self.event(2)
        first = add_event_line(event, inventory_id=self.stock.id, quantity=10, essential=True)
        second = add_event_line(competing, inventory_id=self.stock.id, quantity=1, essential=True)
        self.assertEqual(first.wishlist.quantity, 4)
        self.assertEqual(self.stock.available_quantity, 6)
        reserve_event_stock(event, self.admin)
        reserve_event_stock(competing, self.admin)
        db.session.commit()
        self.assertEqual(first.reserved, 6)
        self.assertEqual(first.wishlist.quantity, 4)
        self.assertEqual(second.reserved, 0)
        self.assertEqual(second.wishlist.quantity, 1)
        self.assertEqual(self.stock.available_quantity, 0)
        self.assertEqual(essential_items_pending(event), [first])
        self.assertEqual(StockMovement.query.filter_by(kind="Reserved").count(), 1)

    def test_cancel_releases_unissued_and_return_reconciles_pickup(self):
        event = self.event(1)
        line = add_event_line(event, inventory_id=self.stock.id, quantity=8, reusable=True)
        reserve_event_stock(event, self.admin)
        move_line(event, line, "pickup", {"quantity": "4"}, self.admin)
        db.session.flush()
        with self.assertRaisesRegex(ValueError, "returns or write-offs"):
            check_event_closeout(event)
        release_event_stock(event, cancel=True)
        event.status = "Cancelled"
        db.session.commit()
        self.assertEqual(line.reserved, 0)
        self.assertEqual(line.outstanding, 4)
        self.assertEqual(line.wishlist.status, "Cancelled")
        self.assertEqual(self.stock.available_quantity, 2)
        move_line(event, line, "return", {"quantity": "3"}, self.admin)
        move_line(event, line, "write_off", {"quantity": "1", "note": "Broken hinge"}, self.admin)
        db.session.commit()
        check_event_closeout(event)
        self.assertEqual(self.stock.available_quantity, 5)
        self.assertEqual(line.outstanding, 0)

    def test_wishlist_requires_approval_before_sourcing_and_tracks_fulfillment(self):
        event = self.event(1)
        line = add_event_line(event, description="Phone tripod", quantity=3, desired_unit="Pc/s", essential=True)
        db.session.flush()
        with self.assertRaisesRegex(ValueError, "must approve"):
            source_wishlist(event, line, {"substitute": str(self.stock.id)}, self.admin)
        po = PurchaseOrder(reference="PO-TEST", supplier="Local supplier", status="Received", creator_id=self.admin.id)
        db.session.add(po)
        db.session.flush()
        db.session.add(PurchaseLine(order=po, inventory_id=self.stock.id, unit="pcs", quantity=3, received=3))
        wishlist_review(event, line, "approve", {}, self.admin)
        source_wishlist(event, line, {"substitute": str(self.stock.id), "purchase_order": str(po.id)}, self.admin)
        reserve_event_stock(event, self.admin)
        db.session.commit()
        self.assertEqual(line.wishlist.status, "Fulfilled")
        self.assertEqual(line.wishlist.purchase_order_id, po.id)
        self.assertFalse(essential_items_pending(event))

    def test_revising_inventory_after_pickup_and_unit_change_are_blocked(self):
        event = self.event(1)
        line = add_event_line(event, inventory_id=self.stock.id, quantity=6, reusable=True)
        reserve_event_stock(event, self.admin)
        move_line(event, line, "pickup", {"quantity": "6"}, self.admin)
        db.session.flush()
        with self.assertRaisesRegex(ValueError, "after items have been picked up"):
            replace_event_lines(event, MultiDict())
        with self.assertRaisesRegex(ValueError, "outstanding event stock"):
            change_inventory_unit(self.stock, "box")