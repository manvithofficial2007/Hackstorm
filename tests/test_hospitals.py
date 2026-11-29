import os
import tempfile
import unittest
import urllib.error
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("MYSQL_PASSWORD", "test")
os.environ.setdefault("MYSQL_DATABASE", "blood_bridge")

import app as blood_bridge
import import_mangalore_hospitals as hospital_importer


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class HospitalDirectoryTests(unittest.TestCase):
    def setUp(self):
        self.client = blood_bridge.app.test_client()

    def test_public_directory_returns_cached_city_results(self):
        hospital = SimpleNamespace(
            hospital_id=7,
            hospital_name="Mangaluru General Hospital",
            district="Dakshina Kannada",
            state="Karnataka",
            city="Mangaluru",
            locality="Hampankatta",
            street="Main Road",
            address="Main Road, Mangaluru",
            phone=None,
            pincode="575001",
            website=None,
            latitude=12.87,
            longitude=74.84,
            source="OpenStreetMap",
            last_synced_at=None,
        )
        query = MagicMock()
        query.filter.return_value.order_by.return_value.all.return_value = [hospital]
        sync_state = SimpleNamespace(
            city="Mangaluru",
            status="succeeded",
            last_attempt_at=None,
            last_synced_at=None,
            last_error=None,
            total_discovered=1,
            new_hospitals=1,
            updated_records=0,
            duplicates_skipped=0,
        )
        with (
            blood_bridge.app.app_context(),
            patch.object(blood_bridge.Hospital, "query", query),
            patch("hospital_sync.trigger_hospital_sync", return_value=True),
            patch("hospital_sync.get_sync_state", return_value=sync_state),
        ):
            response = self.client.get("/api/hospitals?city=Mangaluru")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json["hospitals"]), 1)
        self.assertEqual(response.json["hospitals"][0]["id"], 7)
        self.assertEqual(
            response.json["hospitals"][0]["hospital_name"],
            "Mangaluru General Hospital",
        )
        query.filter.assert_called_once()

    def test_city_directory_exposes_only_four_supported_cities(self):
        response = self.client.get("/api/cities")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [city["display_name"] for city in response.json],
            ["Mangalore", "Bengaluru", "Mysore", "Udupi"],
        )
        self.assertTrue(all(city["enabled"] for city in response.json))

    def test_public_directory_rejects_missing_or_invalid_city(self):
        self.assertEqual(self.client.get("/api/hospitals").status_code, 400)
        self.assertEqual(
            self.client.get("/api/hospitals?city=Unknown").status_code, 400
        )

    def test_future_city_directory_is_coming_soon_without_syncing(self):
        # All four cities are now enabled. An unrecognised city value should
        # still return 400 (not 200 with a "coming_soon" sync state).
        response = self.client.get("/api/hospitals?city=UnknownCity")
        self.assertEqual(response.status_code, 400)

    def test_first_mangaluru_directory_access_triggers_background_sync(self):
        query = MagicMock()
        query.filter.return_value.order_by.return_value.all.return_value = []
        sync_state = SimpleNamespace(
            city="Mangaluru",
            status="syncing",
            last_attempt_at=utc_now(),
            last_synced_at=None,
            last_error=None,
            total_discovered=0,
            new_hospitals=0,
            updated_records=0,
            duplicates_skipped=0,
        )
        with (
            blood_bridge.app.app_context(),
            patch.object(blood_bridge.Hospital, "query", query),
            patch("hospital_sync.trigger_hospital_sync", return_value=True) as trigger,
            patch("hospital_sync.get_sync_state", return_value=sync_state),
        ):
            response = self.client.get("/api/hospitals?city=Mangalore")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["sync"]["status"], "syncing")
        trigger.assert_called_once_with()

    def test_hospital_management_requires_existing_admin_authentication(self):
        response = self.client.get("/api/admin/hospitals")
        self.assertEqual(response.status_code, 401)

    def test_hospital_sync_endpoint_requires_admin_authentication(self):
        response = self.client.post("/api/admin/hospitals/sync", json={})
        self.assertEqual(response.status_code, 401)

    def test_admin_can_trigger_background_sync(self):
        admin = SimpleNamespace(user_id=1, role="admin", account_status="active")
        state = SimpleNamespace(
            city="Mangaluru",
            status="syncing",
            last_attempt_at=utc_now(),
            last_synced_at=None,
            last_error=None,
            total_discovered=0,
            new_hospitals=0,
            updated_records=0,
            duplicates_skipped=0,
        )
        with blood_bridge.app.app_context():
            token = blood_bridge.create_access_token(identity="1")
        with (
            patch("app.current_user", return_value=admin),
            patch("hospital_sync.trigger_hospital_sync", return_value=True) as trigger,
            patch("hospital_sync.get_sync_state", return_value=state),
        ):
            response = self.client.post(
                "/api/admin/hospitals/sync",
                json={},
                headers={"Authorization": f"Bearer {token}"},
            )

        self.assertEqual(response.status_code, 202)
        self.assertTrue(response.json["started"])
        trigger.assert_called_once_with(force=True)

    def test_admin_cannot_manually_create_hospital_records(self):
        response = self.client.post("/api/admin/hospitals", json={})
        self.assertEqual(response.status_code, 405)

    def test_request_rejects_malformed_hospital_id(self):
        with patch("app.consume_public_request_quota", return_value=(True, 900)):
            response = self.client.post(
                "/api/blood-requests",
                json={
                    "patient_age": 34,
                    "units_required": 2,
                    "hospital_id": "not-an-id",
                },
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json["message"], "Select a valid hospital.")

    def test_public_hospital_detail_returns_only_active_directory_records(self):
        base = dict(
            hospital_id=19,
            hospital_name="Mangaluru General",
            district="Dakshina Kannada",
            state="Karnataka",
            city="Mangaluru",
            locality=None,
            street=None,
            address=None,
            phone=None,
            pincode=None,
            website=None,
            latitude=None,
            longitude=None,
            source="OpenStreetMap",
            last_synced_at=None,
        )
        # Active and verified → visible
        active_hospital = SimpleNamespace(verified=True, is_active=True, review_status="verified", **base)
        with patch.object(blood_bridge.db.session, "get", return_value=active_hospital):
            response = self.client.get("/api/hospitals/19")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["hospital_name"], "Mangaluru General")

        # Deactivated → hidden (404)
        inactive_hospital = SimpleNamespace(verified=True, is_active=False, review_status="verified", **base)
        with patch.object(blood_bridge.db.session, "get", return_value=inactive_hospital):
            inactive_response = self.client.get("/api/hospitals/19")
        self.assertEqual(inactive_response.status_code, 404)

    def test_request_rejects_unverified_hospital_selection(self):
        hospital = SimpleNamespace(
            hospital_id=9,
            hospital_name="Pending Hospital",
            district="Dakshina Kannada",
            verified=False,
            is_active=False,
            review_status="pending",
        )
        with (
            patch("app.consume_public_request_quota", return_value=(True, 900)),
            patch.object(blood_bridge.db.session, "get", return_value=hospital),
        ):
            response = self.client.post(
                "/api/blood-requests",
                json={
                    "patient_age": 34,
                    "units_required": 2,
                    "hospital_id": 9,
                    "city": "Mangaluru",
                },
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn("selected city", response.json["message"])

    def test_request_saves_trusted_directory_details_not_submitted_details(self):
        hospital = SimpleNamespace(
            hospital_id=19,
            hospital_name="Verified Hospital",
            district="Dakshina Kannada",
            city="Mangaluru",
            address="Trusted hospital address",
            pincode="575001",
            verified=True,
            is_active=True,
            review_status="verified",
        )
        challenge = SimpleNamespace(
            email="attender@example.com",
            challenge_id="verified-challenge",
            verified_at=utc_now(),
            expires_at=utc_now() + timedelta(minutes=5),
            consumed_at=None,
        )
        execute_result = MagicMock()
        execute_result.scalar_one_or_none.return_value = challenge
        added = []
        payload = {
            "patient_name": "Patient",
            "patient_age": 34,
            "patient_gender": "female",
            "blood_group": "O+",
            "units_required": 2,
            "required_by": (date.today() + timedelta(days=1)).isoformat(),
            "hospital_id": 19,
            "hospital_name": "Untrusted submitted name",
            "hospital_address": "Untrusted submitted address",
            "pincode": "000000",
            "city": "Mangaluru",
            "attender_name": "Attender",
            "attender_phone": "9876543210",
            "attender_email": "attender@example.com",
            "email_otp_challenge_id": "verified-challenge",
            "purpose": "surgery",
        }
        with (
            blood_bridge.app.app_context(),
            patch("app.consume_public_request_quota", return_value=(True, 900)),
            patch.object(blood_bridge.db.session, "get", return_value=hospital),
            patch(
                "app.lifelink_blood_bank_candidates",
                return_value=[],
            ),
            patch(
                "app.blood_bank_candidates_for_request",
                return_value=[
                    {"name": "Bank", "stock_is_recent": True}
                ],
            ),
            patch.object(blood_bridge.db.session, "add", side_effect=added.append),
            patch.object(blood_bridge.db.session, "execute", return_value=execute_result),
            patch.object(blood_bridge.db.session, "flush"),
            patch.object(blood_bridge.db.session, "commit"),
        ):
            response = self.client.post("/api/blood-requests", json=payload)

        self.assertEqual(response.status_code, 201)
        saved = added[0]
        self.assertEqual(saved.hospital_id, 19)
        self.assertEqual(saved.hospital_name, "Verified Hospital")
        self.assertEqual(saved.hospital_address, "Trusted hospital address")
        self.assertEqual(saved.pincode, "575001")
        self.assertEqual(saved.city, "Mangaluru")

    def test_admin_can_activate_and_deactivate_a_hospital(self):
        """Activate sets verified+review_status+is_active in a single step.
        Deactivate clears is_active only, preserving the verified status."""
        hospital = SimpleNamespace(
            hospital_id=2,
            hospital_name="Hospital",
            district="Dakshina Kannada",
            city="Mangaluru",
            locality=None,
            street=None,
            state="Karnataka",
            address=None,
            phone=None,
            pincode=None,
            website=None,
            latitude=None,
            longitude=None,
            source="OpenStreetMap",
            last_synced_at=None,
            osm_id=100,
            osm_type="node",
            verified=False,
            is_active=False,
            review_status="pending",
            updated_at=None,
        )
        admin = SimpleNamespace(user_id=1, role="admin", account_status="active")
        with blood_bridge.app.app_context():
            token = blood_bridge.create_access_token(identity="1")
        headers = {"Authorization": f"Bearer {token}"}
        with (
            patch("app.current_user", return_value=admin),
            patch.object(blood_bridge.db.session, "get", return_value=hospital),
            patch.object(blood_bridge.db.session, "commit"),
        ):
            # Single activate step — also marks as verified
            activated = self.client.patch(
                "/api/admin/hospitals/2",
                json={"action": "activate"},
                headers=headers,
            )
            self.assertEqual(activated.status_code, 200)
            self.assertTrue(hospital.is_active)
            self.assertTrue(hospital.verified)
            self.assertEqual(hospital.review_status, "verified")

            # Deactivate — hides from patients, keeps verified flag
            deactivated = self.client.patch(
                "/api/admin/hospitals/2",
                json={"action": "deactivate"},
                headers=headers,
            )

        self.assertEqual(deactivated.status_code, 200)
        self.assertFalse(hospital.is_active)
        self.assertTrue(hospital.verified)   # verified status preserved
        self.assertEqual(hospital.review_status, "verified")

        # Confirm verify/reject actions are no longer accepted
        with (
            patch("app.current_user", return_value=admin),
            patch.object(blood_bridge.db.session, "get", return_value=hospital),
        ):
            for forbidden_action in ("verify", "reject"):
                resp = self.client.patch(
                    "/api/admin/hospitals/2",
                    json={"action": forbidden_action},
                    headers=headers,
                )
                self.assertEqual(resp.status_code, 400, f"action={forbidden_action!r} should be rejected")


class HospitalImportTests(unittest.TestCase):
    def test_parser_keeps_only_named_hospital_elements_and_available_fields(self):
        records = hospital_importer.parse_osm_hospitals(
            [
                {
                    "type": "node",
                    "id": 123,
                    "lat": 12.87,
                    "lon": 74.84,
                    "tags": {
                        "amenity": "hospital",
                        "name": "  City Hospital ",
                        "addr:street": "Market Road",
                        "addr:suburb": "Hampankatta",
                        "addr:postcode": "575001",
                        "contact:phone": "0824-111111",
                    },
                },
                {
                    "type": "node",
                    "id": 124,
                    "tags": {"amenity": "clinic", "name": "Clinic"},
                },
                {
                    "type": "way",
                    "id": 125,
                    "tags": {"healthcare": "hospital"},
                },
            ]
        )

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["hospital_name"], "City Hospital")
        self.assertEqual(records[0]["address"], "Market Road, Hampankatta, 575001")
        self.assertEqual(records[0]["phone"], "0824-111111")
        self.assertIsNone(records[0]["website"])
        self.assertFalse(records[0]["verified"])
        self.assertFalse(records[0]["is_active"])

    def test_overpass_429_retries_and_uses_retry_after(self):
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = b'{"elements":[]}'
        rate_limit = urllib.error.HTTPError(
            hospital_importer.OVERPASS_URL,
            429,
            "Too Many Requests",
            {"Retry-After": "2"},
            None,
        )
        opener = MagicMock(side_effect=[rate_limit, response])
        sleeps = []

        elements = hospital_importer.query_overpass(opener=opener, sleeper=sleeps.append)

        self.assertEqual(elements, [])
        self.assertEqual(opener.call_count, 2)
        self.assertEqual(sleeps, [2.0])

    def test_sync_accepts_city_radius_results_without_boundary_elements(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "overpass.json"
            hospital = {
                "type": "node",
                "id": 8,
                "lat": 12.87,
                "lon": 74.84,
                "tags": {"amenity": "hospital", "name": "Mangaluru Hospital"},
            }
            with (
                patch.object(
                    hospital_importer,
                    "query_overpass",
                    return_value=[hospital],
                )
            ):
                records, used_cache = hospital_importer.get_import_records(
                    refresh=True,
                    cache_path=cache_path,
                )
            self.assertFalse(used_cache)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["hospital_name"], "Mangaluru Hospital")
            self.assertTrue(cache_path.exists())

    def test_import_helpers_preserve_existing_nonempty_fields(self):
        existing = SimpleNamespace(
            hospital_name="City Hospital",
            address="Market Road",
            locality="Hampankatta",
            state=None,
            city="Mangaluru",
            street=None,
            phone="0824-111111",
            pincode=None,
            website=None,
            latitude=None,
            longitude=None,
        )
        incoming = {
            "hospital_name": "City Hospital",
            "address": "New Address",
            "locality": "Hampankatta",
            "state": "Karnataka",
            "city": "Mangaluru",
            "street": "Market Road",
            "phone": "9999999999",
            "pincode": "575001",
            "website": None,
            "latitude": 12.87,
            "longitude": 74.84,
        }

        self.assertTrue(hospital_importer.same_hospital(existing, incoming))
        missing = hospital_importer.missing_import_fields(existing, incoming)
        self.assertEqual(
            missing,
            {
                "state": "Karnataka",
                "street": "Market Road",
                "pincode": "575001",
                "latitude": 12.87,
                "longitude": 74.84,
            },
        )

    def test_dry_run_does_not_add_or_commit_database_records(self):
        query = MagicMock()
        query.filter.return_value.all.return_value = []
        record = {
            "hospital_name": "New Hospital",
            "district": "Dakshina Kannada",
            "state": "Karnataka",
            "city": "Mangaluru",
            "locality": None,
            "street": None,
            "address": None,
            "phone": None,
            "pincode": None,
            "website": None,
            "latitude": None,
            "longitude": None,
            "osm_id": 555,
            "osm_type": "node",
            "source": "OpenStreetMap",
            "verified": False,
            "is_active": False,
            "review_status": "pending",
            "last_synced_at": None,
        }
        with (
            blood_bridge.app.app_context(),
            patch(
                "sqlalchemy.inspect",
                return_value=SimpleNamespace(
                    get_table_names=lambda: {"hospitals"}
                ),
            ),
            patch.object(blood_bridge.Hospital, "query", query),
            patch.object(blood_bridge.db.session, "add_all") as add_all,
            patch.object(blood_bridge.db.session, "commit") as commit,
            patch.object(blood_bridge.db.session, "rollback") as rollback,
        ):
            summary = hospital_importer.import_records([record], commit=False)

        self.assertEqual(summary["inserted"], 1)
        add_all.assert_not_called()
        commit.assert_not_called()
        rollback.assert_called_once()

    def test_new_osm_records_are_immediately_available_to_requesters(self):
        query = MagicMock()
        query.filter.return_value.all.return_value = []
        record = {
            "hospital_name": "New Hospital",
            "district": "Dakshina Kannada",
            "state": "Karnataka",
            "city": "Mangaluru",
            "locality": None,
            "street": None,
            "address": None,
            "phone": None,
            "pincode": None,
            "website": None,
            "latitude": None,
            "longitude": None,
            "osm_id": 556,
            "osm_type": "node",
            "source": "OpenStreetMap",
            "verified": False,
            "is_active": False,
            "review_status": "pending",
        }
        added = []
        with (
            blood_bridge.app.app_context(),
            patch(
                "sqlalchemy.inspect",
                return_value=SimpleNamespace(
                    get_table_names=lambda: {"hospitals"}
                ),
            ),
            patch.object(blood_bridge.Hospital, "query", query),
            patch.object(blood_bridge.db.session, "add_all", side_effect=added.extend),
            patch.object(blood_bridge.db.session, "commit"),
            patch.object(blood_bridge.db.session, "rollback"),
        ):
            summary = hospital_importer.import_records([record], commit=True)

        self.assertEqual(summary["inserted"], 1)
        self.assertTrue(added[0].verified)
        self.assertTrue(added[0].is_active)
        self.assertEqual(added[0].review_status, "verified")
        self.assertIsNotNone(added[0].last_synced_at)


class HospitalSyncTests(unittest.TestCase):
    def test_sync_trigger_runs_in_a_background_thread(self):
        import hospital_sync

        with (
            patch("hospital_sync._claim_sync", return_value=True),
            patch("hospital_sync.threading.Thread") as thread,
            blood_bridge.app.app_context(),
        ):
            started = hospital_sync.trigger_hospital_sync(force=True)

        self.assertTrue(started)
        thread.assert_called_once()
        thread.return_value.start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
