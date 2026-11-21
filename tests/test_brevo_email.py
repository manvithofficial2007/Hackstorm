import json
import os
import unittest
from email.message import EmailMessage
from unittest.mock import MagicMock, patch

os.environ.setdefault("MYSQL_PASSWORD", "test")
os.environ.setdefault("MYSQL_DATABASE", "blood_bridge")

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


if __name__ == "__main__":
    unittest.main()
