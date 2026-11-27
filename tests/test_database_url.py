import os
import unittest
from unittest.mock import patch

os.environ.setdefault("MYSQL_PASSWORD", "test")

import app as blood_bridge


class DatabaseUrlTests(unittest.TestCase):
    def test_normalizes_supabase_postgresql_url_for_configured_driver(self):
        with patch.dict(
            os.environ,
            {
                "DATABASE_URL": (
                    "postgresql://postgres:secret@db.example.supabase.co:5432/postgres"
                )
            },
        ):
            self.assertEqual(
                blood_bridge.database_url(),
                "postgresql+psycopg2://postgres:secret@db.example.supabase.co:5432/postgres",
            )

    def test_preserves_mysql_url_support(self):
        mysql_url = "mysql+pymysql://root:secret@localhost:3306/blood_bridge"
        with patch.dict(os.environ, {"DATABASE_URL": mysql_url}):
            self.assertEqual(blood_bridge.database_url(), mysql_url)

    def test_rejects_unsupported_database_url(self):
        with patch.dict(os.environ, {"DATABASE_URL": "sqlite:///local.db"}):
            with self.assertRaisesRegex(RuntimeError, "SQLite is intentionally disabled"):
                blood_bridge.database_url()


if __name__ == "__main__":
    unittest.main()
