import json
import os
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
import urllib.error
from unittest.mock import MagicMock, patch

os.environ.setdefault("MYSQL_PASSWORD", "test")
os.environ.setdefault("MYSQL_DATABASE", "blood_bridge")

import app as blood_bridge


class RoadDistanceTests(unittest.TestCase):
    def setUp(self):
        self.app_context = blood_bridge.app.app_context()
        self.app_context.push()

    def tearDown(self):
        blood_bridge.db.session.remove()
        self.app_context.pop()

    @staticmethod
    def response(payload):
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = json.dumps(payload).encode("utf-8")
        return response

    def hospital(self, **overrides):
        values = {
            "hospital_id": 41,
            "hospital_name": "General Hospital",
            "address": "12 Main Road",
            "city": "Mangaluru",
            "latitude": Decimal("12.8700000"),
            "longitude": Decimal("74.8400000"),
            "verified": True,
            "is_active": True,
            "review_status": "verified",
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    def test_routes_request_retrieves_only_distance_and_uses_drive_mode(self):
        with (
            patch.dict(os.environ, {"GOOGLE_MAPS_API_KEY": "demo-test-key"}),
            patch(
                "app.urllib.request.urlopen",
                return_value=self.response({"routes": [{"distanceMeters": 2500}]}),
            ) as urlopen,
        ):
            meters = blood_bridge.google_route_distance_meters(
                (12.87, 74.84), (12.88, 74.85)
            )

        self.assertEqual(meters, 2500)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header("X-goog-fieldmask"), "routes.distanceMeters")
        self.assertEqual(
            json.loads(request.data)["travelMode"],
            "DRIVE",
        )
        self.assertNotIn("duration", request.get_header("X-goog-fieldmask"))
        self.assertNotIn("duration", request.data.decode("utf-8"))

    def test_cached_distance_is_reused_when_coordinates_match(self):
        expires_at = datetime.utcnow() + timedelta(days=1)
        cached = SimpleNamespace(
            origin_latitude=Decimal("12.8700000"),
            origin_longitude=Decimal("74.8400000"),
            destination_latitude=Decimal("12.8800000"),
            destination_longitude=Decimal("74.8500000"),
            distance_meters=2500,
            expires_at=expires_at,
        )
        query = MagicMock()
        query.filter_by.return_value.first.return_value = cached
        with (
            patch.dict(os.environ, {"GOOGLE_MAPS_API_KEY": ""}),
            patch.object(blood_bridge.RoadDistanceCache, "query", query),
            patch("app.google_route_distance_meters") as route_lookup,
        ):
            meters = blood_bridge.calculate_road_distance(
                self.hospital(),
                {"latitude": 12.88, "longitude": 74.85},
                "external:bank-1",
            )

        self.assertEqual(meters, 2500)
        route_lookup.assert_not_called()

    def test_changed_coordinates_recalculate_and_replace_cached_distance(self):
        cached = SimpleNamespace(
            origin_latitude=Decimal("12.8700000"),
            origin_longitude=Decimal("74.8400000"),
            destination_latitude=Decimal("12.8800000"),
            destination_longitude=Decimal("74.8500000"),
            distance_meters=2500,
            expires_at=datetime.utcnow() + timedelta(days=1),
        )
        query = MagicMock()
        query.filter_by.return_value.first.return_value = cached
        with (
            patch.dict(os.environ, {"GOOGLE_MAPS_API_KEY": "demo-test-key"}),
            patch.object(blood_bridge.RoadDistanceCache, "query", query),
            patch(
                "app.google_route_distance_meters", return_value=4800
            ) as route_lookup,
            patch.object(blood_bridge.db.session, "flush"),
        ):
            meters = blood_bridge.calculate_road_distance(
                self.hospital(),
                {"latitude": 12.89, "longitude": 74.86},
                "external:bank-1",
            )

        self.assertEqual(meters, 4800)
        self.assertEqual(cached.distance_meters, 4800)
        self.assertEqual(float(cached.destination_latitude), 12.89)
        route_lookup.assert_called_once()

    def test_no_coordinates_returns_unavailable_without_straight_line_fallback(self):
        with (
            patch.dict(os.environ, {"GOOGLE_MAPS_API_KEY": "demo-test-key"}),
            patch(
                "app.ensure_location_coordinates",
                side_effect=[None, (12.88, 74.85)],
            ),
            patch("app.google_route_distance_meters") as route_lookup,
            self.assertLogs(blood_bridge.app.logger.name, level="WARNING") as logs,
        ):
            meters = blood_bridge.calculate_road_distance(
                self.hospital(latitude=None, longitude=None),
                {"latitude": 12.88, "longitude": 74.85},
                "external:bank-1",
            )

        self.assertIsNone(meters)
        self.assertIn("coordinates could not be resolved", logs.output[0])
        route_lookup.assert_not_called()

    def test_unavailable_route_returns_none(self):
        with (
            patch.dict(os.environ, {"GOOGLE_MAPS_API_KEY": "demo-test-key"}),
            patch(
                "app.urllib.request.urlopen",
                return_value=self.response({"routes": []}),
            ),
            self.assertLogs(blood_bridge.app.logger.name, level="WARNING") as logs,
        ):
            meters = blood_bridge.google_route_distance_meters(
                (12.87, 74.84), (12.88, 74.85)
            )

        self.assertIsNone(meters)
        self.assertIn("no usable route", logs.output[0])

    def test_missing_hospital_directory_id_logs_distance_skip(self):
        with self.assertLogs(
            blood_bridge.app.logger.name, level="WARNING"
        ) as logs:
            matches = blood_bridge.rank_blood_bank_candidates(
                [{"name": "Canara Blood", "bank_key": "external:canara"}],
                None,
            )

        self.assertIsNone(matches[0]["distance_km"])
        self.assertIn("no hospital directory ID", logs.output[0])

    def test_google_http_error_returns_unavailable(self):
        error = urllib.error.HTTPError(
            blood_bridge.GOOGLE_ROUTES_URL, 403, "forbidden", {}, None
        )
        with (
            patch.dict(os.environ, {"GOOGLE_MAPS_API_KEY": "demo-test-key"}),
            patch("app.urllib.request.urlopen", side_effect=error),
        ):
            meters = blood_bridge.google_route_distance_meters(
                (12.87, 74.84), (12.88, 74.85)
            )

        self.assertIsNone(meters)

    def test_openstreetmap_geocoding_saves_missing_coordinates(self):
        query = MagicMock()
        query.filter_by.return_value.first.return_value = None
        location = self.hospital(latitude=None, longitude=None)
        with (
            patch.object(blood_bridge.OSMGeocodeCache, "query", query),
            patch(
                "app.urllib.request.urlopen",
                return_value=self.response([{"lat": "12.87", "lon": "74.84"}]),
            ),
            patch.object(blood_bridge.db.session, "add"),
            patch.object(blood_bridge.db.session, "flush"),
        ):
            coordinates = blood_bridge.ensure_location_coordinates(location)

        self.assertEqual(coordinates, (12.87, 74.84))
        self.assertEqual(float(location.latitude), 12.87)
        self.assertEqual(float(location.longitude), 74.84)

    def test_cached_openstreetmap_coordinates_skip_repeat_lookup(self):
        cached = SimpleNamespace(
            latitude=Decimal("12.8700000"),
            longitude=Decimal("74.8400000"),
            expires_at=datetime.utcnow() + timedelta(days=1),
        )
        query = MagicMock()
        query.filter_by.return_value.first.return_value = cached
        with (
            patch.object(blood_bridge.OSMGeocodeCache, "query", query),
            patch("app.urllib.request.urlopen") as urlopen,
        ):
            coordinates = blood_bridge.osm_geocode("KMC Hospital, Mangaluru")

        self.assertEqual(coordinates, (12.87, 74.84))
        urlopen.assert_not_called()

    def test_onsite_associated_bank_ranks_first_and_external_banks_use_distance(self):
        hospital = self.hospital()
        candidates = [
            {
                "name": "Associated but external",
                "bank_key": "external:associated",
                "associated_hospital_id": hospital.hospital_id,
                "inside_hospital_premises": False,
            },
            {
                "name": "Nearby Bank",
                "bank_key": "external:nearby",
                "inside_hospital_premises": False,
            },
            {
                "name": "Slightly Closer Bank",
                "bank_key": "external:slightly-closer",
                "inside_hospital_premises": False,
            },
            {
                "name": "Onsite Bank",
                "bank_key": "local:onsite",
                "associated_hospital_id": hospital.hospital_id,
                "inside_hospital_premises": True,
            },
        ]
        distances = {
            "external:associated": 4800,
            "external:nearby": 2500,
            "external:slightly-closer": 2499,
        }
        with patch(
            "app.calculate_road_distance",
            side_effect=lambda _hospital, _bank, key: distances[key],
        ):
            matches = blood_bridge.rank_blood_bank_candidates(candidates, hospital)

        self.assertEqual(
            [match["name"] for match in matches],
            [
                "Onsite Bank",
                "Slightly Closer Bank",
                "Nearby Bank",
                "Associated but external",
            ],
        )
        self.assertTrue(matches[0]["inside_selected_hospital"])
        self.assertIn("distance_km", matches[0])
        self.assertIsNone(matches[0]["distance_km"])
        self.assertEqual(matches[1]["distance_km"], 2.5)
        self.assertEqual(matches[2]["distance_km"], 2.5)
        self.assertEqual(matches[3]["distance_km"], 4.8)
        self.assertEqual(
            matches[3]["associated_hospital_name"],
            hospital.hospital_name,
        )

    def test_public_road_distance_endpoint_returns_kilometres(self):
        hospital = self.hospital()
        bank = SimpleNamespace(
            blood_bank_id=9,
            status="active",
            inside_hospital_premises=False,
            associated_hospital_id=None,
        )
        with (
            patch(
                "app.consume_public_request_quota", return_value=(True, 900)
            ),
            patch.object(
                blood_bridge.db.session,
                "get",
                side_effect=[hospital, bank],
            ),
            patch("app.calculate_road_distance", return_value=2500),
            patch.object(blood_bridge.db.session, "commit"),
        ):
            response = blood_bridge.app.test_client().post(
                "/api/road-distance",
                json={"hospital_id": 41, "blood_bank_id": 9},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["distance_km"], 2.5)
        self.assertFalse(response.json["inside_selected_hospital"])
        self.assertNotIn("duration", response.json)
