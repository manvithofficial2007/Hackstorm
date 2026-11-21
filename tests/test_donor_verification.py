import json
import os
import tempfile
import unittest
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("MYSQL_PASSWORD", "test")
os.environ.setdefault("MYSQL_DATABASE", "blood_bridge")

import app as blood_bridge
from flask_jwt_extended import create_access_token


class DonorVerificationTests(unittest.TestCase):
    def setUp(self):
        self.client = blood_bridge.app.test_client()
        with blood_bridge.app.app_context():
            self.admin_token = create_access_token(identity="1")
            self.medical_officer_token = create_access_token(identity="3")
            self.donor_token = create_access_token(identity="2")

    def auth_headers(self, token):
        return {"Authorization": f"Bearer {token}"}

    def test_startup_adds_missing_registration_columns_idempotently(self):
        inspector = MagicMock()
        inspector.get_columns.return_value = [{"name": "health_questionnaire"}]
        transaction = MagicMock()
        connection = transaction.__enter__.return_value

        with blood_bridge.app.app_context():
            with (
                patch("app.inspect", return_value=inspector),
                patch.object(blood_bridge.db.engine, "begin", return_value=transaction),
            ):
                blood_bridge.ensure_missing_columns(
                    "donor_details",
                    {
                        "health_questionnaire": "JSON NULL",
                        "identity_document_type": "VARCHAR(32) NULL",
                    },
                )

        connection.execute.assert_called_once()
        statement = str(connection.execute.call_args.args[0])
        self.assertIn("ALTER TABLE donor_details", statement)
        self.assertIn("identity_document_type", statement)
        self.assertIn("IF NOT EXISTS", statement)

    def test_application_document_uploads_are_private_and_validated(self):
        with tempfile.TemporaryDirectory() as upload_dir:
            with patch.object(blood_bridge, "PRIVATE_UPLOAD_DIR", upload_dir):
                with blood_bridge.app.test_request_context(
                    "/api/donors/register",
                    method="POST",
                    data={
                        "identity_document": (BytesIO(b"%PDF-1.4 identity"), "identity.pdf"),
                        "medical_certificate": (
                            BytesIO(b"\x89PNG\r\n\x1a\ncertificate"),
                            "certificate.png",
                        ),
                    },
                ):
                    saved, created = blood_bridge.store_application_documents(required=True)
                self.assertEqual(len(created), 2)
                self.assertEqual(set(saved), {"identity_document", "medical_certificate"})
                self.assertTrue(all(os.path.isfile(path) for path in created))
                self.assertTrue(all(os.path.dirname(path) == upload_dir for path in created))

                with blood_bridge.app.test_request_context(
                    "/api/donors/register",
                    method="POST",
                    data={
                        "identity_document": (BytesIO(b"not a PDF"), "identity.pdf"),
                        "medical_certificate": (
                            BytesIO(b"%PDF-1.4 certificate"),
                            "certificate.pdf",
                        ),
                    },
                ):
                    with self.assertRaisesRegex(ValueError, "does not match"):
                        blood_bridge.store_application_documents(required=True)

    def test_health_questionnaire_requires_all_answers(self):
        with self.assertRaisesRegex(ValueError, "Answer every"):
            blood_bridge.parse_health_questionnaire({"medical_conditions": "no"})
        answers = {
            "medical_conditions": "no",
            "heart_disease": "no",
            "diabetes": "no",
            "blood_pressure": "no",
            "hepatitis_b_or_c": "no",
            "major_surgery": "no",
            "bleeding_disorder": "no",
        }
        answers = blood_bridge.parse_health_questionnaire(
            {**answers, "details": "No additional details"}
        )
        self.assertEqual(answers["details"], "No additional details")

    def test_donor_age_limit_is_strictly_over_18_and_under_65(self):
        self.assertFalse(blood_bridge.donor_age_is_valid(18))
        self.assertTrue(blood_bridge.donor_age_is_valid(19))
        self.assertTrue(blood_bridge.donor_age_is_valid(64))
        self.assertFalse(blood_bridge.donor_age_is_valid(65))

    def test_phone_and_declaration_validation(self):
        self.assertTrue(blood_bridge.valid_phone_number("1234567890"))
        self.assertFalse(blood_bridge.valid_phone_number("12345"))
        self.assertFalse(blood_bridge.valid_phone_number("+911234567890"))
        declarations = {"consent_9": "true"}
        self.assertTrue(blood_bridge.donor_consent_complete(declarations))
        declarations["consent_9"] = "false"
        self.assertFalse(blood_bridge.donor_consent_complete(declarations))

    def test_requester_registration_rejects_an_existing_phone_number(self):
        with (
            patch("app.current_user", return_value=None),
            patch("app.phone_number_in_use", return_value=True),
        ):
            response = self.client.post(
                "/api/auth/register",
                json={
                    "name": "Requester",
                    "email": "requester@example.com",
                    "phone": "1234567890",
                    "password": "long-password",
                    "gender": "female",
                    "role": "requester",
                },
            )
        self.assertEqual(response.status_code, 409)
        self.assertIn("phone number is already registered", response.json["message"])

    def test_adding_requester_role_requires_the_existing_phone_number(self):
        donor = SimpleNamespace(
            email="donor@example.com",
            phone_number="1234567890",
            gender="female",
            requester=None,
        )
        with (
            patch("app.current_user", return_value=donor),
            patch("app.user_has_role", return_value=True),
        ):
            response = self.client.post(
                "/api/auth/register",
                json={
                    "name": "Donor",
                    "email": "donor@example.com",
                    "phone": "0987654321",
                    "gender": "female",
                    "role": "requester",
                },
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn("same phone number", response.json["message"])

    def test_donor_registration_rejects_age_boundaries(self):
        today = blood_bridge.date.today()
        questionnaire = {
            field: "no" for field in blood_bridge.QUESTIONNAIRE_FIELDS
        }
        base_data = {
            "name": "Donor",
            "email": "donor@example.com",
            "phone": "1234567890",
            "gender": "female",
            "address": "1 Main Street",
            "password": "long-password",
            "blood_group": "O+",
            "city": "Delhi",
            "identity_document_type": "aadhaar",
            "health_questionnaire": json.dumps(questionnaire),
            "consent_9": "true",
        }
        with patch("app.current_user", return_value=None):
            for age in (18, 65):
                with self.subTest(age=age):
                    response = self.client.post(
                        "/api/donors/register",
                        data={
                            **base_data,
                            "dob": today.replace(year=today.year - age).isoformat(),
                        },
                        content_type="multipart/form-data",
                    )
                    self.assertEqual(response.status_code, 400)
                    self.assertIn("older than 18", response.json["message"])

    def test_donor_cannot_use_accepted_only_routes_before_approval(self):
        donor = SimpleNamespace(
            user_id=2,
            role="donor",
            account_status="active",
            donor=SimpleNamespace(verification_status="pending"),
        )
        with patch("app.current_user", return_value=donor):
            response = self.client.get(
                "/api/donors/me", headers=self.auth_headers(self.donor_token)
            )
        self.assertEqual(response.status_code, 403)

    def test_non_admin_cannot_read_application_documents(self):
        donor = SimpleNamespace(user_id=2, role="donor", account_status="active")
        with patch("app.current_user", return_value=donor):
            response = self.client.get(
                "/api/medical-officer/applications/1/documents/identity",
                headers=self.auth_headers(self.donor_token),
            )
        self.assertEqual(response.status_code, 403)

    def test_main_admin_cannot_review_donor_applications(self):
        admin = SimpleNamespace(user_id=1, role="admin", account_status="active")
        with patch("app.current_user", return_value=admin):
            response = self.client.get(
                "/api/medical-officer/applications",
                headers=self.auth_headers(self.admin_token),
            )
        self.assertEqual(response.status_code, 403)

    def test_main_admin_cannot_download_application_documents(self):
        admin = SimpleNamespace(user_id=1, role="admin", account_status="active")
        with patch("app.current_user", return_value=admin):
            response = self.client.get(
                "/api/medical-officer/applications/1/documents/identity",
                headers=self.auth_headers(self.admin_token),
            )
        self.assertEqual(response.status_code, 403)

    def test_rejecting_or_marking_defective_requires_remarks(self):
        donor_application = SimpleNamespace(verification_status="pending")
        with (
            patch("app.current_user", return_value=SimpleNamespace(
                user_id=3, role="medical_officer", account_status="active"
            )),
            patch.object(blood_bridge.db.session, "execute") as execute,
            patch.object(blood_bridge.db.session, "commit") as commit,
        ):
            execute.return_value.scalar_one_or_none.return_value = donor_application
            for status in ("rejected", "defective"):
                response = self.client.patch(
                    "/api/medical-officer/applications/12/status",
                    json={"status": status, "remarks": " "},
                    headers=self.auth_headers(self.medical_officer_token),
                )
                self.assertEqual(response.status_code, 400)
            commit.assert_not_called()

    def test_medical_officer_can_mark_pending_application_defective(self):
        donor_application = SimpleNamespace(
            verification_status="pending",
            verification_remarks=None,
            availability_status="available",
        )
        with (
            patch("app.current_user", return_value=SimpleNamespace(
                user_id=3, role="medical_officer", account_status="active"
            )),
            patch.object(blood_bridge.db.session, "execute") as execute,
            patch.object(blood_bridge.db.session, "commit"),
        ):
            execute.return_value.scalar_one_or_none.return_value = donor_application
            response = self.client.patch(
                "/api/medical-officer/applications/12/status",
                json={"status": "defective", "remarks": "Replace the identity proof."},
                headers=self.auth_headers(self.medical_officer_token),
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(donor_application.verification_status, "defective")
        self.assertEqual(donor_application.verification_remarks, "Replace the identity proof.")
        self.assertEqual(donor_application.availability_status, "unavailable")


if __name__ == "__main__":
    unittest.main()
