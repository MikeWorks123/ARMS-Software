from datetime import date, timedelta
from decimal import Decimal
import unittest

from app import create_app
from app.finance_models import AnnualBudget, CostCenter, TravelSettlement
from app.models import Department, ServiceRequest, User, utcnow
from app.services.finance import budget_totals
from extensions import db


class FinanceDeskTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test", "SQLALCHEMY_DATABASE_URI": "sqlite://",
                               "WTF_CSRF_ENABLED": False, "POWER_AUTOMATE_URL": ""})
        with self.app.app_context():
            self.addCleanup(db.engine.dispose)
            db.create_all()
            department = Department(name="Operations")
            center = CostCenter(code="OPS", name="Operations", department=department)
            hidden = CostCenter(code="OTHER", name="Other", department=Department(name="Other"))
            owner = User(name="Employee", email="employee@example.test", department=department)
            reviewer = User(name="Admin", email="admin@example.test", role="admin")
            finance = User(name="Finance", email="finance@example.test", duty="finance")
            for user in (owner, reviewer, finance):
                user.set_password("test-password")
            db.session.add_all([center, hidden, owner, reviewer, finance])
            db.session.flush()
            self.center_id, self.hidden_id, self.reviewer_id = center.id, hidden.id, reviewer.id
            self.travel_day = date.today() - timedelta(days=2)
            db.session.add(AnnualBudget(cost_center_id=center.id, year=self.travel_day.year, limit=Decimal("200")))
            db.session.commit()

    def sign_in(self, name):
        client = self.app.test_client()
        response = client.post("/auth/login", data={"email": f"{name}@example.test", "password": "test-password"})
        self.assertEqual(response.status_code, 302)
        return client

    def travel(self, client, estimate, center):
        return client.post("/requests/new/travel", data={
            "title": "Office visit", "destination": "Branch", "purpose": "Stock review",
            "departure_date": self.travel_day.isoformat(), "return_date": self.travel_day.isoformat(),
            "estimated_cost": estimate, "cost_center_id": center,
        })

    def test_budget_exception_closeout_and_payment(self):
        employee = self.sign_in("employee")
        admin = self.sign_in("admin")
        finance = self.sign_in("finance")
        self.assertEqual(self.travel(employee, "201.00", self.hidden_id).status_code, 400)
        self.assertEqual(self.travel(employee, "201.00", self.center_id).status_code, 302)
        with self.app.app_context():
            item = ServiceRequest.query.one()
            key = item.id
            stages = [step.id for step in item.review_steps]
            self.assertTrue(item.finance_required)
            self.assertEqual([step.duty for step in item.review_steps], ["admin", "finance"])
            self.assertEqual(budget_totals(self.center_id, self.travel_day.year), (201, 0))
        self.assertEqual(admin.post(f"/requests/{key}/action/decide", data={"step_id": stages[0], "decision": "Approved"}).status_code, 302)
        self.assertEqual(finance.post(f"/requests/{key}/action/decide", data={"step_id": stages[1], "decision": "Approved"}).status_code, 302)
        path = f"/requests/{key}/expenses"
        self.assertEqual(employee.get(path).status_code, 200)
        self.assertEqual(employee.post(path, data={"action": "submit", "expense_date": self.travel_day.isoformat(),
                "category": "Transport", "description": "Bus", "amount": "230.00"}).status_code, 302)
        self.assertEqual(employee.post(path, data={"action": "approve"}).status_code, 403)
        response = finance.post(path, data={"action": "approve"}, follow_redirects=True)
        self.assertIn(b"Enter a review reason", response.data)
        self.assertEqual(finance.post(path, data={"action": "return", "review_note": "Provide breakdown"}).status_code, 302)
        self.assertEqual(employee.post(path, data={"action": "submit", "expense_date": self.travel_day.isoformat(),
                "category": "Transport", "description": "Bus round trip", "amount": "225.00"}).status_code, 302)
        self.assertEqual(finance.post(path, data={"action": "approve", "review_note": "Verified fare increase"}).status_code, 302)
        self.assertEqual(finance.post(path, data={"action": "pay", "reference": "PAY-2026-01"}).status_code, 302)
        with self.app.app_context():
            self.assertEqual(TravelSettlement.query.one().status, "Paid")
            self.assertEqual(db.session.get(ServiceRequest, key).status, "Completed")
            self.assertEqual(budget_totals(self.center_id, self.travel_day.year), (0, 225))
        self.assertIn(b"Paid", finance.get("/finance/travel?status=Paid").data)
        self.assertIn(b"225.00", finance.get(f"/finance/budgets?year={self.travel_day.year}").data)

    def test_catalog_queue_and_target_snapshot(self):
        employee = self.sign_in("employee")
        admin = self.sign_in("admin")
        self.assertIn(b"Business Travel", employee.get("/services").data)
        self.assertEqual(employee.get("/work").status_code, 403)
        self.assertEqual(admin.post("/admin/service-targets", data={"kind": "travel", "hours": "48", "reason": "Admin policy"}).status_code, 302)
        self.assertEqual(self.travel(employee, "100.00", self.center_id).status_code, 302)
        with self.app.app_context():
            item = ServiceRequest.query.one()
            key = item.id
            self.assertEqual((item.due_at - item.created_at).total_seconds(), 48 * 3600)
        self.assertEqual(employee.post(f"/requests/{key}/ownership", data={}).status_code, 403)
        response = admin.post(f"/requests/{key}/ownership", data={"assignee_id": self.reviewer_id, "priority": "Urgent",
                              "reason": "Quarter end"}, follow_redirects=True)
        self.assertIn(b"Request ownership saved", response.data)
        self.assertIn(b"Office visit", admin.get("/work?owner=mine&priority=Urgent").data)
        self.assertNotIn(b"Office visit", admin.get("/work?owner=unassigned").data)
        with self.app.app_context():
            item = db.session.get(ServiceRequest, key)
            item.due_at = utcnow() - timedelta(hours=1)
            db.session.commit()
        self.assertIn(b"Overdue", admin.get("/work?due=overdue").data)
