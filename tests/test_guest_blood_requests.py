import json
import os
import unittest
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("MYSQL_PASSWORD", "test")
os.environ.setdefault("MYSQL_DATABASE", "blood_bridge")

import app as blood_bridge


class GuestBloodRequestTests(unittest.TestCase):
    def setUp(self):
        self.client = blood_bridge.app.test_client()

    def test_deduplicate_blood_bank_candidates_preserves_distinct_banks(self):
        candidates = [
            {
                "name": "kmcbloodbank",
                "city": "Mangaluru",
                "associated_hospital_name": None,
                "_dedupe_key": "kmc",
            },
            {
                "name": "KMC Blood Centre",
                "city": "Mangaluru",
                "associated_hospital_name": "KMC Hospital",
                "_dedupe_key": "kmc",
            },
            {
                "name": "Canara Blood Bank",
                "city": "Mangaluru",
                "contact": "9876543210",
                "_dedupe_key": "email:canara@example.com",
            },
        ]

        matches = blood_bridge.deduplicate_blood_bank_candidates(candidates)

        self.assertEqual(
            [match["name"] for match in matches],
            ["kmcbloodbank", "Canara Blood Bank"],
        )
        self.assertTrue(all("_dedupe_key" not in match for match in matches))

    def valid_payload(self):
        return {
            "patient_name": "Patient",
            "patient_age": 34,
            "patient_gender": "female",
            "blood_group": "O+",
            "units_required": 2,
            "required_by": (date.today() + timedelta(days=1)).isoformat(),
            "hospital_name": "City Hospital",
            "hospital_address": "12 Main Road",
            "pincode": "560001",
            "city": "Bengaluru",
            "attender_name": "Attender",
            "attender_phone": "9876543210",
            "attender_email": "attender@example.com",
            "email_otp_challenge_id": "verified-challenge",
            "purpose": "surgery",
            "notes": "Urgent",
        }

    def verified_email_challenge(self):
        return SimpleNamespace(
            email="attender@example.com",
            challenge_id="verified-challenge",
            verified_at=datetime.utcnow(),
            expires_at=datetime.utcnow() + timedelta(minutes=5),
            consumed_at=None,
        )

    def test_lifelink_lookup_uses_public_get_endpoints_and_returns_bank_contact(self):
        def response(payload):
            mocked_response = MagicMock()
            mocked_response.__enter__.return_value = mocked_response
            mocked_response.read.return_value = json.dumps(payload).encode("utf-8")
            return mocked_response

        with (
            patch.dict(
                os.environ,
                {
                    "LIFELINK_BASE_URLS": "",
                    "LIFELINK_BASE_URL": "http://192.168.1.25:5001",
                    "LIFELINK_API_SECRET": "test-lifelink-secret",
                },
            ),
            patch(
                "app.urllib.request.urlopen",
                side_effect=[
                    response(
                        {
                            "success": True,
                            "blood_group": "O+",
                            "city": "Mangaluru",
                            "total_available_units": 5,
                            "blood_bank": {
                                "name": "Demo Blood Bank",
                                "city": "Mangaluru",
                            },
                        }
                    ),
                    response(
                        {
                            "success": True,
                            "blood_bank": {
                                "phone": "9876543210",
                                "address": "Central Road",
                                "pincode": "575001",
                            },
                        }
                    ),
                ],
            ) as urlopen,
        ):
            matches = blood_bridge.lifelink_blood_bank_candidates("O+", "Mangaluru", 2)

        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["name"], "Demo Blood Bank")
        self.assertEqual(matches[0]["contact"], "9876543210")
        self.assertEqual(matches[0]["reported_units"], 5)
        availability_request = urlopen.call_args_list[0].args[0]
        self.assertIn("blood_group=O%2B", availability_request.full_url)
        self.assertIsNone(availability_request.get_header("Authorization"))
        profile_request = urlopen.call_args_list[1].args[0]
        self.assertIsNone(profile_request.get_header("Authorization"))

    def test_lifelink_lookup_queries_all_configured_base_urls(self):
        def response(payload):
            mocked_response = MagicMock()
            mocked_response.__enter__.return_value = mocked_response
            mocked_response.read.return_value = json.dumps(payload).encode("utf-8")
            return mocked_response

        def availability(name, units):
            return {
                "success": True,
                "blood_group": "A+",
                "city": "Mangaluru",
                "total_available_units": units,
                "blood_bank": {"name": name, "city": "Mangaluru"},
            }

        def profile(name, phone):
            return {
                "success": True,
                "blood_bank": {"blood_bank_name": name, "phone": phone},
            }
        base_urls = [
            "http://127.0.0.1:5001",
            "http://127.0.0.1:5002",
        ]

        with (
            patch.dict(
                os.environ,
                {
                    "LIFELINK_BASE_URLS": ";".join(base_urls),
                    "LIFELINK_BASE_URL": "http://127.0.0.1:5003",
                },
            ),
            patch(
                "app.urllib.request.urlopen",
                side_effect=[
                    response(availability("Bank One", 2)),
                    response(profile("Bank One", "1111111111")),
                    response(availability("Bank Two", 1)),
                    response(profile("Bank Two", "2222222222")),
                ],
            ) as urlopen,
        ):
            matches = blood_bridge.lifelink_blood_bank_candidates(
                "A+", "Mangaluru", 1
            )

        self.assertEqual([match["name"] for match in matches], ["Bank One", "Bank Two"])
        self.assertEqual(
            [call.args[0].full_url for call in urlopen.call_args_list],
            [
                "http://127.0.0.1:5001/api/v1/inventory/availability?blood_group=A%2B&city=Mangalore",
                "http://127.0.0.1:5001/api/v1/blood-bank/profile",
                "http://127.0.0.1:5002/api/v1/inventory/availability?blood_group=A%2B&city=Mangalore",
                "http://127.0.0.1:5002/api/v1/blood-bank/profile",
            ],
        )

    def test_lifelink_uses_configured_production_service_without_a_secret(self):
        mocked_response = MagicMock()
        mocked_response.__enter__.return_value = mocked_response
        mocked_response.read.return_value = b'{"success": true}'
        with (
            patch.dict(
                os.environ,
                {
                    "LIFELINK_BASE_URL": "https://lifelink-blood-bank.onrender.com",
                    "LIFELINK_BASE_URLS": "",
                    "LIFELINK_API_SECRET": "",
                },
            ),
            patch("app.urllib.request.urlopen", return_value=mocked_response) as urlopen,
        ):
            payload = blood_bridge.lifelink_api_json(
                "inventory/availability",
                {"blood_group": "O+", "city": "Mangaluru"},
            )

        self.assertTrue(payload["success"])
        self.assertTrue(
            urlopen.call_args.args[0].full_url.startswith(
                "https://lifelink-blood-bank.onrender.com/api/v1/"
            )
        )
        self.assertIsNone(urlopen.call_args.args[0].get_header("Authorization"))

    def test_lifelink_lookup_is_disabled_without_a_base_url(self):
        with patch.dict(
            os.environ,
            {
                "LIFELINK_BASE_URL": "",
                "LIFELINK_BASE_URLS": "",
                "LIFELINK_API_SECRET": "unused-secret",
            },
        ):
            matches = blood_bridge.lifelink_blood_bank_candidates(
                "O+", "Mangaluru", 2
            )

        self.assertEqual(matches, [])

    def test_lifelink_available_stock_is_returned_without_profile_contact(self):
        availability = {
            "success": True,
            "blood_group": "O+",
            "city": "Mangaluru",
            "total_available_units": 5,
            "blood_bank": {"name": "", "city": "Mangaluru"},
        }
        with (
            patch.dict(os.environ, {"LIFELINK_BASE_URL": "http://127.0.0.1:5001"}),
            patch(
                "app.lifelink_api_json",
                side_effect=[
                    availability,
                    blood_bridge.LifeLinkApiError("LifeLink returned HTTP 404."),
                ],
            ) as lifelink_api,
        ):
            matches = blood_bridge.lifelink_blood_bank_candidates("O+", "Mangaluru", 2)

        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["name"], "LifeLink Blood Bank")
        self.assertEqual(matches[0]["contact"], "")
        self.assertEqual(matches[0]["reported_units"], 5)
        self.assertEqual(lifelink_api.call_count, 2)

    def test_lifelink_insufficient_stock_skips_profile_lookup(self):
        availability = {
            "success": True,
            "blood_group": "O+",
            "city": "Mangaluru",
            "total_available_units": "1",
        }
        with (
            patch.dict(os.environ, {"LIFELINK_BASE_URL": "http://127.0.0.1:5001"}),
            patch("app.lifelink_api_json", return_value=availability) as lifelink_api,
        ):
            matches = blood_bridge.lifelink_blood_bank_candidates("O+", "Mangaluru", 2)

        self.assertEqual(matches, [])
        lifelink_api.assert_called_once()

    def test_insufficient_lifelink_stock_notifies_eligible_donors(self):
        added = []
        execute_result = MagicMock()
        execute_result.scalar_one_or_none.return_value = self.verified_email_challenge()
        recipient = SimpleNamespace(user_id=12)
        donor_match = (SimpleNamespace(donor_id=6), recipient)
        availability = {
            "success": True,
            "blood_group": "O+",
            "city": "Bengaluru",
            "total_available_units": 1,
        }
        with (
            blood_bridge.app.app_context(),
            patch.dict(os.environ, {"LIFELINK_BASE_URL": "http://127.0.0.1:5001"}),
            patch("app.consume_public_request_quota", return_value=(True, 900)),
            patch("app.lifelink_api_json", return_value=availability),
            patch("app.blood_bank_candidates_for_request", return_value=[]),
            patch("app.notify_eligible_donors", return_value=[donor_match]) as notify,
            patch(
                "app.email_matching_donors",
                return_value={"status": "sent", "sent": 1, "failed": 0},
            ) as email_donors,
            patch.object(blood_bridge.db.session, "add", side_effect=added.append),
            patch.object(blood_bridge.db.session, "execute", return_value=execute_result),
            patch.object(blood_bridge.db.session, "flush"),
            patch.object(blood_bridge.db.session, "commit"),
        ):
            response = self.client.post("/api/blood-requests", json=self.valid_payload())

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["fulfillment_path"], "donors")
        self.assertEqual(response.json["blood_bank_matches"], [])
        self.assertEqual(response.json["donor_notifications"], 1)
        notify.assert_called_once()
        email_donors.assert_called_once()
        self.assertEqual(email_donors.call_args.args[2], [12])

    def test_guest_request_uses_lifelink_matches_before_notifying_donors(self):
        added = []
        execute_result = MagicMock()
        execute_result.scalar_one_or_none.return_value = self.verified_email_challenge()
        lifelink_match = {
            "name": "LifeLink Blood Bank",
            "contact": "1234567890",
            "stock_is_recent": True,
            "availability_confirmed": False,
        }
        with (
            patch("app.consume_public_request_quota", return_value=(True, 900)),
            patch("app.blood_bank_candidates_for_request", return_value=[]),
            patch(
                "app.lifelink_blood_bank_candidates",
                return_value=[lifelink_match],
            ),
            patch(
                "app.rank_blood_bank_candidates",
                side_effect=lambda candidates, _hospital: [
                    {
                        **candidates[0],
                        "distance_km": 2.5,
                        "inside_selected_hospital": False,
                    }
                ],
            ) as rank_candidates,
            patch("app.notify_eligible_donors") as notify_donors,
            patch.object(blood_bridge.db.session, "add", side_effect=added.append),
            patch.object(blood_bridge.db.session, "execute", return_value=execute_result),
            patch.object(blood_bridge.db.session, "flush"),
            patch.object(blood_bridge.db.session, "commit"),
        ):
            response = self.client.post("/api/blood-requests", json=self.valid_payload())

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["fulfillment_path"], "blood_bank")
        self.assertEqual(
            response.json["blood_bank_matches"][0]["name"],
            lifelink_match["name"],
        )
        self.assertEqual(response.json["blood_bank_matches"][0]["distance_km"], 2.5)
        self.assertFalse(
            response.json["blood_bank_matches"][0]["inside_selected_hospital"]
        )
        rank_candidates.assert_called_once()
        self.assertEqual(response.json["donor_notifications"], 0)
        notify_donors.assert_not_called()

    def test_guest_request_reports_lifelink_failure_without_saving_request(self):
        with (
            patch("app.consume_public_request_quota", return_value=(True, 900)),
            patch(
                "app.lifelink_blood_bank_candidates",
                side_effect=blood_bridge.LifeLinkApiError(
                    "LifeLink denied the public GET request (HTTP 401); "
                    "verify that the endpoint is public."
                ),
            ),
            patch.object(blood_bridge.db.session, "add") as add,
        ):
            response = self.client.post("/api/blood-requests", json=self.valid_payload())

        self.assertEqual(response.status_code, 502)
        self.assertIn("LifeLink denied the public GET request", response.json["message"])
        add.assert_not_called()

    def test_guest_request_is_saved_with_private_contact_and_secure_reference(self):
        added = []
        execute_result = MagicMock()
        email_challenge = self.verified_email_challenge()
        execute_result.scalar_one_or_none.return_value = email_challenge
        with (
            blood_bridge.app.app_context(),
            patch("app.consume_public_request_quota", return_value=(True, 900)),
            patch(
                "app.blood_bank_candidates_for_request",
                return_value=[
                    {
                        "name": "City Blood Bank",
                        "contact": "1234567890",
                        "stock_is_recent": True,
                        "availability_confirmed": False,
                    }
                ],
            ),
            patch("app.notify_eligible_donors", return_value=[]) as notify_donors,
            patch(
                "app.email_matching_donors",
                return_value={"status": "no_matching_donors", "sent": 0, "failed": 0},
            ) as email_donors,
            patch.object(blood_bridge.db.session, "add", side_effect=added.append),
            patch.object(blood_bridge.db.session, "execute", return_value=execute_result),
            patch.object(blood_bridge.db.session, "flush"),
            patch.object(blood_bridge.db.session, "commit"),
        ):
            response = self.client.post("/api/blood-requests", json=self.valid_payload())

        self.assertEqual(response.status_code, 201)
        self.assertEqual(len(added), 1)
        record = added[0]
        self.assertIsNone(record.requester_id)
        self.assertEqual(record.attender_email, "attender@example.com")
        self.assertEqual(record.attender_phone, "9876543210")
        self.assertEqual(record.patient_gender, "female")
        self.assertEqual(record.purpose, "surgery")
        self.assertIsNotNone(email_challenge.consumed_at)
        self.assertGreaterEqual(len(record.public_id), 32)
        self.assertNotIn("reference", response.json["request"])
        self.assertFalse(response.json["availability_confirmed"])
        self.assertEqual(response.json["fulfillment_path"], "blood_bank")
        self.assertEqual(response.json["blood_bank_matches"][0]["availability_confirmed"], False)
        self.assertEqual(response.json["donor_notifications"], 0)
        self.assertEqual(
            response.json["email_notifications"]["status"],
            "not_needed_blood_bank_stock",
        )
        notify_donors.assert_not_called()
        email_donors.assert_not_called()

    def test_stale_stock_report_is_hidden_and_eligible_donors_are_notified(self):
        added = []
        execute_result = MagicMock()
        execute_result.scalar_one_or_none.return_value = self.verified_email_challenge()
        recipient = SimpleNamespace(user_id=12)
        donor_match = (SimpleNamespace(donor_id=6), recipient)
        with (
            blood_bridge.app.app_context(),
            patch("app.consume_public_request_quota", return_value=(True, 900)),
            patch(
                "app.blood_bank_candidates_for_request",
                return_value=[
                    {
                        "name": "Outdated Blood Bank",
                        "stock_is_recent": False,
                        "reported_units": 4,
                    }
                ],
            ),
            patch("app.notify_eligible_donors", return_value=[donor_match]) as notify,
            patch(
                "app.email_matching_donors",
                return_value={"status": "sent", "sent": 1, "failed": 0},
            ) as email_donors,
            patch.object(blood_bridge.db.session, "add", side_effect=added.append),
            patch.object(blood_bridge.db.session, "execute", return_value=execute_result),
            patch.object(blood_bridge.db.session, "flush"),
            patch.object(blood_bridge.db.session, "commit"),
        ):
            response = self.client.post("/api/blood-requests", json=self.valid_payload())

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["fulfillment_path"], "donors")
        self.assertEqual(response.json["blood_bank_matches"], [])
        self.assertEqual(response.json["donor_notifications"], 1)
        self.assertEqual(response.json["email_notifications"]["status"], "sent")
        notify.assert_called_once()
        email_donors.assert_called_once()
        self.assertEqual(email_donors.call_args.args[2], [12])

    def test_guest_request_rejects_missing_mandatory_email_without_writing(self):
        payload = self.valid_payload()
        payload.pop("attender_email")
        with (
            blood_bridge.app.app_context(),
            patch("app.consume_public_request_quota", return_value=(True, 900)),
            patch.object(blood_bridge.db.session, "add") as add,
        ):
            response = self.client.post("/api/blood-requests", json=payload)

        self.assertEqual(response.status_code, 400)
        add.assert_not_called()

    def test_guest_request_requires_verified_email_before_writing(self):
        payload = self.valid_payload()
        payload.pop("email_otp_challenge_id")
        with (
            patch("app.consume_public_request_quota", return_value=(True, 900)),
            patch.object(blood_bridge.db.session, "add") as add,
        ):
            response = self.client.post("/api/blood-requests", json=payload)

        self.assertEqual(response.status_code, 403)
        add.assert_not_called()

    def test_email_otp_is_sent_and_only_hash_is_stored(self):
        added = []
        execute_result = MagicMock()
        execute_result.scalar_one_or_none.return_value = None
        with (
            blood_bridge.app.app_context(),
            patch("app.consume_public_request_quota", return_value=(True, 900)),
            patch.object(blood_bridge.db.session, "execute", return_value=execute_result),
            patch.object(blood_bridge.db.session, "add", side_effect=added.append),
            patch.object(blood_bridge.db.session, "commit"),
            patch(
                "app.send_email_messages",
                return_value={"status": "sent", "sent": 1, "failed": 0},
            ) as send_email,
        ):
            response = self.client.post(
                "/api/blood-requests/email-otp",
                json={"email": "Attender@example.com"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(added), 1)
        challenge = added[0]
        self.assertEqual(challenge.email, "attender@example.com")
        self.assertEqual(len(challenge.code_hash), 64)
        self.assertEqual(response.json["challenge_id"], challenge.challenge_id)
        self.assertEqual(response.json["resend_after"], 60)
        message = send_email.call_args.args[0][0][1]
        plain_body = message.get_body(preferencelist=("plain",))
        code = plain_body.get_content().split("verification code is ")[1][:6]
        self.assertRegex(code, r"^\d{6}$")
        html_body = message.get_body(preferencelist=("html",))
        self.assertIsNotNone(html_body)
        html_content = html_body.get_content()
        self.assertIn('class="otp-code"', html_content)
        self.assertIn(code, html_content)
        self.assertIn("Do not share this code with anyone.", html_content)
        self.assertEqual(
            challenge.code_hash,
            blood_bridge.request_email_otp_hash(
                challenge.email, challenge.challenge_id, code
            ),
        )

    def test_email_otp_verification_marks_challenge_verified(self):
        challenge = SimpleNamespace(
            email="attender@example.com",
            challenge_id="challenge-123",
            code_hash=blood_bridge.request_email_otp_hash(
                "attender@example.com", "challenge-123", "123456"
            ),
            expires_at=datetime.utcnow() + timedelta(minutes=5),
            attempt_count=0,
            verified_at=None,
            consumed_at=None,
        )
        execute_result = MagicMock()
        execute_result.scalar_one_or_none.return_value = challenge
        with (
            blood_bridge.app.app_context(),
            patch.object(blood_bridge.db.session, "execute", return_value=execute_result),
            patch.object(blood_bridge.db.session, "commit"),
        ):
            response = self.client.post(
                "/api/blood-requests/email-otp/verify",
                json={
                    "email": "attender@example.com",
                    "challenge_id": "challenge-123",
                    "code": "123456",
                },
            )
            self.assertEqual(response.status_code, 200)
            self.assertIsNotNone(challenge.verified_at)

            response = self.client.post(
                "/api/blood-requests/email-otp/verify",
                json={
                    "email": "attender@example.com",
                    "challenge_id": "challenge-123",
                    "code": "000000",
                },
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn("incorrect", response.json["message"].lower())

    def test_email_otp_resend_is_blocked_for_60_seconds(self):
        challenge = SimpleNamespace(
            email="attender@example.com",
            last_sent_at=datetime.utcnow() - timedelta(seconds=20),
        )
        execute_result = MagicMock()
        execute_result.scalar_one_or_none.return_value = challenge
        with (
            blood_bridge.app.app_context(),
            patch("app.consume_public_request_quota", return_value=(True, 900)),
            patch.object(blood_bridge.db.session, "execute", return_value=execute_result),
            patch.object(blood_bridge.db.session, "rollback"),
            patch("app.send_email_messages") as send_email,
        ):
            response = self.client.post(
                "/api/blood-requests/email-otp",
                json={"email": "attender@example.com"},
            )

        self.assertEqual(response.status_code, 429)
        self.assertGreater(int(response.headers["Retry-After"]), 0)
        send_email.assert_not_called()

    def test_resending_email_otp_invalidates_the_previous_challenge(self):
        old_challenge_id = "old-challenge"
        challenge = SimpleNamespace(
            email="attender@example.com",
            challenge_id=old_challenge_id,
            code_hash="old-hash",
            expires_at=datetime.utcnow() + timedelta(minutes=5),
            attempt_count=2,
            last_sent_at=datetime.utcnow() - timedelta(seconds=61),
            verified_at=datetime.utcnow(),
            consumed_at=None,
        )
        execute_result = MagicMock()
        execute_result.scalar_one_or_none.return_value = challenge
        with (
            blood_bridge.app.app_context(),
            patch("app.consume_public_request_quota", return_value=(True, 900)),
            patch.object(blood_bridge.db.session, "execute", return_value=execute_result),
            patch.object(blood_bridge.db.session, "commit"),
            patch(
                "app.send_email_messages",
                return_value={"status": "sent", "sent": 1, "failed": 0},
            ),
        ):
            response = self.client.post(
                "/api/blood-requests/email-otp",
                json={"email": "attender@example.com"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertNotEqual(challenge.challenge_id, old_challenge_id)
        self.assertEqual(challenge.attempt_count, 0)
        self.assertIsNone(challenge.verified_at)

        invalid_result = MagicMock()
        invalid_result.scalar_one_or_none.return_value = None
        with (
            blood_bridge.app.app_context(),
            patch.object(blood_bridge.db.session, "execute", return_value=invalid_result),
            patch.object(blood_bridge.db.session, "rollback"),
        ):
            old_code_response = self.client.post(
                "/api/blood-requests/email-otp/verify",
                json={
                    "email": "attender@example.com",
                    "challenge_id": old_challenge_id,
                    "code": "123456",
                },
            )

        self.assertEqual(old_code_response.status_code, 400)
        self.assertIn("invalid or expired", old_code_response.json["message"].lower())

    def test_email_otp_stops_after_five_incorrect_attempts(self):
        challenge = SimpleNamespace(
            email="attender@example.com",
            challenge_id="challenge-123",
            code_hash=blood_bridge.request_email_otp_hash(
                "attender@example.com", "challenge-123", "123456"
            ),
            expires_at=datetime.utcnow() + timedelta(minutes=5),
            attempt_count=4,
            verified_at=None,
            consumed_at=None,
        )
        execute_result = MagicMock()
        execute_result.scalar_one_or_none.return_value = challenge
        with (
            blood_bridge.app.app_context(),
            patch.object(blood_bridge.db.session, "execute", return_value=execute_result),
            patch.object(blood_bridge.db.session, "commit") as commit,
        ):
            response = self.client.post(
                "/api/blood-requests/email-otp/verify",
                json={
                    "email": "attender@example.com",
                    "challenge_id": "challenge-123",
                    "code": "000000",
                },
            )
            self.assertEqual(response.status_code, 429)
            self.assertEqual(challenge.attempt_count, 5)

            response = self.client.post(
                "/api/blood-requests/email-otp/verify",
                json={
                    "email": "attender@example.com",
                    "challenge_id": "challenge-123",
                    "code": "123456",
                },
            )

        self.assertEqual(response.status_code, 429)
        commit.assert_called_once()

    def test_tracking_otp_is_sent_to_the_email_on_the_latest_phone_match(self):
        latest_request = SimpleNamespace(attender_email="Latest@example.com")
        request_query = MagicMock()
        request_query.filter_by.return_value.order_by.return_value.first.return_value = (
            latest_request
        )
        challenge_query = MagicMock()
        challenge_query.filter_by.return_value.order_by.return_value.with_for_update.return_value.first.return_value = (
            None
        )
        added = []
        with blood_bridge.app.app_context():
            with (
                patch.object(blood_bridge.BloodRequest, "query", request_query),
                patch.object(
                    blood_bridge.BloodRequestTrackingOtp, "query", challenge_query
                ),
                patch(
                    "app.consume_public_request_quota", return_value=(True, 900)
                ),
                patch.object(blood_bridge.db.session, "execute"),
                patch.object(blood_bridge.db.session, "add", side_effect=added.append),
                patch.object(blood_bridge.db.session, "commit"),
                patch(
                    "app.send_email_messages",
                    return_value={"status": "sent", "sent": 1, "failed": 0},
                ) as send_email,
            ):
                response = self.client.post(
                    "/api/request-tracking/email-otp",
                    json={"phone": "9876543210"},
                )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(added), 1)
        challenge = added[0]
        self.assertEqual(challenge.phone, "9876543210")
        self.assertEqual(challenge.email, "latest@example.com")
        self.assertEqual(response.json["challenge_id"], challenge.challenge_id)
        self.assertNotIn("email", response.json)
        recipient, message = send_email.call_args.args[0][0]
        self.assertEqual(recipient, "requester")
        self.assertEqual(message["To"], "latest@example.com")
        self.assertEqual(message["Subject"], "Your Blood Bridge verification code")
        plain_body = message.get_body(preferencelist=("plain",)).get_content()
        code = plain_body.split("tracking verification code is ")[1][:6]
        self.assertRegex(code, r"^\d{6}$")
        self.assertIn("verify your email address", plain_body)
        html_body = message.get_body(preferencelist=("html",))
        self.assertIsNotNone(html_body)
        html_content = html_body.get_content()
        self.assertIn('class="otp-code"', html_content)
        self.assertIn("font-size:32px;font-weight:700;letter-spacing:8px", html_content)
        self.assertIn(code, html_content)
        self.assertIn("request tracking page", html_content)
        self.assertEqual(
            challenge.code_hash,
            blood_bridge.request_tracking_otp_hash(
                challenge.phone, challenge.challenge_id, code
            ),
        )

    def test_tracking_otp_reports_no_request_for_unmatched_phone(self):
        request_query = MagicMock()
        request_query.filter_by.return_value.order_by.return_value.first.return_value = (
            None
        )
        challenge_query = MagicMock()
        with blood_bridge.app.app_context():
            with (
                patch.object(blood_bridge.BloodRequest, "query", request_query),
                patch.object(
                    blood_bridge.BloodRequestTrackingOtp, "query", challenge_query
                ),
                patch(
                    "app.consume_public_request_quota", return_value=(True, 900)
                ),
                patch.object(blood_bridge.db.session, "execute"),
                patch.object(blood_bridge.db.session, "rollback"),
                patch.object(blood_bridge.db.session, "add") as add,
                patch("app.send_email_messages") as send_email,
            ):
                response = self.client.post(
                    "/api/request-tracking/email-otp",
                    json={"phone": "9876543210"},
                )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json["message"],
            "No blood request found for this phone number.",
        )
        challenge_query.filter_by.assert_not_called()
        add.assert_not_called()
        send_email.assert_not_called()

    def test_tracking_otp_verification_grants_phone_and_email_scoped_access(self):
        with blood_bridge.app.app_context():
            code_hash = blood_bridge.request_tracking_otp_hash(
                "9876543210", "track-challenge", "123456"
            )
        challenge = SimpleNamespace(
            phone="9876543210",
            email="attender@example.com",
            challenge_id="track-challenge",
            code_hash=code_hash,
            expires_at=datetime.utcnow() + timedelta(minutes=5),
            attempt_count=0,
            verified_at=None,
            consumed_at=None,
        )
        execute_result = MagicMock()
        execute_result.scalar_one_or_none.return_value = challenge
        with (
            patch(
                "app.consume_public_request_quota", return_value=(True, 900)
            ),
            patch.object(
                blood_bridge.db.session, "execute", return_value=execute_result
            ),
            patch.object(blood_bridge.db.session, "commit"),
        ):
            response = self.client.post(
                "/api/request-tracking/email-otp/verify",
                json={
                    "phone": "9876543210",
                    "challenge_id": "track-challenge",
                    "code": "123456",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(challenge.consumed_at)
        token = response.json["access_token"]
        request_query = MagicMock()
        request_query.filter_by.return_value.order_by.return_value.all.return_value = []
        with blood_bridge.app.app_context():
            with (
                patch.object(blood_bridge.BloodRequest, "query", request_query),
                patch("app.consume_public_request_quota", return_value=(True, 900)),
            ):
                tracked = self.client.get(
                    "/api/request-tracking/requests",
                    headers={"Authorization": f"Bearer {token}"},
                )

        self.assertEqual(tracked.status_code, 200)
        request_query.filter_by.assert_called_once_with(
            attender_phone="9876543210",
            attender_email="attender@example.com",
        )

    def test_tracking_requests_require_verified_access(self):
        query = MagicMock()
        with blood_bridge.app.app_context():
            with patch.object(blood_bridge.BloodRequest, "query", query):
                response = self.client.get("/api/request-tracking/requests")

        self.assertEqual(response.status_code, 401)
        query.filter_by.assert_not_called()

    def test_requester_can_confirm_an_accepted_donation(self):
        with blood_bridge.app.app_context():
            token = blood_bridge.URLSafeTimedSerializer(
                blood_bridge.app.config["SECRET_KEY"],
                salt="blood-request-tracking-session",
            ).dumps(
                {"phone": "9876543210", "email": "attender@example.com"}
            )
        donor = SimpleNamespace(
            donor_id=7,
            blood_group="O+",
            last_donation_date=None,
            eligible_status="eligible",
            availability_status="available",
        )
        match = SimpleNamespace(
            donor_id=7,
            response_status="accepted",
            completed_at=None,
            donor=donor,
        )
        record = SimpleNamespace(
            request_id=41,
            request_status="accepted",
            accepted_donor_id=7,
            accepted_at=datetime.utcnow(),
            required_units=1,
            hospital_name="City Hospital",
        )
        match_query = MagicMock()
        match_query.filter_by.return_value.with_for_update.return_value.first.return_value = (
            match
        )
        match_query.filter_by.return_value.with_for_update.return_value.all.return_value = [
            match
        ]
        with blood_bridge.app.app_context():
            with (
                patch("app.tracked_blood_request", return_value=record),
                patch.object(blood_bridge.BloodRequestDonor, "query", match_query),
                patch("app.serialize_request", return_value={"status": "completed"}),
                patch.object(blood_bridge.db.session, "add"),
                patch.object(blood_bridge.db.session, "commit"),
            ):
                response = self.client.post(
                    "/api/request-tracking/requests/41/complete",
                    json={"donor_id": 7},
                    headers={"Authorization": f"Bearer {token}"},
                )

        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(match.completed_at)
        self.assertEqual(record.request_status, "completed")
        self.assertEqual(donor.eligible_status, "ineligible")
        self.assertEqual(donor.availability_status, "unavailable")

    def test_requester_can_cancel_pending_request_without_accepted_donor(self):
        with blood_bridge.app.app_context():
            token = blood_bridge.URLSafeTimedSerializer(
                blood_bridge.app.config["SECRET_KEY"],
                salt="blood-request-tracking-session",
            ).dumps(
                {"phone": "9876543210", "email": "attender@example.com"}
            )
        record = SimpleNamespace(request_id=41, request_status="pending")
        match_query = MagicMock()
        match_query.filter_by.return_value.with_for_update.return_value.all.return_value = (
            []
        )
        with blood_bridge.app.app_context():
            with (
                patch("app.tracked_blood_request", return_value=record),
                patch.object(blood_bridge.BloodRequestDonor, "query", match_query),
                patch("app.serialize_request", return_value={"status": "cancelled"}),
                patch.object(blood_bridge.db.session, "commit"),
            ):
                response = self.client.post(
                    "/api/request-tracking/requests/41/cancel",
                    headers={"Authorization": f"Bearer {token}"},
                )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(record.request_status, "cancelled")

    def test_requester_cannot_cancel_request_with_accepted_donor(self):
        with blood_bridge.app.app_context():
            token = blood_bridge.URLSafeTimedSerializer(
                blood_bridge.app.config["SECRET_KEY"],
                salt="blood-request-tracking-session",
            ).dumps(
                {"phone": "9876543210", "email": "attender@example.com"}
            )
        record = SimpleNamespace(request_id=41, request_status="pending")
        match_query = MagicMock()
        match_query.filter_by.return_value.with_for_update.return_value.all.return_value = [
            SimpleNamespace(response_status="accepted", completed_at=None)
        ]
        with blood_bridge.app.app_context():
            with (
                patch("app.tracked_blood_request", return_value=record),
                patch.object(blood_bridge.BloodRequestDonor, "query", match_query),
                patch.object(blood_bridge.db.session, "commit") as commit,
            ):
                response = self.client.post(
                    "/api/request-tracking/requests/41/cancel",
                    headers={"Authorization": f"Bearer {token}"},
                )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(record.request_status, "pending")
        commit.assert_not_called()

    def test_requester_donor_email_is_excluded_from_notifications(self):
        requester_donor = SimpleNamespace(donor_id=7)
        requester_user = SimpleNamespace(
            user_id=7,
            email="manvithofficial2007@gmail.com",
        )
        other_donor = SimpleNamespace(donor_id=8)
        other_user = SimpleNamespace(
            user_id=8,
            email="other-donor@example.com",
        )
        query_result = MagicMock()
        query_result.join.return_value.filter.return_value.all.return_value = [
            (requester_donor, requester_user),
            (other_donor, other_user),
        ]
        record = SimpleNamespace(city="Mangaluru", blood_group="O+")
        with blood_bridge.app.app_context():
            with (
                patch.object(blood_bridge.db.session, "query", return_value=query_result),
                patch("app.donor_is_eligible", return_value=True),
            ):
                eligible = blood_bridge.eligible_donors_for_request(
                    record,
                    requester_email="ManvithOfficial2007@gmail.com",
                )

        self.assertEqual(eligible, [(other_donor, other_user)])

    def test_reraise_releases_donor_only_when_no_other_active_request_acceptance_exists(self):
        donor = SimpleNamespace(
            donor_id=7,
            last_donation_date=None,
            age=25,
            eligible_status="eligible",
            availability_status="unavailable",
        )
        match_query = MagicMock()
        match_query.filter.return_value.first.return_value = SimpleNamespace(
            request_id=42,
            response_status="accepted",
        )
        with blood_bridge.app.app_context():
            with (
                patch.object(blood_bridge.BloodRequestDonor, "query", match_query),
                patch("app.donor_is_eligible", return_value=True),
            ):
                blood_bridge.release_reraise_donor(donor, released_request_id=41)

        self.assertEqual(donor.availability_status, "unavailable")

    def test_requester_can_reraise_an_active_request(self):
        with blood_bridge.app.app_context():
            token = blood_bridge.URLSafeTimedSerializer(
                blood_bridge.app.config["SECRET_KEY"],
                salt="blood-request-tracking-session",
            ).dumps(
                {"phone": "9876543210", "email": "attender@example.com"}
            )
        record = SimpleNamespace(
            request_id=41,
            request_status="accepted",
            required_units=2,
            donor_matches=[],
            accepted_donor_id=7,
            accepted_at=datetime(2026, 1, 1),
        )
        reraise_query = MagicMock()
        reraise_query.filter_by.return_value.first.return_value = None
        reraise_query.filter_by.return_value.order_by.return_value.first.return_value = (
            None
        )
        donor = SimpleNamespace(
            donor_id=7,
            last_donation_date=None,
            age=25,
            eligible_status="eligible",
            availability_status="available",
        )
        released_match = SimpleNamespace(
            donor_id=7,
            response_status="accepted",
            completed_at=None,
            donor=donor,
        )
        sibling_match = SimpleNamespace(
            donor_id=8,
            response_status="accepted",
            completed_at=None,
            donor=SimpleNamespace(donor_id=8),
        )
        match_query = MagicMock()
        match_query.filter_by.return_value.with_for_update.return_value.all.return_value = (
            [released_match, sibling_match]
        )
        match_query.filter.return_value.first.return_value = None
        user = SimpleNamespace(user_id=12)
        added = []
        with blood_bridge.app.app_context():
            with (
                patch("app.tracked_blood_request", return_value=record),
                patch.object(blood_bridge.BloodRequestReraise, "query", reraise_query),
                patch.object(blood_bridge.BloodRequestDonor, "query", match_query),
                patch("app.donor_is_eligible", return_value=True),
                patch(
                    "app.notify_eligible_donors", return_value=[(donor, user)]
                ),
                patch("app.email_matching_donors"),
                patch("app.serialize_request", return_value={"status": "pending"}),
                patch.object(blood_bridge.db.session, "add", side_effect=added.append),
                patch.object(blood_bridge.db.session, "commit"),
            ):
                response = self.client.post(
                    "/api/request-tracking/requests/41/reraise",
                    json={
                        "idempotency_key": "client-generated-key-123456",
                        "donor_id": 7,
                    },
                    headers={"Authorization": f"Bearer {token}"},
                )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["notification_count"], 1)
        self.assertIsNone(added[0].requester_user_id)
        self.assertEqual(added[0].notification_count, 1)
        self.assertEqual(record.request_status, "accepted")
        self.assertEqual(released_match.response_status, "not_donated")
        self.assertIsNone(record.accepted_donor_id)
        self.assertIsNone(record.accepted_at)
        self.assertEqual(donor.availability_status, "available")
        self.assertEqual(sibling_match.response_status, "accepted")

    def test_guest_request_rejects_honeypot_submission(self):
        payload = self.valid_payload()
        payload["website"] = "spam"
        with (
            blood_bridge.app.app_context(),
            patch("app.consume_public_request_quota", return_value=(True, 900)),
            patch.object(blood_bridge.db.session, "add") as add,
        ):
            response = self.client.post("/api/blood-requests", json=payload)

        self.assertEqual(response.status_code, 400)
        add.assert_not_called()

    def test_guest_request_rate_limit_stops_before_writing(self):
        with (
            patch("app.consume_public_request_quota", return_value=(False, 600)),
            patch.object(blood_bridge.db.session, "add") as add,
        ):
            response = self.client.post(
                "/api/blood-requests", json=self.valid_payload()
            )

        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers["Retry-After"], "600")
        add.assert_not_called()

    def test_requester_registration_and_raise_again_are_disabled(self):
        response = self.client.post(
            "/api/auth/register", json={"role": "requester"}
        )
        self.assertEqual(response.status_code, 410)

        response = self.client.get("/api/blood-requests/1/raise-again")
        self.assertEqual(response.status_code, 404)

    def test_requester_contact_is_not_in_other_donor_payload(self):
        donor = SimpleNamespace(
            donor_id=5,
            user_id=8,
            blood_group="O+",
            age=25,
            user=SimpleNamespace(
                full_name="Donor",
                city="Bengaluru",
                phone_number="9999999999",
            ),
        )
        record = SimpleNamespace(
            request_id=41,
            public_id="unpredictable-reference",
            patient_name="Patient",
            patient_age=34,
            required_units=1,
            blood_group="O+",
            hospital_name="City Hospital",
            city="Bengaluru",
            urgency="high",
            request_status="pending",
            accepted_donor_id=5,
            accepted_donor=donor,
            accepted_at=None,
            created_at=None,
            requester=None,
            attender_name="Attender",
            attender_phone="9876543210",
            attender_email="private@example.com",
            donor_matches=[
                SimpleNamespace(
                    donor_id=5,
                    donor=donor,
                    accepted_at=None,
                    completed_at=None,
                    response_status="accepted",
                )
            ],
        )

        payload = blood_bridge.serialize_request(
            record, viewer_role="donor", viewer_user_id=99
        )

        self.assertNotIn("attender", payload)
        self.assertNotIn("requester", payload)
        self.assertNotIn("attender_email", payload)

    def test_acceptance_email_contains_donor_contact_without_request_reference(self):
        record = SimpleNamespace(
            request_id=41,
            public_id="private-reference",
            attender_email="attender@example.com",
            requester=None,
        )
        donor = SimpleNamespace(
            blood_group="O+",
            user=SimpleNamespace(
                full_name="Donor Name",
                phone_number="9999999999",
            ),
        )
        with (
            blood_bridge.app.app_context(),
            patch(
                "app.send_email_messages",
                return_value={"status": "sent", "sent": 1, "failed": 0},
            ) as send,
        ):
            result = blood_bridge.email_requester_after_donor_acceptance(
                record, donor, donor_number=2
            )

        self.assertTrue(result)
        recipient_label, message = send.call_args.args[0][0]
        self.assertEqual(recipient_label, "requester")
        self.assertEqual(message["To"], "attender@example.com")
        self.assertEqual(message["Subject"], "Donor 2 accepted your blood request")
        content = message.get_content()
        self.assertIn("Donor 2 has accepted your blood request.", content)
        self.assertIn("Donor Name", content)
        self.assertIn("O+", content)
        self.assertIn("9999999999", content)
        self.assertIn("Please contact the donor to coordinate.", content)
        self.assertNotIn("Blood Bridge staff", content)
        self.assertNotIn("private-reference", content)
        self.assertNotIn("private-reference", message["Subject"])

    def test_donor_notification_email_does_not_include_request_reference(self):
        record = SimpleNamespace(
            request_id=41,
            public_id="private-reference",
            blood_group="O+",
            hospital_name="City Hospital",
            city="Mangalore",
            urgency="high",
            required_by=date(2026, 12, 1),
        )
        donor = SimpleNamespace()
        user = SimpleNamespace(
            user_id=8,
            email="donor@example.com",
            full_name="Donor Name",
        )
        query = MagicMock()
        query.join.return_value = query
        query.filter.return_value = query
        query.all.return_value = [(donor, user)]
        with (
            blood_bridge.app.app_context(),
            patch.object(blood_bridge.db.session, "query", return_value=query),
            patch.object(blood_bridge.db.session, "rollback"),
            patch("app.donor_is_eligible", return_value=True),
            patch(
                "app.send_email_messages",
                return_value={"status": "sent", "sent": 1, "failed": 0},
            ) as send,
        ):
            result = blood_bridge.email_matching_donors(record, None)

        self.assertEqual(result["status"], "sent")
        message = send.call_args.args[0][0][1]
        content = message.get_body(preferencelist=("plain",)).get_content()
        html_content = message.get_body(preferencelist=("html",)).get_content()
        self.assertTrue(content.startswith("Hello Donor Name,\n\n"))
        self.assertLess(
            content.index("A new blood request matches"),
            content.index("Blood group: O+"),
        )
        self.assertLess(
            content.index("Blood group: O+"),
            content.index("Hospital: City Hospital"),
        )
        self.assertLess(
            content.index("Hospital: City Hospital"),
            content.index("City: Mangalore"),
        )
        self.assertLess(
            content.index("City: Mangalore"),
            content.index("Required date: 2026-12-01"),
        )
        self.assertIn("\n\nSign in to review the request:", content)
        self.assertIn("\n\nPatient details are available", content)
        self.assertNotIn("private-reference", content)
        self.assertNotIn("private-reference", message["Subject"])
        self.assertIn("<strong>Blood group: O+</strong>", html_content)
        self.assertIn("<strong>Hospital: City Hospital</strong>", html_content)
        self.assertIn("<strong>City: Mangalore</strong>", html_content)
        self.assertIn("<strong>Required date: 2026-12-01</strong>", html_content)

    def test_requester_only_account_cannot_log_in(self):
        user = SimpleNamespace(
            user_id=10,
            role="requester",
            account_status="active",
            password_hash="hash",
            donor=None,
        )
        query = MagicMock()
        query.filter_by.return_value.first.return_value = user
        with blood_bridge.app.app_context():
            with (
                patch.object(blood_bridge.User, "query", query),
                patch("app.check_password_hash", return_value=True),
            ):
                response = self.client.post(
                    "/api/auth/login",
                    json={"email": "legacy@example.com", "password": "password"},
                )

        self.assertEqual(response.status_code, 403)

    def test_blood_bank_account_cannot_log_in(self):
        user = SimpleNamespace(
            user_id=11,
            role="blood_bank",
            account_status="active",
            password_hash="hash",
        )
        query = MagicMock()
        query.filter_by.return_value.first.return_value = user
        with blood_bridge.app.app_context():
            with (
                patch.object(blood_bridge.User, "query", query),
                patch("app.check_password_hash", return_value=True),
            ):
                response = self.client.post(
                    "/api/auth/login",
                    json={"email": "bank@example.com", "password": "password"},
                )

        self.assertEqual(response.status_code, 403)


class KmcHospitalAssociationTests(unittest.TestCase):
    """Tests for the KMC Hospital ↔ KMC Blood Bank association and prioritization."""

    def setUp(self):
        self.client = blood_bridge.app.test_client()

    # ------------------------------------------------------------------ #
    # Test 1: KMC Hospital selected – KMC Blood Bank appears first
    # ------------------------------------------------------------------ #
    def test_kmc_blood_bank_appears_first_when_kmc_hospital_selected(self):
        """When KMC Hospital is selected and KMC Blood Bank has sufficient stock,
        it must be the first result and carry an associated_hospital_name."""
        kmc_match = {
            "name": "kmcbloodbank",
            "contact": "+91-824-2445858",
            "blood_group": "B+",
            "reported_units": 5,
            "stock_is_recent": True,
            "availability_confirmed": False,
            "associated_hospital_name": blood_bridge.KMC_ASSOCIATED_HOSPITAL_LABEL,
            "inside_hospital_premises": True,
            "is_kmc_bank": True,
        }
        other_match = {
            "name": "City Blood Bank",
            "contact": "9876543210",
            "blood_group": "B+",
            "reported_units": 3,
            "stock_is_recent": True,
            "availability_confirmed": False,
            "associated_hospital_name": None,
        }
        # A verified in-premises KMC bank must rank ahead of external banks.
        candidates = [other_match, kmc_match]

        kmc_hospital = SimpleNamespace(
            hospital_id=1,
            hospital_name="KMC Hospital",
            city="Mangaluru",
            address="Ambedkar Circle",
            pincode="575001",
            phone="0824 242 2271",
            website=None,
            locality="Ambedkar Circle",
            verified=True,
            is_active=True,
            review_status="verified",
        )
        execute_result = MagicMock()
        execute_result.scalar_one_or_none.return_value = SimpleNamespace(
            email="attender@example.com",
            challenge_id="verified-challenge",
            verified_at=datetime.utcnow(),
            expires_at=datetime.utcnow() + timedelta(minutes=5),
            consumed_at=None,
        )
        payload = {
            "patient_name": "Patient",
            "patient_age": 34,
            "patient_gender": "female",
            "blood_group": "B+",
            "units_required": 2,
            "required_by": (date.today() + timedelta(days=1)).isoformat(),
            "hospital_name": "KMC Hospital",
            "hospital_address": "Ambedkar Circle",
            "pincode": "575001",
            "city": "Mangaluru",
            "hospital_id": "1",
            "attender_name": "Attender",
            "attender_phone": "9876543210",
            "attender_email": "attender@example.com",
            "email_otp_challenge_id": "verified-challenge",
        }
        added = []
        with (
            blood_bridge.app.app_context(),
            patch("app.consume_public_request_quota", return_value=(True, 900)),
            patch("app.lifelink_blood_bank_candidates", return_value=[]),
            patch("app.blood_bank_candidates_for_request", return_value=candidates),
            patch("app.notify_eligible_donors", return_value=[]),
            patch(
                "app.email_matching_donors",
                return_value={"status": "not_needed_blood_bank_stock", "sent": 0, "failed": 0},
            ),
            patch.object(blood_bridge.db.session, "get", return_value=kmc_hospital),
            patch.object(blood_bridge.db.session, "add", side_effect=added.append),
            patch.object(blood_bridge.db.session, "execute", return_value=execute_result),
            patch.object(blood_bridge.db.session, "flush"),
            patch.object(blood_bridge.db.session, "commit"),
        ):
            response = self.client.post("/api/blood-requests", json=payload)

        self.assertEqual(response.status_code, 201)
        matches = response.json["blood_bank_matches"]
        self.assertGreater(len(matches), 0)
        # KMC Blood Bank must be first
        self.assertEqual(
            matches[0]["associated_hospital_name"],
            blood_bridge.KMC_ASSOCIATED_HOSPITAL_LABEL,
        )
        # Confirm it is the KMC bank, not the other one
        self.assertEqual(matches[0]["name"], "kmcbloodbank")

    # ------------------------------------------------------------------ #
    # Test 2: KMC Blood Bank has zero / insufficient stock – not prioritised
    # ------------------------------------------------------------------ #
    def test_kmc_blood_bank_not_prioritised_when_insufficient_stock(self):
        """When KMC Blood Bank has insufficient stock, it is excluded from results.
        Other eligible banks appear without associated_hospital_name."""
        other_match = {
            "name": "City Blood Bank",
            "contact": "9876543210",
            "blood_group": "B+",
            "reported_units": 4,
            "stock_is_recent": True,
            "availability_confirmed": False,
            "associated_hospital_name": None,
        }
        kmc_hospital = SimpleNamespace(
            hospital_id=1,
            hospital_name="KMC Hospital",
            city="Mangaluru",
            address="Ambedkar Circle",
            pincode="575001",
            phone="0824 242 2271",
            website=None,
            locality="Ambedkar Circle",
            verified=True,
            is_active=True,
            review_status="verified",
        )
        execute_result = MagicMock()
        execute_result.scalar_one_or_none.return_value = SimpleNamespace(
            email="attender@example.com",
            challenge_id="verified-challenge",
            verified_at=datetime.utcnow(),
            expires_at=datetime.utcnow() + timedelta(minutes=5),
            consumed_at=None,
        )
        payload = {
            "patient_name": "Patient",
            "patient_age": 34,
            "patient_gender": "female",
            "blood_group": "B+",
            "units_required": 2,
            "required_by": (date.today() + timedelta(days=1)).isoformat(),
            "hospital_name": "KMC Hospital",
            "hospital_address": "Ambedkar Circle",
            "pincode": "575001",
            "city": "Mangaluru",
            "hospital_id": "1",
            "attender_name": "Attender",
            "attender_phone": "9876543210",
            "attender_email": "attender@example.com",
            "email_otp_challenge_id": "verified-challenge",
        }
        added = []
        with (
            blood_bridge.app.app_context(),
            patch("app.consume_public_request_quota", return_value=(True, 900)),
            patch("app.lifelink_blood_bank_candidates", return_value=[]),
            # KMC Blood Bank absent because it cannot fulfil the request
            patch("app.blood_bank_candidates_for_request", return_value=[other_match]),
            patch("app.notify_eligible_donors", return_value=[]),
            patch(
                "app.email_matching_donors",
                return_value={"status": "not_needed_blood_bank_stock", "sent": 0, "failed": 0},
            ),
            patch.object(blood_bridge.db.session, "get", return_value=kmc_hospital),
            patch.object(blood_bridge.db.session, "add", side_effect=added.append),
            patch.object(blood_bridge.db.session, "execute", return_value=execute_result),
            patch.object(blood_bridge.db.session, "flush"),
            patch.object(blood_bridge.db.session, "commit"),
        ):
            response = self.client.post("/api/blood-requests", json=payload)

        self.assertEqual(response.status_code, 201)
        matches = response.json["blood_bank_matches"]
        self.assertEqual(len(matches), 1)
        # Only the other bank is present; it must NOT have the KMC badge
        self.assertIsNone(matches[0]["associated_hospital_name"])
        self.assertEqual(matches[0]["name"], "City Blood Bank")

    # ------------------------------------------------------------------ #
    # Test 3: Different hospital – no KMC association badge in results
    # ------------------------------------------------------------------ #
    def test_no_kmc_badge_for_other_hospital(self):
        """When a non-KMC hospital is selected, existing search behaviour is unchanged.
        No associated_hospital_name is injected."""
        other_match = {
            "name": "City Blood Bank",
            "contact": "9876543210",
            "blood_group": "B+",
            "reported_units": 4,
            "stock_is_recent": True,
            "availability_confirmed": False,
            "associated_hospital_name": None,
        }
        non_kmc_hospital = SimpleNamespace(
            hospital_id=99,
            hospital_name="General Hospital",
            city="Mangaluru",
            address="MG Road",
            pincode="575002",
            phone="0824-1234567",
            website=None,
            locality="MG Road",
            verified=True,
            is_active=True,
            review_status="verified",
        )
        execute_result = MagicMock()
        execute_result.scalar_one_or_none.return_value = SimpleNamespace(
            email="attender@example.com",
            challenge_id="verified-challenge",
            verified_at=datetime.utcnow(),
            expires_at=datetime.utcnow() + timedelta(minutes=5),
            consumed_at=None,
        )
        payload = {
            "patient_name": "Patient",
            "patient_age": 34,
            "patient_gender": "female",
            "blood_group": "B+",
            "units_required": 2,
            "required_by": (date.today() + timedelta(days=1)).isoformat(),
            "hospital_name": "General Hospital",
            "hospital_address": "MG Road",
            "pincode": "575002",
            "city": "Mangaluru",
            "hospital_id": "99",
            "attender_name": "Attender",
            "attender_phone": "9876543210",
            "attender_email": "attender@example.com",
            "email_otp_challenge_id": "verified-challenge",
        }
        added = []
        with (
            blood_bridge.app.app_context(),
            patch("app.consume_public_request_quota", return_value=(True, 900)),
            patch("app.lifelink_blood_bank_candidates", return_value=[]),
            patch("app.blood_bank_candidates_for_request", return_value=[other_match]),
            patch("app.notify_eligible_donors", return_value=[]),
            patch(
                "app.email_matching_donors",
                return_value={"status": "not_needed_blood_bank_stock", "sent": 0, "failed": 0},
            ),
            patch.object(blood_bridge.db.session, "get", return_value=non_kmc_hospital),
            patch.object(blood_bridge.db.session, "add", side_effect=added.append),
            patch.object(blood_bridge.db.session, "execute", return_value=execute_result),
            patch.object(blood_bridge.db.session, "flush"),
            patch.object(blood_bridge.db.session, "commit"),
        ):
            response = self.client.post("/api/blood-requests", json=payload)

        self.assertEqual(response.status_code, 201)
        matches = response.json["blood_bank_matches"]
        self.assertEqual(len(matches), 1)
        # No KMC badge for a different hospital
        self.assertIsNone(matches[0].get("associated_hospital_name"))

    # ------------------------------------------------------------------ #
    # Test 4: KMC bank identified by email in blood_bank_candidates_for_request
    # ------------------------------------------------------------------ #
    def test_kmc_blood_bank_identified_by_email_in_local_candidates(self):
        """blood_bank_candidates_for_request must include associated_hospital_name
        for the KMC bank (matched by email) and None for all other banks."""
        kmc_stock = SimpleNamespace(
            blood_group="B+",
            available_units=4,
            last_updated=datetime.utcnow(),
            blood_bank=SimpleNamespace(
                blood_bank_name="kmcbloodbank",
                address="Lighthouse Hill Road, Hampankatta",
                city="Mangaluru",
                pincode="575001",
                contact_number="+91-824-2445858",
                email=blood_bridge.KMC_BLOOD_BANK_EMAIL,
                status="active",
            ),
        )
        other_stock = SimpleNamespace(
            blood_group="B+",
            available_units=3,
            last_updated=datetime.utcnow(),
            blood_bank=SimpleNamespace(
                blood_bank_name="City Blood Bank",
                address="MG Road",
                city="Mangaluru",
                pincode="575002",
                contact_number="9876543210",
                email="city@example.com",
                status="active",
            ),
        )
        mock_query = MagicMock()
        mock_query.filter.return_value = mock_query
        mock_query.all.return_value = [kmc_stock, other_stock]

        with (
            blood_bridge.app.app_context(),
            patch("app.bank_stock_query", return_value=mock_query),
        ):
            results = blood_bridge.blood_bank_candidates_for_request("B+", "mangaluru", 2)

        self.assertEqual(len(results), 2)
        kmc_result = next(r for r in results if r["name"] == "kmcbloodbank")
        other_result = next(r for r in results if r["name"] == "City Blood Bank")
        self.assertEqual(
            kmc_result["associated_hospital_name"],
            blood_bridge.KMC_ASSOCIATED_HOSPITAL_LABEL,
        )
        self.assertIsNone(other_result["associated_hospital_name"])


if __name__ == "__main__":
    unittest.main()
