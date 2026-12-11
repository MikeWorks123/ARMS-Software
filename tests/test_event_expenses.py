import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal

from werkzeug.exceptions import Forbidden

from app import create_app
from app.event_models import ManagedEvent
from app.event_expenses import (
    add_receipt, approved_budget_total, budget_action, expense_action, finance_totals,
    save_budget_line, save_expense, validate_event_finance_closeout,
)
from app.event_workflow import manila_now
from app.models import Department, User
from extensions import db


class EventExpenseTests(unittest.TestCase):
    def setUp(self):
        files = tempfile.TemporaryDirectory()
        self.addCleanup(files.cleanup)
        self.app = create_app({
            "TESTING": True, "SECRET_KEY": "event-finance-test", "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "UPLOAD_FOLDER": files.name,
        })
        context = self.app.app_context()
        context.push()
        self.addCleanup(context.pop)
        self.addCleanup(db.engine.dispose)
        self.addCleanup(db.session.remove)
        db.create_all()
        department = Department(name="Operations")
        db.session.add(department)
        db.session.flush()
        self.owner = User(name="Organizer", email="fin-owner@example.test", department_id=department.id)
        self.admin = User(name="Administrator", email="fin-admin@example.test", role="admin", department_id=department.id)
        self.finance = User(name="Finance reviewer", email="fin-review@example.test", duty="finance")
        db.session.add_all([self.owner, self.admin, self.finance])
        db.session.flush()
        now = manila_now()
        self.event = ManagedEvent(
            reference_no="EVT-BUDGET", name="Training", purpose="Orientation", venue="Main Office",
            venue_key="main office", starts_at=now-timedelta(days=2), ends_at=now-timedelta(days=1),
            blocking_starts_at=now-timedelta(days=2), blocking_ends_at=now-timedelta(days=1),
            expected_attendance=20, requester_id=self.owner.id, department_id=department.id,
            department_approver_id=self.admin.id, visibility="Private", status="Approved",
            budget_estimate=Decimal("125.00"), budget_approved=Decimal("125.00"),
        )
        db.session.add(self.event)
        db.session.commit()

    def expense_fields(self, **fields):
        data = {"phase": "During", "category": "Catering", "description": "Workshop meals", "amount": "100",
                "vendor": "Example Catering", "reference": "INV-101",
                "incurred_on": (manila_now().date() - timedelta(days=2)).isoformat()}
        data.update(fields)
        return data

    def test_submitted_and_approved_budgets_keep_immutable_lines(self):
        self.assertIsNone(approved_budget_total(self.event))
        line = save_budget_line(self.event, self.owner, {
            "phase": "Preparation", "category": "Venue", "description": "Room rental", "quantity": "2", "unit_cost": "50",
        })
        db.session.flush()
        first = budget_action(self.event, self.owner, "submit", {})
        self.assertEqual(first.total, Decimal("100.00"))
        with self.assertRaisesRegex(ValueError, "Create a new budget version"):
            save_budget_line(self.event, self.owner, {
                "phase": "Preparation", "category": "Venue", "description": "Edit", "quantity": "1", "unit_cost": "1",
            }, line.id)
        with self.assertRaises(Forbidden):
            budget_action(self.event, self.owner, "approve", {})
        budget_action(self.event, self.finance, "approve", {})
        self.assertEqual(approved_budget_total(self.event), Decimal("100.00"))
        replacement = budget_action(self.event, self.owner, "new_version", {"note": "Additional room capacity"})
        self.assertEqual(replacement.number, 2)
        self.assertEqual(replacement.lines[0].amount, Decimal("100.00"))
        save_budget_line(self.event, self.owner, {"phase": "During", "category": "Equipment",
                                                 "description": "Projector", "unit_cost": "25"})
        self.assertEqual(replacement.total, Decimal("125.00"))
        self.assertEqual(first.total, Decimal("100.00"))
        self.assertEqual(len(first.lines), 1)
        self.assertEqual(approved_budget_total(self.event), Decimal("100.00"))

    def test_commitment_invoice_deposit_and_payment_count_actual_once(self):
        row = save_expense(self.event, self.owner, self.expense_fields())
        expense_action(self.event, self.admin, row.id, "commit", {})
        self.assertEqual(finance_totals(self.event)["committed"], Decimal("100.00"))
        with self.assertRaisesRegex(ValueError, "Resolve the open"):
            validate_event_finance_closeout(self.event)
        save_expense(self.event, self.owner, self.expense_fields(amount="120", deposit_paid="30",
                                                                deposit_reference="DEP-101"), row.id)
        add_receipt(self.event, self.owner, row.id, original_filename="Invoice.pdf", stored_filename="finance/a.pdf",
                    byte_size=80, content_type="application/pdf")
        expense_action(self.event, self.owner, row.id, "submit", {})
        with self.assertRaises(Forbidden):
            expense_action(self.event, self.owner, row.id, "verify", {})
        with self.assertRaisesRegex(ValueError, "variance explanation"):
            expense_action(self.event, self.finance, row.id, "verify", {})
        expense_action(self.event, self.finance, row.id, "verify", {"note": "Vendor confirmed venue menu change"})
        self.assertEqual(row.unpaid_balance, Decimal("90.00"))
        self.assertEqual(finance_totals(self.event)["actual"], Decimal("120.00"))
        with self.assertRaisesRegex(ValueError, "unpaid verified invoices"):
            validate_event_finance_closeout(self.event)
        expense_action(self.event, self.admin, row.id, "pay", {
            "payment_reference": "PAY-101", "paid_on": manila_now().date().isoformat(),
        })
        totals = finance_totals(self.event)
        self.assertEqual(totals["actual"], Decimal("120.00"))
        self.assertEqual(totals["committed"], Decimal("0.00"))
        self.assertEqual(totals["paid"], Decimal("120.00"))
        self.assertEqual(totals["deposits"], Decimal("30.00"))
        self.assertEqual(validate_event_finance_closeout(self.event), Decimal("120.00"))
        self.assertEqual(self.event.actual_cost, Decimal("120.00"))

    def test_invoice_duplicates_and_unresolved_budget_guard(self):
        self.assertIsNone(validate_event_finance_closeout(self.event))
        save_budget_line(self.event, self.owner, {"phase": "Preparation", "category": "Venue",
                                                 "description": "Room rental", "unit_cost": "100"})
        with self.assertRaisesRegex(ValueError, "withdraw the open event budget version"):
            validate_event_finance_closeout(self.event)
        budget_action(self.event, self.owner, "withdraw", {"note": "Use existing approved budget"})
        line = save_expense(self.event, self.owner, self.expense_fields())
        expense_action(self.event, self.owner, line.id, "submit", {})
        duplicate = save_expense(self.event, self.owner, self.expense_fields(vendor="Example-Catering", reference="inv101"))
        with self.assertRaisesRegex(ValueError, "already uses this vendor and invoice"):
            expense_action(self.event, self.owner, duplicate.id, "submit", {})
