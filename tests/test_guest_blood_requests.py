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


if __name__ == "__main__":
    unittest.main()
