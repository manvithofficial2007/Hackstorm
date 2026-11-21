import os
import tempfile
import unittest
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch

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
        answers = blood_bridge.parse_health_questionnaire(
            {
                "medical_conditions": "no",
                "prescription_medication": "yes",
                "recent_illness": "no",
                "details": "Current prescription",
            }
        )
        self.assertEqual(answers["details"], "Current prescription")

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
