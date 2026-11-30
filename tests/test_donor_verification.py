import json
import os
import tempfile
import unittest
from datetime import datetime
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

    def test_active_accepted_donors_are_excluded_from_all_request_notifications(
        self,
    ):
        record = SimpleNamespace(request_id=55, blood_group="O+", city="Delhi")
        query = MagicMock()
        query.join.return_value.filter.return_value.all.return_value = []

        with (
            blood_bridge.app.app_context(),
            patch.object(blood_bridge.db.session, "query", return_value=query),
            patch.object(blood_bridge.db.session, "rollback"),
        ):
            blood_bridge.eligible_donors_for_request(record)

        eligible_filters = query.join.return_value.filter.call_args.args
        query.reset_mock()
        query.join.return_value.filter.return_value.all.return_value = []

        with (
            blood_bridge.app.app_context(),
            patch.object(blood_bridge.db.session, "query", return_value=query),
            patch.object(blood_bridge.db.session, "rollback"),
        ):
            result = blood_bridge.email_matching_donors(
                record, requester_user_id=None
            )

        email_filters = query.join.return_value.filter.call_args.args
        self.assertEqual(result["status"], "no_matching_donors")
        for filters in (eligible_filters, email_filters):
            compiled_filters = " ".join(
                str(expression.compile(compile_kwargs={"literal_binds": True}))
                for expression in filters
            )
            self.assertIn(
                "blood_request_donors.response_status = 'accepted'", compiled_filters
            )
            self.assertIn(
                "blood_request_donors.completed_at IS NULL", compiled_filters
            )
            self.assertIn("NOT (EXISTS", compiled_filters)

    def test_incoming_requests_excludes_requests_created_before_donor_registration(self):
        registered_at = datetime(2026, 1, 2, 12, 0)
        donor = SimpleNamespace(
            user_id=2,
            donor_id=20,
            blood_group="O+",
            availability_status="available",
            verification_status="accepted",
            created_at=registered_at,
            user=SimpleNamespace(city="Delhi"),
        )
        user = SimpleNamespace(
            user_id=2,
            role="donor",
            account_status="active",
            donor=donor,
        )
        donor_query = MagicMock()
        donor_query.filter_by.return_value.first.return_value = donor
        request_query = MagicMock()
        request_query.filter_by.return_value = request_query
        request_query.filter.return_value = request_query
        request_query.order_by.return_value.all.return_value = []

        with blood_bridge.app.app_context():
            with (
                patch.object(blood_bridge.db.session, "get", return_value=user),
                patch.object(blood_bridge.DonorDetails, "query", donor_query),
                patch.object(blood_bridge.BloodRequest, "query", request_query),
                patch("app.donor_is_eligible", return_value=True),
            ):
                response = self.client.get(
                    "/api/donors/incoming-requests",
                    headers=self.auth_headers(self.donor_token),
                )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, [])
        registration_cutoff = next(
            criterion
            for (criterion,), _kwargs in request_query.filter.call_args_list
            if "blood_requests.created_at >" in str(criterion)
        )
        self.assertIn(registered_at, registration_cutoff.compile().params.values())

    def test_my_requests_excludes_pending_matches_for_other_donors(self):
        donor = SimpleNamespace(donor_id=20, verification_status="accepted")
        user = SimpleNamespace(
            user_id=2,
            role="donor",
            account_status="active",
            donor=donor,
        )
        donor_query = MagicMock()
        donor_query.filter_by.return_value.first.return_value = donor
        request_query = MagicMock()
        request_query.filter_by.return_value.all.return_value = []
        request_query.join.return_value.filter.return_value.all.return_value = []

        with (
            blood_bridge.app.app_context(),
            patch.object(blood_bridge.db.session, "get", return_value=user),
            patch.object(blood_bridge.DonorDetails, "query", donor_query),
            patch.object(blood_bridge.BloodRequest, "query", request_query),
        ):
            response = self.client.get(
                "/api/blood-requests/mine?role=donor",
                headers=self.auth_headers(self.donor_token),
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, [])
        match_filters = request_query.join.return_value.filter.call_args.args
        compiled_filters = " ".join(
            str(expression.compile(compile_kwargs={"literal_binds": True}))
            for expression in match_filters
        )
        self.assertIn("blood_request_donors.response_status IN", compiled_filters)
        self.assertIn("'accepted'", compiled_filters)
        self.assertIn("'not_eligible'", compiled_filters)
        self.assertIn("'not_donated'", compiled_filters)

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

    def test_application_payload_reports_donation_certificate(self):
        donor = SimpleNamespace(
            donor_id=7,
            blood_group="O+",
            verification_status="pending",
            application_submitted_at=None,
            verification_remarks=None,
            identity_document_path="supabase://identity-proofs/a.pdf",
            medical_certificate_path="supabase://medical-certificates/b.pdf",
            donation_certificate_path="supabase://donation-certificates/c.pdf",
            age=25,
            date_of_birth=None,
            last_donation_date=None,
            availability_status="available",
            health_questionnaire={},
            identity_document_type="aadhaar",
            donor_consent_version="",
            donor_consent_at=None,
        )
        user = SimpleNamespace(
            full_name="Donor",
            email="donor@example.com",
            phone_number="1234567890",
            gender="male",
            address="Address",
            city="Mangaluru",
        )
        donor.user = user
        with blood_bridge.app.app_context():
            application = blood_bridge.serialize_donor_application(
                donor,
                include_details=True,
            )

        self.assertTrue(application["has_donation_certificate"])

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
                self.assertEqual(
                    set(saved),
                    {"identity_document", "medical_certificate", "donation_certificate"},
                )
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

    def test_application_documents_upload_to_their_private_supabase_buckets(self):
        uploaded_objects = []

        def record_upload(method, bucket, object_name, content=None, mimetype=None):
            uploaded_objects.append((method, bucket, object_name, content, mimetype))

        with (
            patch.object(blood_bridge, "SUPABASE_URL", "https://project.supabase.co"),
            patch.object(blood_bridge, "SUPABASE_SERVICE_ROLE_KEY", "service-role-key"),
            patch(
                "app.supabase_storage_request",
                side_effect=record_upload,
            ),
            blood_bridge.app.test_request_context(
                "/api/donors/register",
                method="POST",
                data={
                    "identity_document": (
                        BytesIO(b"%PDF-1.4 identity"),
                        "identity.pdf",
                    ),
                    "medical_certificate": (
                        BytesIO(b"\x89PNG\r\n\x1a\ncertificate"),
                        "certificate.png",
                    ),
                },
            ),
        ):
            saved, created = blood_bridge.store_application_documents(required=True)

        self.assertRegex(
            saved["identity_document"],
            r"^supabase://identity-proofs/[a-f0-9]{48}\.pdf$",
        )
        self.assertRegex(
            saved["medical_certificate"],
            r"^supabase://medical-certificates/[a-f0-9]{48}\.png$",
        )
        self.assertEqual(created, [saved["identity_document"], saved["medical_certificate"]])
        self.assertEqual(
            [item[1] for item in uploaded_objects],
            ["identity-proofs", "medical-certificates"],
        )
        self.assertEqual([item[4] for item in uploaded_objects], ["application/pdf", "image/png"])

    def test_supabase_storage_upload_uses_private_object_endpoint_and_server_key(self):
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = b'{"Key":"object"}'
        object_name = f"{'c' * 48}.pdf"
        with (
            patch.object(blood_bridge, "SUPABASE_URL", "https://project.supabase.co"),
            patch.object(
                blood_bridge, "SUPABASE_SERVICE_ROLE_KEY", "server-only-test-key"
            ),
            patch(
                "app.urllib.request.urlopen",
                return_value=response,
            ) as urlopen,
        ):
            result = blood_bridge.supabase_storage_request(
                "POST",
                "identity-proofs",
                object_name,
                content=b"%PDF-1.4 document",
                mimetype="application/pdf",
            )

        request = urlopen.call_args.args[0]
        self.assertEqual(result, b'{"Key":"object"}')
        self.assertEqual(
            request.full_url,
            f"https://project.supabase.co/storage/v1/object/identity-proofs/{object_name}",
        )
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Apikey"), "server-only-test-key")
        self.assertEqual(request.data, b"%PDF-1.4 document")

    def test_application_document_upload_rejects_files_over_two_megabytes(self):
        oversized_pdf = b"%PDF-" + b"a" * blood_bridge.MAX_DOCUMENT_SIZE
        with blood_bridge.app.test_request_context(
            "/api/donors/register",
            method="POST",
            data={
                "identity_document": (BytesIO(oversized_pdf), "identity.pdf"),
                "medical_certificate": (
                    BytesIO(b"%PDF-1.4 certificate"),
                    "certificate.pdf",
                ),
            },
        ):
            with self.assertRaisesRegex(ValueError, "2 MB or smaller"):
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

    def test_admin_request_details_include_attender_contact(self):
        accepted_at = datetime(2026, 1, 1)
        donor = SimpleNamespace(
            donor_id=2,
            user_id=2,
            blood_group="O+",
            age=25,
            user=SimpleNamespace(
                full_name="Donor",
                city="Delhi",
                phone_number="5550000002",
            ),
        )
        record = SimpleNamespace(
            request_id=55,
            blood_group="O+",
            required_units=2,
            hospital_name="City Hospital",
            city="Delhi",
            urgency="high",
            required_by=None,
            purpose="surgery",
            request_status="pending",
            created_at=datetime(2026, 1, 1),
            accepted_at=accepted_at,
            accepted_donor=None,
            donor_matches=[
                SimpleNamespace(
                    donor_id=2,
                    donor=donor,
                    accepted_at=accepted_at,
                    completed_at=None,
                    response_status="not_donated",
                )
            ],
            patient_name="Patient",
            patient_age=30,
            requester=None,
            attender_name="Attender Name",
            attender_phone="9999999999",
            attender_email="attender@example.com",
        )

        payload = blood_bridge.serialize_request(record, viewer_role="admin")

        self.assertEqual(
            payload["attender"],
            {
                "name": "Attender Name",
                "phone": "9999999999",
                "email": "attender@example.com",
            },
        )
        self.assertEqual(payload["accepted_donors"][0]["status"], "not_donated")
        self.assertEqual(payload["matched_units"], 0)
        donor_payload = blood_bridge.serialize_request(
            record, viewer_role="donor", viewer_user_id=2
        )
        self.assertEqual(donor_payload["donor_status"], "not_donated")

    def test_donor_age_limit_is_strictly_over_18_and_under_65(self):
        self.assertFalse(blood_bridge.donor_age_is_valid(18))
        self.assertTrue(blood_bridge.donor_age_is_valid(19))
        self.assertTrue(blood_bridge.donor_age_is_valid(64))
        self.assertFalse(blood_bridge.donor_age_is_valid(65))

    def test_request_progress_counts_only_completed_donations(self):
        donors = [
            SimpleNamespace(
                donor_id=donor_id,
                user_id=donor_id,
                blood_group="O+",
                age=25,
                user=SimpleNamespace(
                    full_name=f"Donor {donor_id}",
                    city="Delhi",
                    phone_number=f"55500000{donor_id:02d}",
                ),
            )
            for donor_id in (2, 3, 4)
        ]
        record = SimpleNamespace(
            request_id=55,
            patient_name="Patient",
            patient_age=30,
            required_units=3,
            blood_group="O+",
            hospital_name="City Hospital",
            city="Delhi",
            urgency="high",
            request_status="pending",
            accepted_donor_id=None,
            accepted_donor=None,
            accepted_at=None,
            created_at=datetime(2026, 1, 1),
            requester=SimpleNamespace(user_id=10),
            donor_matches=[
                SimpleNamespace(
                    donor_id=2,
                    donor=donors[0],
                    accepted_at=datetime(2026, 1, 1),
                    completed_at=None,
                    response_status="accepted",
                ),
                SimpleNamespace(
                    donor_id=3,
                    donor=donors[1],
                    accepted_at=datetime(2026, 1, 1),
                    completed_at=datetime(2026, 1, 2),
                    response_status="accepted",
                ),
                SimpleNamespace(
                    donor_id=4,
                    donor=donors[2],
                    accepted_at=datetime(2026, 1, 1),
                    completed_at=None,
                    response_status="pending",
                ),
            ],
        )

        payload = blood_bridge.serialize_request(
            record, viewer_role="requester", viewer_user_id=10
        )

        self.assertEqual(payload["matched_units"], 2)
        self.assertEqual(payload["successful_units"], 1)
        self.assertEqual(payload["remaining_units"], 2)
        self.assertEqual(len(payload["accepted_donors"]), 2)

    def test_reraised_acceptance_capacity_releases_previous_pending_acceptances(self):
        reraised_at = datetime(2026, 1, 3)
        query = MagicMock()
        query.filter_by.return_value.order_by.return_value.first.return_value = (
            SimpleNamespace(created_at=reraised_at)
        )
        matches = [
            SimpleNamespace(
                response_status="accepted",
                completed_at=datetime(2026, 1, 2),
                accepted_at=datetime(2026, 1, 1),
            ),
            SimpleNamespace(
                response_status="accepted",
                completed_at=None,
                accepted_at=datetime(2026, 1, 1),
            ),
            SimpleNamespace(
                response_status="accepted",
                completed_at=None,
                accepted_at=datetime(2026, 1, 4),
            ),
            SimpleNamespace(
                response_status="pending",
                completed_at=None,
                accepted_at=datetime(2026, 1, 4),
            ),
        ]

        with (
            blood_bridge.app.app_context(),
            patch.object(blood_bridge.BloodRequestReraise, "query", query),
        ):
            units = blood_bridge.accepted_units_in_current_round(
                SimpleNamespace(request_id=55), matches
            )

        self.assertEqual(units, 2)

    def test_not_eligible_status_is_visible_to_requester_and_donor(self):
        accepted_at = datetime(2026, 1, 1)
        donor = SimpleNamespace(
            donor_id=2,
            user_id=2,
            blood_group="O+",
            age=25,
            user=SimpleNamespace(
                full_name="Donor",
                city="Delhi",
                phone_number="5550000002",
            ),
        )
        requester_user = SimpleNamespace(
            user_id=10, full_name="Requester", phone_number="5550000010"
        )
        record = SimpleNamespace(
            request_id=55,
            patient_name="Patient",
            patient_age=30,
            required_units=2,
            blood_group="O+",
            hospital_name="City Hospital",
            city="Delhi",
            urgency="high",
            request_status="pending",
            accepted_donor_id=2,
            accepted_donor=donor,
            accepted_at=accepted_at,
            created_at=accepted_at,
            requester=SimpleNamespace(user_id=10, user=requester_user),
            donor_matches=[
                SimpleNamespace(
                    donor_id=2,
                    donor=donor,
                    accepted_at=accepted_at,
                    completed_at=None,
                    response_status="not_eligible",
                )
            ],
        )

        requester_view = blood_bridge.serialize_request(
            record, viewer_role="requester", viewer_user_id=10
        )
        donor_view = blood_bridge.serialize_request(
            record, viewer_role="donor", viewer_user_id=2
        )

        self.assertEqual(requester_view["accepted_donors"][0]["status"], "not_eligible")
        self.assertEqual(requester_view["successful_units"], 0)
        self.assertEqual(donor_view["donor_status"], "not_eligible")

    def test_reraise_notifications_exclude_donors_who_already_responded(self):
        donors = [
            (SimpleNamespace(donor_id=donor_id), SimpleNamespace(user_id=donor_id))
            for donor_id in range(2, 8)
        ]
        existing_matches = [
            SimpleNamespace(
                donor_id=2, response_status="accepted", completed_at=None
            ),
            SimpleNamespace(
                donor_id=3, response_status="declined", completed_at=None
            ),
            SimpleNamespace(
                donor_id=4, response_status="medically_unfit", completed_at=None
            ),
            SimpleNamespace(
                donor_id=5, response_status="accepted", completed_at=datetime(2026, 1, 2)
            ),
            SimpleNamespace(
                donor_id=6,
                response_status="pending",
                completed_at=None,
                notified_at=None,
            ),
        ]
        association_query = MagicMock()
        association_query.filter_by.return_value.with_for_update.return_value.all.return_value = (
            existing_matches
        )
        notification_query = MagicMock()
        notification_query.filter_by.return_value.order_by.return_value.first.return_value = (
            None
        )
        added = []
        record = SimpleNamespace(
            request_id=55,
            blood_group="O+",
            hospital_name="City Hospital",
            city="Delhi",
            required_by=None,
        )

        with (
            blood_bridge.app.app_context(),
            patch(
                "app.eligible_donors_for_request", return_value=donors
            ),
            patch.object(
                blood_bridge.BloodRequestDonor, "query", association_query
            ),
            patch.object(blood_bridge.Notification, "query", notification_query),
            patch.object(blood_bridge.db.session, "add", side_effect=added.append),
        ):
            notified = blood_bridge.notify_eligible_donors(record, requester_user_id=1)

        self.assertEqual([user.user_id for _, user in notified], [6, 7])
        self.assertIsNotNone(existing_matches[-1].notified_at)
        new_matches = [
            item
            for item in added
            if isinstance(item, blood_bridge.BloodRequestDonor)
        ]
        self.assertEqual(len(new_matches), 1)
        self.assertEqual(new_matches[0].response_status, "pending")
        self.assertEqual(
            sum(isinstance(item, blood_bridge.Notification) for item in added), 2
        )

    def test_phone_and_declaration_validation(self):
        self.assertTrue(blood_bridge.valid_phone_number("1234567890"))
        self.assertFalse(blood_bridge.valid_phone_number("12345"))
        self.assertFalse(blood_bridge.valid_phone_number("+911234567890"))
        declarations = {"consent_9": "true"}
        self.assertTrue(blood_bridge.donor_consent_complete(declarations))
        declarations["consent_9"] = "false"
        self.assertFalse(blood_bridge.donor_consent_complete(declarations))

    def test_requester_registration_is_disabled(self):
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
                    "password": "long-password1",
                    "gender": "female",
                    "role": "requester",
                },
            )
        self.assertEqual(response.status_code, 410)
        self.assertIn("no longer available", response.json["message"])

    def test_adding_requester_role_is_disabled(self):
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
        self.assertEqual(response.status_code, 410)
        self.assertIn("no longer available", response.json["message"])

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
            "password": "long-password1",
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

    def test_unnotified_donor_cannot_accept_request(self):
        donor = SimpleNamespace(
            donor_id=20,
            user_id=2,
            age=25,
            blood_group="O+",
            availability_status="available",
            verification_status="accepted",
            user=SimpleNamespace(city="Delhi"),
        )
        user = SimpleNamespace(
            user_id=2,
            role="donor",
            account_status="active",
            donor=donor,
        )
        record = SimpleNamespace(
            request_id=55,
            request_status="pending",
            blood_group="O+",
            city="Delhi",
            required_units=1,
            accepted_donor_id=None,
            accepted_donor=None,
            accepted_at=None,
            donor_matches=[],
        )
        execute_result = MagicMock()
        execute_result.scalar_one_or_none.return_value = record
        donor_query = MagicMock()
        donor_query.filter_by.return_value.first.return_value = donor
        matches_query = MagicMock()
        matches_query.filter_by.return_value.with_for_update.return_value.all.return_value = []

        with (
            blood_bridge.app.app_context(),
            patch("app.current_user", return_value=user),
            patch("app.donor_is_eligible", return_value=True),
            patch("app.donor_age_is_valid", return_value=True),
            patch.object(blood_bridge.DonorDetails, "query", donor_query),
            patch.object(blood_bridge.BloodRequestDonor, "query", matches_query),
            patch.object(blood_bridge.db.session, "execute", return_value=execute_result),
            patch.object(blood_bridge.db.session, "add") as add,
        ):
            response = self.client.post(
                "/api/blood-requests/55/accept",
                headers=self.auth_headers(self.donor_token),
            )

        self.assertEqual(response.status_code, 403)
        add.assert_not_called()

    def test_multi_unit_request_stays_open_until_each_unit_has_a_donor(self):
        requester_user = SimpleNamespace(
            user_id=10, full_name="Requester", phone_number="1111111111"
        )
        record = SimpleNamespace(
            request_id=55,
            requester_id=10,
            patient_name="Patient",
            patient_age=30,
            blood_group="O+",
            required_units=3,
            hospital_name="City Hospital",
            city="Delhi",
            urgency="high",
            request_status="pending",
            accepted_donor_id=None,
            accepted_donor=None,
            accepted_at=None,
            created_at=datetime(2026, 1, 1),
            requester=SimpleNamespace(user_id=10, user=requester_user),
            donor_matches=[
                SimpleNamespace(
                    request_id=55,
                    donor_id=donor_id,
                    response_status="pending",
                    accepted_at=datetime(2026, 1, 1),
                    completed_at=None,
                    notified_at=datetime(2026, 1, 1),
                    acceptance_email_sent_at=None,
                )
                for donor_id in (2, 3, 4)
            ],
        )
        execute_result = MagicMock()
        execute_result.scalar_one_or_none.return_value = record
        association_query = MagicMock()

        def create_match(**values):
            return SimpleNamespace(**values, completed_at=None)

        def add_match(match):
            record.donor_matches.append(match)

        def load_matches(**_filters):
            locked_query = SimpleNamespace(
                all=lambda: list(record.donor_matches),
                first=lambda: record.donor_matches[0] if record.donor_matches else None,
            )
            return SimpleNamespace(with_for_update=lambda: locked_query)

        association_model = MagicMock(side_effect=create_match)
        association_model.query = association_query
        association_query.filter_by.side_effect = load_matches
        reraise_query = MagicMock()
        reraise_query.filter_by.return_value.order_by.return_value.first.return_value = (
            None
        )

        with (
            blood_bridge.app.app_context(),
            patch("app.donor_age_is_valid", return_value=True),
            patch("app.donor_is_eligible", return_value=True),
            patch.object(blood_bridge.db.session, "execute", return_value=execute_result),
            patch.object(blood_bridge.db.session, "add", side_effect=add_match),
            patch.object(blood_bridge.db.session, "commit"),
            patch.object(blood_bridge.db.session, "rollback"),
            patch.object(blood_bridge, "BloodRequestDonor", association_model),
            patch.object(blood_bridge.BloodRequestReraise, "query", reraise_query),
        ):
            for donor_id in (2, 3, 4):
                donor_user = SimpleNamespace(
                    user_id=donor_id,
                    role="donor",
                    account_status="active",
                    donor=None,
                )
                donor = SimpleNamespace(
                    donor_id=donor_id,
                    user_id=donor_id,
                    age=25,
                    blood_group="O+",
                    availability_status="available",
                    verification_status="accepted",
                    user=SimpleNamespace(
                        city="Delhi",
                        user_id=donor_id,
                        full_name=f"Donor {donor_id}",
                        phone_number=f"55500000{donor_id:02d}",
                    ),
                )
                donor_user.donor = donor
                next(
                    match
                    for match in record.donor_matches
                    if match.donor_id == donor_id
                ).donor = donor
                donor_query = MagicMock()
                donor_query.filter_by.return_value.first.return_value = donor

                with (
                    patch("app.current_user", return_value=donor_user),
                    patch.object(blood_bridge.DonorDetails, "query", donor_query),
                ):
                    response = self.client.post(
                        "/api/blood-requests/55/accept",
                        headers=self.auth_headers(self.donor_token),
                    )

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json["request"]["matched_units"], donor_id - 1)
                expected_status = "accepted" if donor_id == 4 else "pending"
                self.assertEqual(response.json["request"]["status"], expected_status)
                self.assertEqual(
                    response.json["request"]["attender"]["phone"], "1111111111"
                )

                requester_view = blood_bridge.serialize_request(
                    record, viewer_role="requester", viewer_user_id=10
                )
                self.assertEqual(requester_view["matched_units"], donor_id - 1)
                self.assertEqual(len(requester_view["accepted_donors"]), donor_id - 1)
                self.assertEqual(
                    requester_view["accepted_donors"][-1]["phone"],
                    f"55500000{donor_id:02d}",
                )

    def test_marking_donor_not_donated_releases_them_and_keeps_request_pending(self):
        donor = SimpleNamespace(
            last_donation_date=None,
            eligible_status="eligible",
            availability_status="available",
        )
        match = SimpleNamespace(
            response_status="accepted",
            completed_at=None,
            donor=donor,
        )
        record = SimpleNamespace(
            request_id=55,
            request_status="accepted",
            accepted_donor_id=2,
            accepted_at=datetime(2026, 1, 1),
        )
        execute_result = MagicMock()
        execute_result.scalar_one_or_none.return_value = record
        association_query = MagicMock()
        association_query.filter_by.return_value.with_for_update.return_value.first.return_value = (
            match
        )
        association_model = MagicMock()
        association_model.query = association_query
        admin = SimpleNamespace(user_id=1, role="admin", account_status="active")

        with (
            blood_bridge.app.app_context(),
            patch("app.current_user", return_value=admin),
            patch.object(blood_bridge.db.session, "execute", return_value=execute_result),
            patch.object(blood_bridge.db.session, "commit"),
            patch.object(blood_bridge.db.session, "rollback"),
            patch.object(blood_bridge, "BloodRequestDonor", association_model),
            patch(
                "app.serialize_request",
                return_value={"status": "pending"},
            ),
            patch("app.notify_eligible_donors") as notify_donors,
            patch("app.email_matching_donors") as email_donors,
        ):
            response = self.client.patch(
                "/api/blood-requests/55/not-donated",
                json={"donor_id": 2},
                headers=self.auth_headers(self.admin_token),
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["request"]["status"], "pending")
        self.assertEqual(match.response_status, "not_donated")
        self.assertIsNone(record.accepted_donor_id)
        self.assertIsNone(record.accepted_at)
        self.assertIsNone(match.completed_at)
        self.assertIsNone(donor.last_donation_date)
        self.assertEqual(donor.eligible_status, "eligible")
        self.assertEqual(donor.availability_status, "available")
        notify_donors.assert_not_called()
        email_donors.assert_not_called()

    def test_only_admin_can_mark_donation_not_donated(self):
        non_admin_users = [
            SimpleNamespace(
                user_id=2,
                role="donor",
                account_status="active",
                donor=SimpleNamespace(verification_status="accepted"),
            ),
            SimpleNamespace(user_id=10, role="requester", account_status="active"),
        ]
        for user in non_admin_users:
            with patch("app.current_user", return_value=user):
                response = self.client.patch(
                    "/api/blood-requests/55/not-donated",
                    json={"donor_id": 2},
                    headers=self.auth_headers(self.donor_token),
                )
            self.assertEqual(response.status_code, 403)

    def test_only_admin_can_confirm_each_donor_completion(self):
        donor = SimpleNamespace(
            user_id=2,
            role="donor",
            account_status="active",
            donor=SimpleNamespace(verification_status="accepted"),
            requester=None,
        )
        with patch("app.current_user", return_value=donor):
            response = self.client.patch(
                "/api/blood-requests/55/complete",
                json={"donor_id": 2},
                headers=self.auth_headers(self.donor_token),
            )
        self.assertEqual(response.status_code, 403)

        legacy_requester = SimpleNamespace(
            user_id=10,
            role="requester",
            account_status="active",
        )
        with patch("app.current_user", return_value=legacy_requester):
            response = self.client.patch(
                "/api/blood-requests/55/complete",
                json={"donor_id": 2},
                headers=self.auth_headers(self.donor_token),
            )
        self.assertEqual(response.status_code, 403)

        requester_user = SimpleNamespace(
            user_id=10, full_name="Requester", phone_number="1111111111"
        )
        donors = [
            SimpleNamespace(
                donor_id=donor_id,
                user_id=donor_id,
                age=25,
                blood_group="O+",
                last_donation_date=None,
                eligible_status="eligible",
                availability_status="available",
                user=SimpleNamespace(
                    user_id=donor_id,
                    full_name=f"Donor {donor_id}",
                    phone_number=f"55500000{donor_id:02d}",
                    city="Delhi",
                ),
            )
            for donor_id in (2, 3)
        ]
        accepted_at = datetime(2026, 1, 1)
        matches = [
            SimpleNamespace(
                request_id=55,
                donor_id=donor.donor_id,
                donor=donor,
                accepted_at=accepted_at,
                completed_at=None,
            )
            for donor in donors
        ]
        record = SimpleNamespace(
            request_id=55,
            requester_id=20,
            patient_name="Patient",
            patient_age=30,
            blood_group="O+",
            required_units=2,
            hospital_name="City Hospital",
            city="Delhi",
            urgency="high",
            request_status="accepted",
            accepted_donor_id=2,
            accepted_donor=donors[0],
            accepted_at=accepted_at,
            created_at=datetime(2026, 1, 1),
            requester=SimpleNamespace(user_id=10, user=requester_user),
            donor_matches=matches,
        )
        execute_result = MagicMock()
        execute_result.scalar_one_or_none.return_value = record
        association_query = MagicMock()
        association_model = MagicMock()
        association_model.query = association_query

        def load_matches(**filters):
            if "donor_id" in filters:
                match = next(
                    item for item in matches if item.donor_id == filters["donor_id"]
                )
                locked_query = SimpleNamespace(first=lambda: match)
            else:
                locked_query = SimpleNamespace(all=lambda: list(matches))
            return SimpleNamespace(with_for_update=lambda: locked_query)

        association_query.filter_by.side_effect = load_matches
        admin = SimpleNamespace(user_id=1, role="admin", account_status="active")
        with (
            blood_bridge.app.app_context(),
            patch("app.current_user", return_value=admin),
            patch.object(blood_bridge.db.session, "execute", return_value=execute_result),
            patch.object(blood_bridge.db.session, "add"),
            patch.object(blood_bridge.db.session, "commit"),
            patch.object(blood_bridge.db.session, "rollback"),
            patch.object(blood_bridge, "BloodRequestDonor", association_model),
        ):
            for donor_id, expected_status in ((2, "accepted"), (3, "completed")):
                response = self.client.patch(
                    "/api/blood-requests/55/complete",
                    json={"donor_id": donor_id},
                    headers=self.auth_headers(self.admin_token),
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json["request"]["status"], expected_status)

        self.assertTrue(all(match.completed_at for match in matches))
        self.assertEqual(record.request_status, "completed")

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

    def test_medical_officer_document_is_returned_inline_for_preview(self):
        filename = f"{'a' * 48}.pdf"
        donor = SimpleNamespace(identity_document_path=filename)
        medical_officer = SimpleNamespace(
            user_id=3, role="medical_officer", account_status="active"
        )
        with tempfile.TemporaryDirectory() as upload_dir:
            with open(os.path.join(upload_dir, filename), "wb") as document:
                document.write(b"%PDF-1.4 preview")
            with (
                patch.object(blood_bridge, "PRIVATE_UPLOAD_DIR", upload_dir),
                patch("app.current_user", return_value=medical_officer),
                patch.object(blood_bridge.db.session, "get", return_value=donor),
            ):
                response = self.client.get(
                    "/api/medical-officer/applications/1/documents/identity",
                    headers=self.auth_headers(self.medical_officer_token),
                )
            try:
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.mimetype, "application/pdf")
                self.assertIn("inline", response.headers["Content-Disposition"])
            finally:
                response.close()

    def test_medical_officer_downloads_supabase_documents_from_private_bucket(self):
        object_name = f"{'b' * 48}.pdf"
        donor = SimpleNamespace(
            identity_document_path=f"supabase://identity-proofs/{object_name}"
        )
        medical_officer = SimpleNamespace(
            user_id=3, role="medical_officer", account_status="active"
        )
        with (
            patch("app.current_user", return_value=medical_officer),
            patch.object(blood_bridge.db.session, "get", return_value=donor),
            patch.object(
                blood_bridge,
                "supabase_storage_request",
                return_value=b"%PDF-1.4 private preview",
            ) as storage_request,
        ):
            response = self.client.get(
                "/api/medical-officer/applications/1/documents/identity",
                headers=self.auth_headers(self.medical_officer_token),
            )
        try:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.mimetype, "application/pdf")
            storage_request.assert_called_once_with(
                "GET", "identity-proofs", object_name
            )
        finally:
            response.close()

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
