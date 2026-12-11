import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from app import create_app
from app.fleet_models import (
    DriverDispatch, FleetDriver, FleetIncident, VehicleCloseout, VehicleMaintenanceHold,
    VehicleReturnExpense, VehicleReturnIssue,
)
from app.fleet_ops import driver_conflicts, manila_input
from app.services.fleet_dashboard import MANILA
from app.models import ServiceRequest, User, Vehicle, VehicleRequest, utcnow
from extensions import db


class FleetDispatchTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "fleet-tests",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "WTF_CSRF_ENABLED": False,
            "POWER_AUTOMATE_URL": "",
            "MS_CLIENT_ID": None,
        })

        start = (datetime.now() + timedelta(days=7)).replace(minute=0, second=0, microsecond=0)
        with self.app.app_context():
            self.addCleanup(db.engine.dispose)
            db.create_all()
            staff = User(name="Dispatcher", email="fleet@example.test", duty="fleet")
            owner = User(name="Owner", email="owner@example.test")
            admin = User(name="Admin", email="admin@example.test", role="admin")
            driver = FleetDriver(name="Named Driver", employee_no="D1")
            first_car = Vehicle(plate_number="ABC123", vehicle_name="Van", capacity=8)
            second_car = Vehicle(plate_number="ABC124", vehicle_name="Car", capacity=4)
            db.session.add_all([staff, owner, admin, driver, first_car, second_car])
            db.session.flush()
            items = []
            for index, car in enumerate((first_car, second_car), 1):
                item = ServiceRequest(reference_no=f"FLEET-{index}", request_type="vehicle", title=f"Trip {index}",
                                      requester_id=owner.id, status="Approved")
                item.vehicle_details = VehicleRequest(
                    vehicle_id=car.id, destination="Depot", purpose="Delivery", departure_at=start,
                    return_at=start + timedelta(hours=1), passengers=2, driver_required=True,
                )
                db.session.add(item)
                items.append(item)
            db.session.commit()
            self.dispatcher_id, self.owner_id, self.admin_id = staff.get_id(), owner.get_id(), admin.get_id()
            self.driver_id, self.vehicle_id = driver.id, first_car.id
            self.other_vehicle_id = second_car.id
            self.first_trip, self.second_trip = [item.id for item in items]

        self.client = self.app.test_client()
        self.sign_in(self.dispatcher_id)

    def sign_in(self, user_id):
        with self.client.session_transaction() as session:
            session["_user_id"] = user_id
            session["_fresh"] = True

    def assign(self, trip):
        return self.client.post(
            f"/fleet/dispatch/{trip}",
            data={"driver_id": self.driver_id, "reason": "Roster assignment"},
            follow_redirects=True,
        )

    def test_assignment_requires_fleet_duty_and_prevents_overlapping_trips(self):
        self.sign_in(self.owner_id)
        self.assertEqual(self.assign(self.first_trip).status_code, 403)
        self.sign_in(self.dispatcher_id)
        self.assertIn(b"Driver assignment saved", self.assign(self.first_trip).data)
        self.assertIn(b"already has a trip", self.assign(self.second_trip).data)
        with self.app.app_context():
            self.assertEqual(db.session.get(DriverDispatch, self.first_trip).driver_id, self.driver_id)
            self.assertIsNone(db.session.get(DriverDispatch, self.second_trip))
            second = db.session.get(ServiceRequest, self.second_trip)
            second.vehicle_details.departure_at += timedelta(hours=1)
            second.vehicle_details.return_at += timedelta(hours=1)
            db.session.commit()
        self.assertIn(b"Driver assignment saved", self.assign(self.second_trip).data)
        response = self.client.get(f"/fleet/drivers/{self.driver_id}")
        self.assertIn(b"FLEET-1", response.data)
        self.assertIn(b"FLEET-2", response.data)
        self.assertEqual(response.data.count(b"Dispatched"), 2)
        self.assertIn(b"Dispatched", self.client.get('/requests/vehicles/availability').data)

    def test_current_dispatch_only_applies_during_confirmed_window(self):
        self.assign(self.first_trip)
        self.assertIn(b"D1</td><td>Available", self.client.get("/fleet").data)
        self.assertIn(b"In service", self.client.get("/admin/vehicles").data)
        now = datetime.now(MANILA).replace(tzinfo=None)
        with self.app.app_context():
            item = db.session.get(ServiceRequest, self.first_trip)
            item.vehicle_details.departure_at = now - timedelta(hours=1)
            item.vehicle_details.return_at = now + timedelta(hours=1)
            db.session.commit()
        self.assertIn(b"D1</td><td>Dispatched", self.client.get("/fleet").data)
        self.assertIn(b"Dispatched", self.client.get("/admin/vehicles").data)
        self.client.post(f"/requests/{self.first_trip}/action/checkout", data={
            "person": "Fleet driver", "condition": "Ready", "mileage": "10", "version": "0",
        })
        self.assertIn(b"D1</td><td>In Progress", self.client.get("/fleet").data)
        self.assertIn(b"In Progress", self.client.get("/admin/vehicles").data)

    def test_required_roster_driver_cannot_be_bypassed_by_typing_a_name(self):
        response = self.client.post(f"/requests/{self.first_trip}/action/checkout",
                                    data={"person": "Named Driver", "mileage": "10", "condition": "OK", "version": "0"},
                                    follow_redirects=True)
        self.assertIn(b"Assign an available driver", response.data)
        with self.app.app_context():
            self.assertEqual(db.session.get(ServiceRequest, self.first_trip).status, "Approved")

    def test_deactivated_driver_cannot_check_out_a_trip(self):
        self.assign(self.first_trip)
        response = self.client.post(f"/fleet/drivers/{self.driver_id}/availability",
                                    data={"active": "0", "reason": "Unavailable"}, follow_redirects=True)
        self.assertIn(b"Driver availability saved", response.data)
        response = self.client.post(f"/requests/{self.first_trip}/action/checkout",
                                    data={"person": "Wrong name", "mileage": "10", "condition": "OK", "version": "0"},
                                    follow_redirects=True)
        self.assertIn(b"Choose an active driver", response.data)
        with self.app.app_context():
            trip = db.session.get(ServiceRequest, self.first_trip)
            self.assertEqual(trip.status, "Approved")
            self.assertEqual(trip.handovers, [])


    def test_reschedule_preserves_driver_and_original_booking_on_conflict(self):
        self.assign(self.first_trip)
        with self.app.app_context():
            first = db.session.get(ServiceRequest, self.first_trip)
            first.status = "Pending Approval"
            first.workflow_status = "Local review"
            original = first.vehicle_details.departure_at
            second = db.session.get(ServiceRequest, self.second_trip)
            second.vehicle_details.departure_at += timedelta(hours=1)
            second.vehicle_details.return_at += timedelta(hours=1)
            start, end = second.vehicle_details.departure_at, second.vehicle_details.return_at
            db.session.commit()
        self.assign(self.second_trip)
        self.sign_in(self.owner_id)
        response = self.client.post(f"/requests/{self.first_trip}/action/reschedule", data={
            "vehicle_id": self.vehicle_id, "departure_at": start.isoformat(), "return_at": end.isoformat(),
            "passengers": 2, "reason": "New times",
        }, follow_redirects=True)
        self.assertIn(b"The driver cannot cover these times", response.data)
        with self.app.app_context():
            first = db.session.get(ServiceRequest, self.first_trip)
            self.assertEqual(first.vehicle_details.departure_at, original)
            self.assertEqual(first.driver_dispatch.driver_id, self.driver_id)

    def test_assigned_driver_identity_and_odometer_are_enforced_at_handover(self):
        today = date.today()
        vehicle_url = f"/fleet/vehicles/{self.vehicle_id}"
        self.client.post(vehicle_url, data={
            "action": "service", "category": "Oil and filters", "service_date": today.isoformat(),
            "odometer": "500", "details": "Changed oil", "next_odometer": "700",
        })
        self.assign(self.first_trip)
        checkout = f"/requests/{self.first_trip}/action/checkout"
        data = {"person": "Other name", "mileage": "499", "condition": "Clear", "version": "0"}
        response = self.client.post(checkout, data=data, follow_redirects=True)
        self.assertIn(b"Checkout mileage cannot be below", response.data)
        data["mileage"] = "500"
        self.client.post(checkout, data=data, follow_redirects=True)
        with self.app.app_context():
            db.session.get(ServiceRequest, self.first_trip).handovers[0].occurred_at = utcnow() - timedelta(minutes=20)
            db.session.commit()
        self.sign_in(self.admin_id)
        self.client.post(f"/requests/{self.first_trip}/action/return", data={
            "person": "Another name", "mileage": "700", "condition": "Clear", "version": "1",
            "returned_at": manila_input(utcnow() - timedelta(minutes=1)),
        }, follow_redirects=True)
        with self.app.app_context():
            first = db.session.get(ServiceRequest, self.first_trip)
            self.assertEqual(first.status, "Completed")
            self.assertEqual([entry.person for entry in first.handovers], ["Named Driver", "Named Driver"])
        self.assertIn(b"Maintenance due", self.client.get(vehicle_url).data)

    def start_trip(self):
        self.assign(self.first_trip)
        response = self.client.post(f"/requests/{self.first_trip}/action/checkout", data={
            "person": "Dispatcher supplied name", "condition": "Good", "mileage": "500", "version": "0",
        }, follow_redirects=True)
        self.assertIn(b"In Progress", response.data)
        now = utcnow().replace(microsecond=0)
        with self.app.app_context():
            item = db.session.get(ServiceRequest, self.first_trip)
            item.handovers[0].occurred_at = now - timedelta(hours=2)
            db.session.commit()
        return now - timedelta(hours=1)

    def closeout_form(self, when):
        return {
            "returned_at": manila_input(when), "condition": "Returned with damage", "mileage": "540",
            "version": "1", "notes": "Recorded at the gate", "maintenance_required": "1",
            "expense_category": ["Fuel", "Toll"], "expense_description": ["Diesel", "Expressway"],
            "expense_amount": ["1000.25", "25.20"],
            "issue_kind": ["Damage", "Service"], "issue_description": ["Mirror crack", "Inspect alignment"],
            "issue_estimate": ["200.50", ""],
        }

    def test_closeout_rejects_non_admin_invalid_inputs_and_partial_writes(self):
        when = self.start_trip()
        url = f"/requests/{self.first_trip}/action/return"
        fields = self.closeout_form(when)
        self.assertEqual(self.client.post(url, data=fields).status_code, 403)
        self.sign_in(self.admin_id)
        for updates, message in (
            ({"returned_at": manila_input(utcnow() + timedelta(days=1))}, b"cannot be in the future"),
            ({"returned_at": manila_input(when - timedelta(hours=2))}, b"cannot be before checkout"),
            ({"mileage": "499"}, b"Return mileage must be"),
            ({"issue_estimate": ["-100", ""]}, b"valid nonnegative amount"),
            ({"expense_amount": ["3.00"]}, b"complete expense rows"),
        ):
            result = self.client.post(url, data=fields | updates)
            self.assertEqual(result.status_code, 422)
            self.assertIn(message, result.data)
            self.assertIn(b"Recorded at the gate", result.data)
        with self.app.app_context():
            item = db.session.get(ServiceRequest, self.first_trip)
            self.assertEqual(item.status, "In Progress")
            self.assertEqual(len(item.handovers), 1)
            self.assertEqual(VehicleCloseout.query.count(), 0)
            self.assertEqual(VehicleReturnExpense.query.count(), 0)
            self.assertEqual(VehicleReturnIssue.query.count(), 0)
            self.assertEqual(VehicleMaintenanceHold.query.count(), 0)

    def test_closeout_saves_actuals_releases_driver_and_requires_admin_to_clear_hold(self):
        when = self.start_trip()
        with self.app.app_context():
            scheduled_booking = db.session.get(ServiceRequest, self.second_trip)
            scheduled_booking.vehicle_details.vehicle_id = self.vehicle_id
            scheduled_booking.vehicle_details.departure_at += timedelta(hours=2)
            scheduled_booking.vehicle_details.return_at += timedelta(hours=2)
            other_date = scheduled_booking.vehicle_details.return_at + timedelta(hours=1)
            db.session.commit()

        self.sign_in(self.admin_id)
        closeout_url = f"/requests/{self.first_trip}/action/return"
        response = self.client.post(closeout_url, data=self.closeout_form(when), follow_redirects=True)
        self.assertIn(b"Completed", response.data)
        self.assertIn(b"1,025.45", response.data)
        self.assertIn(b"Mirror crack", response.data)
        self.assertEqual(self.client.post(closeout_url, data=self.closeout_form(when)).status_code, 422)
        self.assertIn(b"booking conflict", self.client.get("/requests/vehicles/availability").data)
        self.assertIn(b"Under Maintenance", self.client.get("/admin/vehicles").data)

        window = dict(departure_at=other_date.isoformat(), return_at=(other_date + timedelta(hours=1)).isoformat(),
                      passengers="2")
        options = self.client.get("/requests/vehicles/options", query_string=window).get_json()
        self.assertNotIn(self.vehicle_id, [vehicle["id"] for vehicle in options["vehicles"]])
        checkout_url = f"/requests/{self.second_trip}/action/checkout"
        result = self.client.post(checkout_url, data={
            "person": "Driver", "condition": "Good", "mileage": "540", "version": "0",
        }, follow_redirects=True)
        self.assertIn(b"Vehicle is under maintenance", result.data)
        with self.app.app_context():
            closeout = db.session.get(VehicleCloseout, self.first_trip)
            self.assertEqual(closeout.return_handover.occurred_at.replace(tzinfo=timezone.utc), when)
            self.assertEqual(closeout.return_handover.person, "Named Driver")
            self.assertEqual(closeout.expense_total, Decimal("1025.45"))
            self.assertEqual(closeout.estimated_total, Decimal("200.50"))
            self.assertIsNone(closeout.issues[1].estimate)
            past_trip = db.session.get(ServiceRequest, self.first_trip)
            self.assertIsNotNone(past_trip.driver_dispatch)
            conflicting = driver_conflicts(
                self.second_trip, past_trip.vehicle_details.departure_at, past_trip.vehicle_details.return_at
            ).filter(DriverDispatch.driver_id == self.driver_id).all()
            self.assertEqual(conflicting, [])
            db.session.get(Vehicle, self.vehicle_id).is_active = False
            db.session.commit()
        clear_url = f"/fleet/vehicles/{self.vehicle_id}/maintenance-hold/clear"
        self.sign_in(self.dispatcher_id)
        self.assertEqual(self.client.post(clear_url, data={"reason": "Ready"}).status_code, 403)
        self.sign_in(self.admin_id)
        result = self.client.post(clear_url, data={"reason": "Mirror replaced"}, follow_redirects=True)
        self.assertIn(b"Maintenance hold cleared", result.data)
        options = self.client.get("/requests/vehicles/options", query_string=window).get_json()
        self.assertNotIn(self.vehicle_id, [vehicle["id"] for vehicle in options["vehicles"]])
        with self.app.app_context():
            hold = VehicleMaintenanceHold.query.one()
            self.assertEqual(hold.cleared_reason, "Mirror replaced")
            self.assertIsNotNone(hold.cleared_at)
            self.assertFalse(db.session.get(Vehicle, self.vehicle_id).is_active)
            db.session.get(Vehicle, self.vehicle_id).is_active = True
            db.session.commit()
        options = self.client.get("/requests/vehicles/options", query_string=window).get_json()
        self.assertIn(self.vehicle_id, [vehicle["id"] for vehicle in options["vehicles"]])

    def test_service_thresholds_and_linked_incident(self):
        url = f"/fleet/vehicles/{self.vehicle_id}"
        today = date.today()
        response = self.client.post(url, data={
            "action": "service", "category": "Inspection", "service_date": (today - timedelta(days=5)).isoformat(),
            "odometer": "1000", "details": "Initial inspection", "next_date": today.isoformat(), "next_odometer": "1050",
        }, follow_redirects=True)
        self.assertIn(b"Initial inspection", response.data)
        self.assertIn(b"Maintenance due", response.data)
        response = self.client.post(url, data={
            "action": "incident", "request_id": self.first_trip, "occurred_on": today.isoformat(),
            "category": "Damage", "summary": "Damaged mirror", "details": "Replace mirror housing",
        }, follow_redirects=True)
        self.assertIn(b"Damaged mirror", response.data)
        self.assertIn(b"FLEET-1", response.data)
        with self.app.app_context():
            incident_id = FleetIncident.query.one().id
        response = self.client.post(url, data={
            "action": "resolve", "incident_id": incident_id, "resolution": "Mirror replaced",
        }, follow_redirects=True)
        self.assertIn(b"Mirror replaced", response.data)
        self.sign_in(self.owner_id)
        self.assertEqual(self.client.get(url).status_code, 403)
