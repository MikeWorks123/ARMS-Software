import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from io import BytesIO

from app import create_app
from app.event_expense_models import EventExpense, EventExpenseReceipt
from app.event_models import ManagedEvent
from app.event_workflow import manila_now
from app.models import Department, User, utcnow
from extensions import db


class EventExpensePagesTests(unittest.TestCase):
    def test_private_receipts_and_payments_stay_in_the_event_scope(self):
        with tempfile.TemporaryDirectory() as uploads:
            app = create_app({
                "TESTING": True, "SECRET_KEY": "event-finance-test", "SQLALCHEMY_DATABASE_URI": "sqlite://",
                "UPLOAD_FOLDER": uploads, "WTF_CSRF_ENABLED": False,
            })
            client = app.test_client()
            today = manila_now().date().isoformat()
            now = utcnow()
            with app.app_context():
                db.create_all()
                department = Department(name="Operations")
                db.session.add(department)
                db.session.flush()
                accounts = {
                    "owner": User(name="Organizer", email="owner@example.test", department_id=department.id),
                    "finance": User(name="Finance", email="finance@example.test", duty="finance"),
                    "admin": User(name="Admin", email="admin@example.test", role="admin"),
                    "other": User(name="Other", email="other@example.test"),
                }
                db.session.add_all(accounts.values())
                db.session.flush()
                for event_id in (1, 2):
                    db.session.add(ManagedEvent(
                        id=event_id, reference_no=f"EVT-{event_id}", name="=Conference", purpose="Planning",
                        venue="Hall A", venue_key="hall a", status="Approved", visibility="Private",
                        requester_id=accounts["owner"].id, department_id=department.id,
                        department_approver_id=accounts["admin"].id, starts_at=now - timedelta(days=2),
                        ends_at=now - timedelta(days=1), blocking_starts_at=now - timedelta(days=2),
                        blocking_ends_at=now - timedelta(days=1), expected_attendance=12, budget_approved=Decimal("200"),
                    ))
                db.session.commit()
                identities = {name: user.get_id() for name, user in accounts.items()}

            def login(name):
                with client.session_transaction() as session:
                    session["_user_id"] = identities[name]
                    session["_fresh"] = True

            base = "/events/1/budget-expenses"
            finance_line = {"phase": "During", "category": "Venue", "description": "Room booking",
                            "quantity": "1", "unit_cost": "180"}
            login("owner")
            self.assertEqual(client.post(base + "/budget/new_version").status_code, 303)
            self.assertEqual(client.post(base + "/lines", data=finance_line).status_code, 303)
            self.assertIn(b"Room booking", client.get(base).data)
            login("finance")
            self.assertEqual(client.get(base).status_code, 404)
            login("owner")
            self.assertEqual(client.post(base + "/budget/submit").status_code, 303)
            login("finance")
            self.assertIn(b"Approve budget", client.get(base).data)
            self.assertEqual(client.post(base + "/budget/approve").status_code, 303)
            login("owner")
            actual = dict(finance_line, unit_cost="130", incurred_on=today, vendor="Provider",
                          reference="Voucher 123", deposit_paid="30", deposit_reference="Initial confirmation")
            self.assertEqual(client.post(base + "/ledger", data=actual).status_code, 303)
            with app.app_context():
                expense_id = EventExpense.query.one().id
            expense_url = f"{base}/ledger/{expense_id}"
            file = (BytesIO(b"%PDF-1.4\nSample finance test receipt"), "receipt.pdf")
            self.assertEqual(client.post(expense_url + "/receipts", data={"file": file}).status_code, 303)
            with app.app_context():
                receipt_id = EventExpenseReceipt.query.one().id
            receipt_url = f"{base}/receipts/{receipt_id}"
            response = client.get(receipt_url)
            self.assertEqual(response.status_code, 200)
            self.assertIn("no-store", response.headers["Cache-Control"])
            response.close()
            self.assertEqual(client.get(f"/events/2/budget-expenses/receipts/{receipt_id}").status_code, 404)
            login("other")
            self.assertEqual(client.get(receipt_url).status_code, 404)
            self.assertEqual(client.get(base + "/export").status_code, 404)

            login("finance")
            self.assertEqual(client.post(expense_url + "/commit").status_code, 303)
            login("owner")
            self.assertEqual(client.post(expense_url + "/submit").status_code, 303)
            login("finance")
            self.assertEqual(client.post(expense_url + "/verify").status_code, 303)
            self.assertIn(b"unpaid verified invoices", client.get("/events/1/closeout").data)
            self.assertEqual(client.post(expense_url + "/pay", data={
                "payment_reference": "Payment 123", "paid_on": today,
            }).status_code, 303)
            report = client.get(base + "/export")
            self.assertIn(b"'=Conference", report.data)
            self.assertIn(b"130.00,130.00,30.00", report.data)
            self.assertIn(b"Payment 123", report.data)
            report.close()
            login("admin")
            self.assertEqual(client.post("/events/1/closeout", data={"note": "Reconciled"}).status_code, 303)
            self.assertIn(b"Closed with recorded actual spending", client.get("/events/1/closeout").data)
            with app.app_context():
                self.assertEqual(db.session.get(ManagedEvent, 1).actual_cost, Decimal("130.00"))
                db.session.remove()
                db.engine.dispose()
