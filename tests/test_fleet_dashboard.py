import unittest
from datetime import date, datetime, timedelta, timezone

from app import create_app
from app.fleet_models import FleetIncident, FleetServiceRecord
from app.models import Handover, ServiceRequest, User, Vehicle, VehicleRequest
from app.services.fleet_dashboard import fleet_metrics
from extensions import db


class FleetDashboardTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "fleet-dashboard-tests",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "POWER_AUTOMATE_URL": "",
            "MS_CLIENT_ID": None,
        })
        context = self.app.app_context()
        context.push()
        self.addCleanup(db.engine.dispose)
        self.addCleanup(context.pop)
        db.create_all()
        self.user = User(name="Administrator", email="admin@example.test", role="admin")
        self.van = Vehicle(vehicle_name="Van", plate_number="VAN123", capacity=4)
        self.other = Vehicle(vehicle_name="Car", plate_number="CAR321", capacity=4, is_active=False)
        db.session.add_all([self.user, self.van, self.other])
        db.session.flush()

    def trip(self, vehicle, reference, local_departure, status):
        item = ServiceRequest(
            request_type="vehicle", reference_no=reference, title=reference,
            status=status, requester_id=self.user.id,
        )
        item.vehicle_details = VehicleRequest(
            vehicle_id=vehicle.id, destination="Depot", purpose="Courier", passengers=1,
            departure_at=local_departure, return_at=local_departure + timedelta(hours=3),
        )
        db.session.add(item)
        db.session.flush()
        return item

    def handover(self, item, kind, when, mileage):
        db.session.add(Handover(
            request_id=item.id, actor_id=self.user.id, kind=kind,
            person="Driver", occurred_at=when, mileage=mileage,
        ))

    def test_manila_boundaries_and_trip_readings(self):
        cross_year = self.trip(self.van, "CROSS-YEAR", datetime(2026, 12, 31, 23), "Completed")
        self.handover(cross_year, "Checkout", datetime(2026, 12, 31, 15, tzinfo=timezone.utc), 1000)
        self.handover(cross_year, "Return", datetime(2026, 12, 31, 17, tzinfo=timezone.utc), 1060)
        self.trip(self.van, "BOOKED", datetime(2027, 1, 1), "Approved")
        self.trip(self.van, "CANCELLED", datetime(2027, 1, 2), "Cancelled")
        self.trip(self.van, "NEXT-YEAR", datetime(2028, 1, 1), "Approved")
        january = self.trip(self.van, "SECOND", datetime(2027, 1, 2), "Completed")
        self.handover(january, "Return", datetime(2027, 1, 2, 2, tzinfo=timezone.utc), 1080)
        february = self.trip(self.other, "OTHER", datetime(2027, 2, 1), "Completed")
        self.handover(february, "Checkout", datetime(2027, 1, 31, 16, tzinfo=timezone.utc), 490)
        self.handover(february, "Return", datetime(2027, 1, 31, 17, tzinfo=timezone.utc), 500)
        db.session.commit()

        report = fleet_metrics(2027)
        self.assertEqual(report["monthly"], {
            "booked": [2, 1] + [0] * 10,
            "completed": [2, 1] + [0] * 10,
            "hours": [2.0, 1.0] + [0.0] * 10,
            "maintenance": [0] * 12,
            "incidents": [0] * 12,
        })
        self.assertEqual(report["kpis"]["active_vehicles"], 1)
        self.assertEqual(report["kpis"]["trips_with_hours"], 2)
        self.assertEqual(report["kpis"]["trips_with_distance"], 2)
        self.assertEqual(report["kpis"]["distance_km"], 70)
        self.assertEqual(len(report["months"]), 12)
        van = fleet_metrics(2027, self.van.id)
        self.assertEqual(van["monthly"]["completed"], [2] + [0] * 11)
        self.assertEqual(van["kpis"]["distance_km"], 60)
        self.assertEqual([row["plate"] for row in van["vehicles"]], ["VAN123"])

    def test_maintenance_and_incident_filters(self):
        for vehicle, record_day in ((self.van, date(2027, 1, 1)), (self.other, date(2027, 3, 1))):
            db.session.add(FleetServiceRecord(
                vehicle_id=vehicle.id, actor_id=self.user.id,
                service_date=record_day, odometer=0, details="Inspection", category="Inspection",
            ))
            db.session.add(FleetIncident(
                vehicle_id=vehicle.id, reporter_id=self.user.id, occurred_on=record_day,
                category="Damage", summary="Mirror", details="Check mirror",
                resolved_at=datetime(2027, 3, 1, tzinfo=timezone.utc) if vehicle is self.other else None,
            ))
        db.session.commit()
        report = fleet_metrics(2027, self.other.id)
        self.assertEqual(report["kpis"]["active_vehicles"], 0)
        self.assertEqual(report["kpis"]["open_incidents"], 0)
        self.assertEqual(report["monthly"]["maintenance"], [0, 0, 1] + [0] * 9)
        self.assertEqual(report["monthly"]["incidents"], [0, 0, 1] + [0] * 9)
        all_vehicles = fleet_metrics(2027)
        self.assertEqual(all_vehicles["kpis"]["maintenance_records"], 2)
        self.assertEqual(all_vehicles["kpis"]["incidents"], 2)
        self.assertEqual(all_vehicles["kpis"]["open_incidents"], 1)
