import json
import os
import unittest
from email.message import EmailMessage
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("MYSQL_PASSWORD", "test")
os.environ.setdefault("MYSQL_DATABASE", "blood_bridge")

import app as blood_bridge
from app import _send_brevo_email


class BrevoEmailTests(unittest.TestCase):
    def test_sends_plain_text_email_through_brevo_api(self):
        message = EmailMessage()
        message["Subject"] = "Blood request"
        message.set_content("A request matches your profile.")

        response = MagicMock()
        response.__enter__.return_value.status = 201
        with patch("app.urllib.request.urlopen", return_value=response) as urlopen:
            status = _send_brevo_email(
                "test-api-key",
                "Blood Bridge <notify@example.com>",
                "A Donor <donor@example.com>",
                message,
                10,
            )

        self.assertEqual(status, 201)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.brevo.com/v3/smtp/email")
        self.assertEqual(request.get_header("Api-key"), "test-api-key")
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(
            payload["sender"],
            {"email": "notify@example.com", "name": "Blood Bridge"},
        )
        self.assertEqual(
            payload["to"],
            [{"email": "donor@example.com", "name": "A Donor"}],
        )
        self.assertEqual(payload["subject"], "Blood request")
        self.assertIn("A request matches your profile.", payload["textContent"])
        self.assertNotIn("htmlContent", payload)

    def test_sends_html_alternative_through_brevo_api(self):
        message = EmailMessage()
        message["Subject"] = "Blood request"
        message.set_content("Blood group: O+")
        message.add_alternative("<strong>Blood group: O+</strong>", subtype="html")

        response = MagicMock()
        response.__enter__.return_value.status = 201
        with patch("app.urllib.request.urlopen", return_value=response) as urlopen:
            status = _send_brevo_email(
                "test-api-key",
                "notify@example.com",
                "donor@example.com",
                message,
                10,
            )

        self.assertEqual(status, 201)
        payload = json.loads(urlopen.call_args.args[0].data.decode("utf-8"))
        self.assertEqual(payload["textContent"], "Blood group: O+\n")
        self.assertEqual(payload["htmlContent"], "<strong>Blood group: O+</strong>\n")

    def test_blood_request_email_does_not_disclose_requested_units(self):
        donor = SimpleNamespace()
        user = SimpleNamespace(
            user_id=2,
            email="donor@example.com",
            full_name="A Donor",
        )
        query = MagicMock()
        query.join.return_value.filter.return_value.all.return_value = [(donor, user)]
        record = SimpleNamespace(
            request_id=55,
            blood_group="O+",
            required_units=3,
            hospital_name="City Hospital",
            city="Delhi",
            urgency="high",
            required_by=None,
        )

        with (
            patch.dict(
                os.environ,
                {
                    "BREVO_API_KEY": "test-api-key",
                    "BREVO_SENDER_EMAIL": "notify@example.com",
                },
            ),
            patch.object(blood_bridge.db.session, "query", return_value=query),
            patch.object(blood_bridge.db.session, "rollback"),
            patch.object(blood_bridge, "donor_is_eligible", return_value=True),
            patch.object(
                blood_bridge, "_send_brevo_email", return_value=201
            ) as send_email,
        ):
            result = blood_bridge.email_matching_donors(record, requester_user_id=1)

        self.assertEqual(result["status"], "sent")
        message = send_email.call_args.args[3]
        plain_body = message.get_body(preferencelist=("plain",))
        self.assertNotIn("unit", plain_body.get_content().lower())


if __name__ == "__main__":
    unittest.main()
