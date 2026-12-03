import unittest
from datetime import date, datetime, timedelta

from app import create_app
from app.fleet_models import DriverDispatch, FleetDriver, FleetIncident
from app.models import ServiceRequest, User, Vehicle, VehicleRequest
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
            driver = FleetDriver(name="Named Driver", employee_no="D1")
            first_car = Vehicle(plate_number="ABC123", vehicle_name="Van", capacity=8)
            second_car = Vehicle(plate_number="ABC124", vehicle_name="Car", capacity=4)
            db.session.add_all([staff, owner, driver, first_car, second_car])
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
            self.dispatcher_id, self.owner_id = staff.get_id(), owner.get_id()
            self.driver_id, self.vehicle_id = driver.id, first_car.id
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
        self.client.post(f"/requests/{self.first_trip}/action/return", data={
            "person": "Another name", "mileage": "700", "condition": "Clear", "version": "1",
        }, follow_redirects=True)
        with self.app.app_context():
            first = db.session.get(ServiceRequest, self.first_trip)
            self.assertEqual(first.status, "Completed")
            self.assertEqual([entry.person for entry in first.handovers], ["Named Driver", "Named Driver"])
        self.assertIn(b"Maintenance due", self.client.get(vehicle_url).data)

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
