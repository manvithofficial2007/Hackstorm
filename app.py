import hashlib
import hmac
import html
import json
import math
import os
import re
import secrets
import smtplib
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, parseaddr
from functools import wraps
from io import BytesIO

import click
from flask import Flask, jsonify, request, send_file, send_from_directory
from flask_cors import CORS
from flask_jwt_extended import JWTManager, create_access_token, get_jwt_identity, jwt_required
from itsdangerous import BadSignature, URLSafeTimedSerializer
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import BigInteger, inspect, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

if __name__ == "__main__":
    sys.modules.setdefault("app", sys.modules[__name__])

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FRONTEND_DIR = os.path.join(BASE_DIR, "frontend")
DONATION_INTERVAL_DAYS = int(os.getenv("DONATION_INTERVAL_DAYS", "90"))
PRIVATE_UPLOAD_DIR = os.getenv(
    "PRIVATE_UPLOAD_DIR", os.path.join(BASE_DIR, "instance", "private_uploads")
)
MAX_DOCUMENT_SIZE = 2 * 1024 * 1024
SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
SUPABASE_DOCUMENT_BUCKETS = {
    "identity_document": "identity-proofs",
    "medical_certificate": "medical-certificates",
    "donation_certificate": "donation-certificates",
}
SUPABASE_STORAGE_REFERENCE = re.compile(
    r"supabase://(identity-proofs|medical-certificates|donation-certificates)/"
    r"([a-f0-9]{48}\.(?:pdf|jpg|jpeg|png))"
)
if bool(SUPABASE_URL) != bool(SUPABASE_SERVICE_ROLE_KEY):
    raise RuntimeError(
        "Set both SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY to enable Supabase Storage."
    )
if SUPABASE_URL:
    supabase_url_parts = urllib.parse.urlsplit(SUPABASE_URL)
    if supabase_url_parts.scheme != "https" or not supabase_url_parts.netloc:
        raise RuntimeError("SUPABASE_URL must be an HTTPS project URL.")
DONOR_CONSENT_VERSION = "1.0"
REQUEST_EMAIL_OTP_TTL_MINUTES = 10
REQUEST_EMAIL_OTP_RESEND_SECONDS = 60
REQUEST_EMAIL_OTP_MAX_ATTEMPTS = 5
REQUEST_TRACKING_SESSION_TTL_SECONDS = 15 * 60
VALID_GENDERS = {"female", "male", "non-binary", "prefer_not_to_say"}
DONOR_CONSENT_FIELDS = ("consent_9",)
ALLOWED_DOCUMENTS = {
    ".pdf": (b"%PDF-", "application/pdf"),
    ".jpg": (b"\xff\xd8\xff", "image/jpeg"),
    ".jpeg": (b"\xff\xd8\xff", "image/jpeg"),
    ".png": (b"\x89PNG\r\n\x1a\n", "image/png"),
}
QUESTIONNAIRE_FIELDS = (
    "medical_conditions",
    "heart_disease",
    "diabetes",
    "blood_pressure",
    "hepatitis_b_or_c",
    "major_surgery",
    "bleeding_disorder",
)
HOSPITAL_CITIES = {
    "Mangalore": {"city": "Mangaluru", "state": "Karnataka", "enabled": True},
    "Bengaluru": {"city": "Bengaluru", "state": "Karnataka", "enabled": True},
    "Mysore": {"city": "Mysuru", "state": "Karnataka", "enabled": True},
    "Udupi": {"city": "Udupi", "state": "Karnataka", "enabled": True},
}
HOSPITAL_CITY_ALIASES = {
    "mangalore": "Mangaluru",
    "mangaluru": "Mangaluru",
    "bangalore": "Bengaluru",
    "bengaluru": "Bengaluru",
    "bengaluru city": "Bengaluru",
    "shimoga": "Shivamogga",
    "shivamogga": "Shivamogga",
    "mysore": "Mysuru",
    "mysuru": "Mysuru",
    "udupi": "Udupi",
}
HOSPITAL_DISTRICT_ALIASES = {
    "mangalore": "Dakshina Kannada",
    "dakshina kannada": "Dakshina Kannada",
    "bangalore": "Bengaluru Urban",
    "bengaluru urban": "Bengaluru Urban",
    "shimoga": "Shivamogga",
    "shivamogga": "Shivamogga",
    "mysore": "Mysuru",
    "mysuru": "Mysuru",
    "udupi": "Udupi",
}
# Canonical city name → all city column values used in the hospitals table (CSV may use
# different spellings than the internal canonical form).
HOSPITAL_CITY_VARIANTS = {
    "Mangaluru": ["Mangaluru", "Mangalore"],
    "Bengaluru": ["Bengaluru", "Bengaluru City", "Bangalore"],
    "Mysuru": ["Mysuru", "Mysore"],
    "Udupi": ["Udupi"],
    "Shivamogga": ["Shivamogga", "Shimoga"],
}
MANGALURU_DIRECTORY_CITY = "Mangaluru"
# KMC Hospital ↔ KMC Blood Bank association (Mangalore only).
# The hospital name must match the hospitals table display name exactly.
# The blood bank email is its unique stable identifier in the blood_banks table.
# The LifeLink external blood bank ID identifies the same bank via the LifeLink API.
KMC_HOSPITAL_NAME = "KMC Hospital"
KMC_BLOOD_BANK_EMAIL = "bloodbank@kmchospital.ac.in"
KMC_BLOOD_BANK_LIFELINK_ID = "kmc-hospital-mangalore-001"
KMC_ASSOCIATED_HOSPITAL_LABEL = "KMC Hospital, Mangalore"
# Curated physical-location relationship for the identified KMC blood bank.
KMC_BLOOD_BANK_INSIDE_PREMISES = True
GOOGLE_ROUTES_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
GOOGLE_DISTANCE_CACHE_DAYS = 29
OSM_GEOCODE_CACHE_DAYS = 30
_osm_geocode_lock = threading.Lock()
_last_osm_geocode_at = 0.0
HOSPITAL_SYNC_INTERVAL_SECONDS = int(
    os.getenv("HOSPITAL_SYNC_INTERVAL_SECONDS", str(7 * 24 * 60 * 60))
)
HOSPITAL_SYNC_RETRY_SECONDS = int(
    os.getenv("HOSPITAL_SYNC_RETRY_SECONDS", str(15 * 60))
)
if HOSPITAL_SYNC_INTERVAL_SECONDS < 1 or HOSPITAL_SYNC_RETRY_SECONDS < 1:
    raise RuntimeError("Hospital synchronization intervals must be positive.")


def database_url():
    """Select MySQL or PostgreSQL explicitly; never fall back to another database."""
    database_url = os.getenv("DATABASE_URL")
    if database_url:
        parsed_url = make_url(database_url)
        if parsed_url.drivername in {"postgres", "postgresql"}:
            parsed_url = parsed_url.set(drivername="postgresql+psycopg2")
        if parsed_url.drivername not in {"mysql+pymysql", "postgresql+psycopg2"}:
            raise RuntimeError(
                "DATABASE_URL must use mysql+pymysql or postgresql[+psycopg2]. "
                "SQLite is intentionally disabled."
            )
        database_backend = parsed_url.get_backend_name()
        expected_database = (
            os.getenv("MYSQL_DATABASE", "blood_bridge")
            if database_backend == "mysql"
            else os.getenv("POSTGRES_DATABASE", "postgres")
        )
        if parsed_url.database != expected_database:
            raise RuntimeError(
                f"DATABASE_URL must target the {expected_database!r} "
                f"{database_backend} database."
            )
        return parsed_url.render_as_string(hide_password=False)

    if "MYSQL_PASSWORD" not in os.environ:
        raise RuntimeError(
            "Database credentials are not configured. Set DATABASE_URL for PostgreSQL, "
            "or MYSQL_PASSWORD (and optionally MYSQL_HOST, MYSQL_PORT, MYSQL_USER, "
            "MYSQL_DATABASE) for MySQL."
        )

    return URL.create(
        "mysql+pymysql",
        username=os.getenv("MYSQL_USER", "root"),
        password=os.environ["MYSQL_PASSWORD"],
        host=os.getenv("MYSQL_HOST", "127.0.0.1"),
        port=int(os.getenv("MYSQL_PORT", "3306")),
        database=os.getenv("MYSQL_DATABASE", "blood_bridge"),
        query={"charset": "utf8mb4"},
    ).render_as_string(hide_password=False)


def utc_now_naive():
    return datetime.now(timezone.utc).replace(tzinfo=None)


database_uri = database_url()
database_url_info = make_url(database_uri)
database_backend = database_url_info.get_backend_name()
database_host = (database_url_info.host or "localhost").lower()
remote_database = database_host not in {"localhost", "127.0.0.1", "::1"}

app = Flask(__name__, static_folder=FRONTEND_DIR, static_url_path="")
trusted_proxy_count = int(os.getenv("TRUSTED_PROXY_COUNT", "0"))
if trusted_proxy_count < 0:
    raise RuntimeError("TRUSTED_PROXY_COUNT cannot be negative.")
if trusted_proxy_count:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=trusted_proxy_count)
app.config.update(
    SQLALCHEMY_DATABASE_URI=database_uri,
    SQLALCHEMY_TRACK_MODIFICATIONS=False,
    SQLALCHEMY_ENGINE_OPTIONS=(
        {
            "connect_args": (
                {"sslmode": "require"}
                if database_backend == "postgresql"
                else {"ssl": ssl.create_default_context()}
            )
        }
        if remote_database
        else {}
    ),
    SEND_FILE_MAX_AGE_DEFAULT=0,
    SECRET_KEY=os.getenv("SECRET_KEY") or os.urandom(32),
    JWT_SECRET_KEY=os.getenv("JWT_SECRET_KEY") or os.urandom(32),
    JWT_ACCESS_TOKEN_EXPIRES=timedelta(hours=6),
    MAX_CONTENT_LENGTH=3 * MAX_DOCUMENT_SIZE + 1024 * 1024,
)

db = SQLAlchemy(app)
JWTManager(app)
CORS(app, resources={r"/api/*": {"origins": "*"}})


@app.after_request
def disable_frontend_asset_caching(response):
    response.headers["Cache-Control"] = (
        "private, no-store" if request.path.startswith("/api/") else "no-store"
    )
    return response


class User(db.Model):
    __tablename__ = "users"

    user_id = db.Column(BigInteger, primary_key=True, autoincrement=True)
    full_name = db.Column(db.String(150), nullable=False)
    email = db.Column(db.String(150), nullable=False, unique=True)
    phone_number = db.Column(db.String(20), nullable=False, unique=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(32), nullable=False)
    gender = db.Column(db.String(32))
    address = db.Column(db.String(255))
    city = db.Column(db.String(100))
    pincode = db.Column(db.String(20))
    account_status = db.Column(db.String(32), nullable=False, default="active")
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    donor = db.relationship(
        "DonorDetails", back_populates="user", uselist=False, cascade="all, delete-orphan"
    )
    requester = db.relationship(
        "RequesterDetails",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
    )


class DonorDetails(db.Model):
    __tablename__ = "donor_details"

    donor_id = db.Column(BigInteger, primary_key=True, autoincrement=True)
    user_id = db.Column(
        BigInteger, db.ForeignKey("users.user_id"), nullable=False, unique=True
    )
    age = db.Column(db.Integer, nullable=False)
    date_of_birth = db.Column(db.Date)
    blood_group = db.Column(db.String(10), nullable=False)
    last_donation_date = db.Column(db.Date)
    verification_status = db.Column(db.String(20), nullable=False, default="pending")
    verification_remarks = db.Column(db.Text)
    health_questionnaire = db.Column(db.JSON)
    identity_document_type = db.Column(db.String(32))
    identity_document_path = db.Column(db.String(255))
    medical_certificate_path = db.Column(db.String(255))
    donation_certificate_path = db.Column(db.String(255))
    donor_consent_version = db.Column(db.String(32))
    donor_consent_at = db.Column(db.DateTime)
    availability_status = db.Column(
        db.String(32), nullable=False, default="available"
    )
    eligible_status = db.Column(db.String(32), nullable=False, default="eligible")
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow
    )
    application_submitted_at = db.Column(
        db.DateTime, nullable=False, default=datetime.utcnow
    )

    user = db.relationship("User", back_populates="donor")
    request_matches = db.relationship(
        "BloodRequestDonor", back_populates="donor"
    )


class RequesterDetails(db.Model):
    __tablename__ = "requester_details"

    requester_id = db.Column(BigInteger, primary_key=True, autoincrement=True)
    user_id = db.Column(
        BigInteger, db.ForeignKey("users.user_id"), nullable=False, unique=True
    )
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    user = db.relationship("User", back_populates="requester")


class Hospital(db.Model):
    __tablename__ = "hospitals"

    hospital_id = db.Column(BigInteger, primary_key=True, autoincrement=True)
    hospital_name = db.Column(db.String(255), nullable=False)
    district = db.Column(db.String(100), nullable=False)
    state = db.Column(db.String(100))
    city = db.Column(db.String(100))
    locality = db.Column(db.String(150))
    street = db.Column(db.String(255))
    address = db.Column(db.Text)
    phone = db.Column(db.String(30))
    pincode = db.Column(db.String(10))
    website = db.Column(db.String(255))
    latitude = db.Column(db.Numeric(10, 7))
    longitude = db.Column(db.Numeric(10, 7))
    osm_id = db.Column(BigInteger)
    osm_type = db.Column(db.String(20))
    source = db.Column(db.String(50), nullable=False, default="manual")
    verified = db.Column(db.Boolean, nullable=False, default=False)
    is_active = db.Column(db.Boolean, nullable=False, default=False)
    review_status = db.Column(db.String(20), nullable=False, default="pending")
    last_synced_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)
    updated_at = db.Column(
        db.DateTime, nullable=False, default=utc_now_naive, onupdate=utc_now_naive
    )

    __table_args__ = (
        db.UniqueConstraint("osm_type", "osm_id", name="uq_hospitals_osm_element"),
        db.Index("idx_hospitals_district", "district"),
        db.Index("idx_hospitals_city_name", "city", "hospital_name"),
        db.Index("idx_hospitals_name", "hospital_name"),
        db.Index("idx_hospitals_locality", "locality"),
        db.Index("idx_hospitals_osm_id", "osm_id"),
    )


class HospitalSyncState(db.Model):
    __tablename__ = "hospital_sync_state"

    city = db.Column(db.String(100), primary_key=True)
    status = db.Column(
        db.String(20), nullable=False, default="never", server_default=text("'never'")
    )
    last_attempt_at = db.Column(db.DateTime)
    last_synced_at = db.Column(db.DateTime)
    last_error = db.Column(db.Text)
    total_discovered = db.Column(
        db.Integer, nullable=False, default=0, server_default=text("0")
    )
    new_hospitals = db.Column(
        db.Integer, nullable=False, default=0, server_default=text("0")
    )
    updated_records = db.Column(
        db.Integer, nullable=False, default=0, server_default=text("0")
    )
    duplicates_skipped = db.Column(
        db.Integer, nullable=False, default=0, server_default=text("0")
    )


class BloodRequest(db.Model):
    __tablename__ = "blood_requests"

    request_id = db.Column(BigInteger, primary_key=True, autoincrement=True)
    requester_id = db.Column(
        BigInteger,
        db.ForeignKey("requester_details.requester_id"),
        nullable=True,
    )
    public_id = db.Column(db.String(43))
    patient_name = db.Column(db.String(150), nullable=False)
    patient_age = db.Column(db.Integer, nullable=False)
    patient_gender = db.Column(db.String(32))
    blood_group = db.Column(db.String(10), nullable=False)
    required_units = db.Column(db.Integer, nullable=False)
    required_by = db.Column(db.Date)
    hospital_id = db.Column(BigInteger, index=True)
    hospital_name = db.Column(db.String(200), nullable=False)
    hospital_address = db.Column(db.String(255))
    city = db.Column(db.String(100), nullable=False)
    pincode = db.Column(db.String(20))
    attender_name = db.Column(db.String(150))
    attender_phone = db.Column(db.String(20))
    attender_email = db.Column(db.String(254))
    purpose = db.Column(db.String(64))
    notes = db.Column(db.Text)
    urgency = db.Column(db.String(32), nullable=False, default="medium")
    request_status = db.Column(db.String(32), nullable=False, default="pending")
    # 'blood_bank' when a blood bank had sufficient stock at request time;
    # 'donors' when no stock was found and donors were notified instead.
    fulfillment_path = db.Column(db.String(20), nullable=True)
    accepted_donor_id = db.Column(
        BigInteger, db.ForeignKey("donor_details.donor_id")
    )
    accepted_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    requester = db.relationship("RequesterDetails", backref="blood_requests")
    accepted_donor = db.relationship("DonorDetails", backref="accepted_requests")
    donor_matches = db.relationship(
        "BloodRequestDonor",
        back_populates="request",
        cascade="all, delete-orphan",
        order_by="BloodRequestDonor.accepted_at",
    )

    __table_args__ = (
        db.UniqueConstraint("public_id", name="uq_blood_requests_public_id"),
    )


class BloodRequestDonor(db.Model):
    __tablename__ = "blood_request_donors"

    request_id = db.Column(
        BigInteger,
        db.ForeignKey("blood_requests.request_id", ondelete="CASCADE"),
        primary_key=True,
    )
    donor_id = db.Column(
        BigInteger,
        db.ForeignKey("donor_details.donor_id", ondelete="CASCADE"),
        primary_key=True,
    )
    accepted_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    completed_at = db.Column(db.DateTime)
    response_status = db.Column(db.String(24), nullable=False, default="accepted")
    notified_at = db.Column(db.DateTime)
    acceptance_email_sent_at = db.Column(db.DateTime)

    request = db.relationship("BloodRequest", back_populates="donor_matches")
    donor = db.relationship("DonorDetails", back_populates="request_matches")

    __table_args__ = (db.Index("idx_blood_request_donors_donor", "donor_id"),)


class BloodRequestReraise(db.Model):
    __tablename__ = "blood_request_reraises"

    reraise_id = db.Column(BigInteger, primary_key=True, autoincrement=True)
    request_id = db.Column(
        BigInteger, db.ForeignKey("blood_requests.request_id"), nullable=False
    )
    requester_user_id = db.Column(
        BigInteger, db.ForeignKey("users.user_id"), nullable=True
    )
    idempotency_key = db.Column(db.String(128), nullable=False, unique=True)
    notification_count = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class BloodRequestTrackingOtp(db.Model):
    __tablename__ = "blood_request_tracking_otps"

    tracking_otp_id = db.Column(BigInteger, primary_key=True, autoincrement=True)
    phone = db.Column(db.String(20), nullable=False)
    email = db.Column(db.String(254))
    challenge_id = db.Column(db.String(43), nullable=False, unique=True)
    code_hash = db.Column(db.String(64), nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    attempt_count = db.Column(db.Integer, nullable=False, default=0)
    last_sent_at = db.Column(db.DateTime, nullable=False)
    verified_at = db.Column(db.DateTime)
    consumed_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        db.Index("idx_blood_request_tracking_otps_phone", "phone"),
        db.Index("idx_blood_request_tracking_otps_expiry", "expires_at"),
    )


class PublicRequestRateLimit(db.Model):
    __tablename__ = "public_request_rate_limits"

    client_key = db.Column(db.String(64), primary_key=True)
    window_start = db.Column(db.DateTime, primary_key=True)
    request_count = db.Column(db.Integer, nullable=False, default=0)

    __table_args__ = (
        db.Index("idx_public_request_rate_limits_window", "window_start"),
    )


class BloodRequestEmailOtp(db.Model):
    __tablename__ = "blood_request_email_otps"

    email = db.Column(db.String(254), primary_key=True)
    challenge_id = db.Column(db.String(43), nullable=False, unique=True)
    code_hash = db.Column(db.String(64), nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    attempt_count = db.Column(db.Integer, nullable=False, default=0)
    last_sent_at = db.Column(db.DateTime, nullable=False)
    verified_at = db.Column(db.DateTime)
    consumed_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        db.Index("idx_blood_request_email_otps_expiry", "expires_at"),
    )


class BloodBank(db.Model):
    __tablename__ = "blood_banks"

    blood_bank_id = db.Column(BigInteger, primary_key=True, autoincrement=True)
    blood_bank_name = db.Column(db.String(150), nullable=False)
    address = db.Column(db.String(255), nullable=False)
    city = db.Column(db.String(100), nullable=False)
    pincode = db.Column(db.String(20))
    contact_number = db.Column(db.String(20), nullable=False)
    email = db.Column(db.String(150), nullable=False, unique=True)
    latitude = db.Column(db.Numeric(10, 7))
    longitude = db.Column(db.Numeric(10, 7))
    associated_hospital_id = db.Column(BigInteger)
    inside_hospital_premises = db.Column(
        db.Boolean, nullable=False, default=False, server_default=text("false")
    )
    status = db.Column(db.String(32), nullable=False, default="active")
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    stocks = db.relationship("BloodBankStock", back_populates="blood_bank")


class BloodBankStock(db.Model):
    __tablename__ = "blood_bank_stock"

    stock_id = db.Column(BigInteger, primary_key=True, autoincrement=True)
    blood_bank_id = db.Column(
        BigInteger, db.ForeignKey("blood_banks.blood_bank_id"), nullable=False
    )
    blood_group = db.Column(db.String(10), nullable=False)
    available_units = db.Column(db.Integer, nullable=False, default=0)
    last_updated = db.Column(
        db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    blood_bank = db.relationship("BloodBank", back_populates="stocks")
    __table_args__ = (
        db.UniqueConstraint(
            "blood_bank_id", "blood_group", name="uq_bank_group_stock"
        ),
    )


class RoadDistanceCache(db.Model):
    __tablename__ = "road_distance_cache"

    cache_id = db.Column(BigInteger, primary_key=True, autoincrement=True)
    hospital_id = db.Column(BigInteger, nullable=False)
    bank_key = db.Column(db.String(255), nullable=False)
    origin_latitude = db.Column(db.Numeric(10, 7), nullable=False)
    origin_longitude = db.Column(db.Numeric(10, 7), nullable=False)
    destination_latitude = db.Column(db.Numeric(10, 7), nullable=False)
    destination_longitude = db.Column(db.Numeric(10, 7), nullable=False)
    distance_meters = db.Column(db.Integer, nullable=False)
    cached_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)
    expires_at = db.Column(db.DateTime, nullable=False)

    __table_args__ = (
        db.UniqueConstraint(
            "hospital_id", "bank_key", name="uq_road_distance_hospital_bank"
        ),
    )


class OSMGeocodeCache(db.Model):
    __tablename__ = "osm_geocode_cache"

    query_hash = db.Column(db.String(64), primary_key=True)
    latitude = db.Column(db.Numeric(10, 7))
    longitude = db.Column(db.Numeric(10, 7))
    checked_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)
    expires_at = db.Column(db.DateTime, nullable=False)


class DonationHistory(db.Model):
    __tablename__ = "donation_history"

    donation_id = db.Column(BigInteger, primary_key=True, autoincrement=True)
    donor_id = db.Column(
        BigInteger, db.ForeignKey("donor_details.donor_id"), nullable=False
    )
    blood_group = db.Column(db.String(10), nullable=False)
    donation_date = db.Column(db.Date, nullable=False)
    hospital_name = db.Column(db.String(200), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class Notification(db.Model):
    __tablename__ = "notifications"

    notification_id = db.Column(BigInteger, primary_key=True, autoincrement=True)
    user_id = db.Column(BigInteger, db.ForeignKey("users.user_id"), nullable=False)
    request_id = db.Column(BigInteger, db.ForeignKey("blood_requests.request_id"))
    message = db.Column(db.Text, nullable=False)
    notification_type = db.Column(db.String(50), nullable=False)
    is_read = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class DeviceToken(db.Model):
    __tablename__ = "device_tokens"

    token_id = db.Column(BigInteger, primary_key=True, autoincrement=True)
    user_id = db.Column(BigInteger, db.ForeignKey("users.user_id"), nullable=False)
    fcm_token = db.Column(db.String(255), nullable=False)
    device_type = db.Column(db.String(50), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


def ensure_missing_columns(table_name, column_definitions):
    existing_columns = {
        column["name"] for column in inspect(db.engine).get_columns(table_name)
    }
    for column_name, definition in column_definitions.items():
        if column_name in existing_columns:
            continue
        app.logger.info("Adding missing database column %s.%s", table_name, column_name)
        with db.engine.begin() as connection:
            connection.execute(
                text(
                    f"ALTER TABLE {table_name} ADD COLUMN "
                    f"{column_name} {definition}"
                )
            )
        existing_columns.add(column_name)


def ensure_database_index(table_name, index_name, column_names, unique=False):
    indexes = inspect(db.engine).get_indexes(table_name)
    if any(
        index.get("column_names") == column_names
        and (not unique or index.get("unique"))
        for index in indexes
    ):
        return
    unique_sql = "UNIQUE " if unique else ""
    columns_sql = ", ".join(column_names)
    with db.engine.begin() as connection:
        connection.execute(
            text(
                f"CREATE {unique_sql}INDEX {index_name} "
                f"ON {table_name} ({columns_sql})"
            )
        )


def database_startup_check():
    """Fail startup unless the configured database and project tables are usable."""
    datetime_type = "TIMESTAMP" if database_backend == "postgresql" else "DATETIME"
    try:
        with db.engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        existing_tables = set(inspect(db.engine).get_table_names())
    except SQLAlchemyError as error:
        raise RuntimeError(
            f"Could not connect to {database_backend}. Check the database service, "
            "credentials, and that the matching schema script was executed."
        ) from error

    required_tables = {
        "users",
        "donor_details",
        "requester_details",
        "blood_requests",
        "blood_banks",
        "blood_bank_stock",
        "donation_history",
        "notifications",
        "device_tokens",
    }
    missing_tables = required_tables - existing_tables
    if missing_tables:
        raise RuntimeError(
            "The database is connected, but the schema is incomplete. Run the "
            "matching MySQL or Supabase PostgreSQL schema script. Missing: "
            + ", ".join(sorted(missing_tables))
        )
    if "hospitals" in existing_tables:
        hospital_columns = {
            column["name"] for column in inspect(db.engine).get_columns("hospitals")
        }
        primary_key = inspect(db.engine).get_pk_constraint("hospitals").get(
            "constrained_columns"
        ) or []
        if "hospital_id" not in hospital_columns or primary_key != ["hospital_id"]:
            raise RuntimeError(
                "The existing hospitals table does not use hospital_id as its "
                "primary key. Review its schema and migrate it manually before "
                "starting Blood Bridge."
            )
    Hospital.__table__.create(db.engine, checkfirst=True)
    ensure_missing_columns(
        "hospitals",
        {
            "hospital_name": "VARCHAR(255) NULL",
            "district": "VARCHAR(100) NULL",
            "state": "VARCHAR(100) NULL",
            "city": "VARCHAR(100) NULL",
            "locality": "VARCHAR(150) NULL",
            "street": "VARCHAR(255) NULL",
            "address": "TEXT NULL",
            "phone": "VARCHAR(30) NULL",
            "pincode": "VARCHAR(10) NULL",
            "website": "VARCHAR(255) NULL",
            "latitude": "DECIMAL(10,7) NULL",
            "longitude": "DECIMAL(10,7) NULL",
            "osm_id": "BIGINT NULL",
            "osm_type": "VARCHAR(20) NULL",
            "source": "VARCHAR(50) NULL",
            "verified": "BOOLEAN NOT NULL DEFAULT FALSE",
            "is_active": "BOOLEAN NOT NULL DEFAULT FALSE",
            "review_status": "VARCHAR(20) NOT NULL DEFAULT 'pending'",
            "last_synced_at": f"{datetime_type} NULL",
            "created_at": f"{datetime_type} NULL",
            "updated_at": f"{datetime_type} NULL",
        },
    )
    ensure_missing_columns(
        "blood_requests",
        {"hospital_id": "BIGINT NULL"},
    )
    ensure_missing_columns(
        "blood_banks",
        {
            "latitude": "DECIMAL(10,7) NULL",
            "longitude": "DECIMAL(10,7) NULL",
            "associated_hospital_id": "BIGINT NULL",
            "inside_hospital_premises": "BOOLEAN NOT NULL DEFAULT FALSE",
        },
    )
    RoadDistanceCache.__table__.create(db.engine, checkfirst=True)
    OSMGeocodeCache.__table__.create(db.engine, checkfirst=True)
    # Seed only the explicitly curated KMC physical-location relationship.
    with db.engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE blood_banks SET associated_hospital_id = "
                "(SELECT hospital_id FROM hospitals "
                "WHERE LOWER(TRIM(hospital_name)) = :hospital_name "
                "AND LOWER(TRIM(city)) IN ('mangaluru', 'mangalore') "
                "ORDER BY hospital_id LIMIT 1), "
                "inside_hospital_premises = TRUE "
                "WHERE LOWER(TRIM(email)) = :bank_email "
                "AND associated_hospital_id IS NULL "
                "AND EXISTS (SELECT 1 FROM hospitals "
                "WHERE LOWER(TRIM(hospital_name)) = :hospital_name "
                "AND LOWER(TRIM(city)) IN ('mangaluru', 'mangalore'))"
            ),
            {
                "hospital_name": KMC_HOSPITAL_NAME.casefold(),
                "bank_email": KMC_BLOOD_BANK_EMAIL.casefold(),
            },
        )
    ensure_database_index(
        "hospitals", "uq_hospitals_osm_element", ["osm_type", "osm_id"], unique=True
    )
    ensure_database_index("hospitals", "idx_hospitals_district", ["district"])
    ensure_database_index(
        "hospitals", "idx_hospitals_city_name", ["city", "hospital_name"]
    )
    ensure_database_index("hospitals", "idx_hospitals_name", ["hospital_name"])
    ensure_database_index("hospitals", "idx_hospitals_locality", ["locality"])
    ensure_database_index("hospitals", "idx_hospitals_osm_id", ["osm_id"])
    ensure_database_index(
        "blood_requests",
        "ix_blood_requests_hospital_id",
        ["hospital_id"],
    )
    HospitalSyncState.__table__.create(db.engine, checkfirst=True)
    ensure_missing_columns(
        "hospital_sync_state",
        {
            "status": "VARCHAR(20) NOT NULL DEFAULT 'never'",
            "last_attempt_at": f"{datetime_type} NULL",
            "last_synced_at": f"{datetime_type} NULL",
            "last_error": "TEXT NULL",
            "total_discovered": "INTEGER NOT NULL DEFAULT 0",
            "new_hospitals": "INTEGER NOT NULL DEFAULT 0",
            "updated_records": "INTEGER NOT NULL DEFAULT 0",
            "duplicates_skipped": "INTEGER NOT NULL DEFAULT 0",
        },
    )
    with db.engine.begin() as connection:
        connection.execute(
            text(
                (
                    "INSERT INTO hospital_sync_state "
                    "(city, status, total_discovered, new_hospitals, updated_records, "
                    "duplicates_skipped) VALUES (:city, 'never', 0, 0, 0, 0) "
                    "ON CONFLICT (city) DO NOTHING"
                    if database_backend == "postgresql"
                    else "INSERT IGNORE INTO hospital_sync_state "
                    "(city, status, total_discovered, new_hospitals, updated_records, "
                    "duplicates_skipped) VALUES (:city, 'never', 0, 0, 0, 0)"
                )
            ),
            {"city": MANGALURU_DIRECTORY_CITY},
        )
    BloodRequestDonor.__table__.create(db.engine, checkfirst=True)
    BloodRequestReraise.__table__.create(db.engine, checkfirst=True)
    BloodRequestTrackingOtp.__table__.create(db.engine, checkfirst=True)
    PublicRequestRateLimit.__table__.create(db.engine, checkfirst=True)
    BloodRequestEmailOtp.__table__.create(db.engine, checkfirst=True)
    reraise_columns = {
        column["name"]: column
        for column in inspect(db.engine).get_columns("blood_request_reraises")
    }
    if not reraise_columns["requester_user_id"]["nullable"]:
        with db.engine.begin() as connection:
            if database_backend == "postgresql":
                connection.execute(
                    text(
                        "ALTER TABLE blood_request_reraises "
                        "ALTER COLUMN requester_user_id DROP NOT NULL"
                    )
                )
            else:
                connection.execute(
                    text(
                        "ALTER TABLE blood_request_reraises "
                        "MODIFY COLUMN requester_user_id BIGINT NULL"
                    )
                )
    with db.engine.begin() as connection:
        insert_accepted_donors_sql = (
            "INSERT INTO blood_request_donors "
            "(request_id, donor_id, accepted_at) "
            "SELECT request_id, accepted_donor_id, COALESCE(accepted_at, created_at) "
            "FROM blood_requests WHERE accepted_donor_id IS NOT NULL "
            "ON CONFLICT (request_id, donor_id) DO NOTHING"
            if database_backend == "postgresql"
            else "INSERT IGNORE INTO blood_request_donors "
            "(request_id, donor_id, accepted_at) "
            "SELECT request_id, accepted_donor_id, COALESCE(accepted_at, created_at) "
            "FROM blood_requests WHERE accepted_donor_id IS NOT NULL"
        )
        connection.execute(
            text(insert_accepted_donors_sql)
        )
    ensure_missing_columns(
        "blood_request_donors",
        {
            "response_status": "VARCHAR(24) NOT NULL DEFAULT 'accepted'",
            "notified_at": f"{datetime_type} NULL",
            "acceptance_email_sent_at": f"{datetime_type} NULL",
        },
    )
    ensure_missing_columns(
        "blood_requests",
        {
            "public_id": "VARCHAR(43) NULL",
            "patient_gender": "VARCHAR(32) NULL",
            "required_by": "DATE NULL",
            "hospital_address": "VARCHAR(255) NULL",
            "attender_name": "VARCHAR(150) NULL",
            "attender_phone": "VARCHAR(20) NULL",
            "attender_email": "VARCHAR(254) NULL",
            "purpose": "VARCHAR(64) NULL",
            "notes": "TEXT NULL",
        },
    )
    request_columns = {
        column["name"]: column
        for column in inspect(db.engine).get_columns("blood_requests")
    }
    if not request_columns["requester_id"]["nullable"]:
        with db.engine.begin() as connection:
            if database_backend == "postgresql":
                connection.execute(
                    text(
                        "ALTER TABLE blood_requests "
                        "ALTER COLUMN requester_id DROP NOT NULL"
                    )
                )
            else:
                connection.execute(
                    text(
                        "ALTER TABLE blood_requests "
                        "MODIFY COLUMN requester_id BIGINT NULL"
                    )
                )
    public_id_index = any(
        index.get("unique")
        and index.get("column_names") == ["public_id"]
        for index in inspect(db.engine).get_indexes("blood_requests")
    )
    if not public_id_index:
        with db.engine.begin() as connection:
            connection.execute(
                text(
                    "CREATE UNIQUE INDEX uq_blood_requests_public_id "
                    "ON blood_requests (public_id)"
                )
            )
    ensure_missing_columns(
        "donor_details",
        {
            "date_of_birth": "DATE NULL",
            "verification_status": "VARCHAR(20) NOT NULL DEFAULT 'pending'",
            "verification_remarks": "TEXT NULL",
            "health_questionnaire": "JSONB NULL" if database_backend == "postgresql" else "JSON NULL",
            "identity_document_type": "VARCHAR(32) NULL",
            "identity_document_path": "VARCHAR(255) NULL",
            "medical_certificate_path": "VARCHAR(255) NULL",
            "donation_certificate_path": "VARCHAR(255) NULL",
            "donor_consent_version": "VARCHAR(32) NULL",
            "donor_consent_at": f"{datetime_type} NULL",
            "application_submitted_at": (
                f"{datetime_type} NOT NULL DEFAULT CURRENT_TIMESTAMP"
            ),
        },
    )
    ensure_missing_columns(
        "users",
        {
            "gender": "VARCHAR(32) NULL",
            "address": "VARCHAR(255) NULL",
        },
    )
    donor_columns = {
        column["name"] for column in inspect(db.engine).get_columns("donor_details")
    }
    verification_columns = {
        "date_of_birth",
        "verification_status",
        "verification_remarks",
        "health_questionnaire",
        "identity_document_type",
        "identity_document_path",
        "medical_certificate_path",
        "donation_certificate_path",
        "donor_consent_version",
        "donor_consent_at",
        "application_submitted_at",
    }
    missing_columns = verification_columns - donor_columns
    if missing_columns:
        raise RuntimeError(
            "The database is connected, but donor verification columns are missing. "
            "Run the matching schema script. Missing: "
            + ", ".join(sorted(missing_columns))
        )
    user_columns = {
        column["name"] for column in inspect(db.engine).get_columns("users")
    }
    missing_user_columns = {"gender", "address"} - user_columns
    if missing_user_columns:
        raise RuntimeError(
            "The database is connected, but donor/requester registration columns are "
            "missing. Run the matching schema script. Missing: "
            + ", ".join(sorted(missing_user_columns))
        )


@app.cli.command("create-admin")
def create_admin():
    """Create an admin account directly in the configured database."""
    with app.app_context():
        database_startup_check()
        name = click.prompt("Administrator name").strip()
        email = click.prompt("Administrator email").strip().lower()
        phone = click.prompt("Administrator phone").strip()
        password = click.prompt(
            "Administrator password", hide_input=True, confirmation_prompt=True
        )

        if not name or not email or not phone:
            raise click.ClickException("Name, email, and phone are required.")
        if len(password) < 8:
            raise click.ClickException("Admin password must be at least 8 characters.")
        if User.query.filter_by(email=email).first():
            raise click.ClickException(f"An account with {email!r} already exists.")

        admin_user = User(
            full_name=name,
            email=email,
            phone_number=phone,
            password_hash=generate_password_hash(password),
            role="admin",
            account_status="active",
        )
        try:
            db.session.add(admin_user)
            db.session.commit()
        except SQLAlchemyError as error:
            db.session.rollback()
            app.logger.exception("Failed to create admin account in the database")
            raise click.ClickException("Could not save admin account to the database.") from error

        click.echo(f"Admin account created for {email}.")


@app.cli.command("create-medical-officer")
def create_medical_officer():
    """Create a medical officer account without public registration."""
    with app.app_context():
        database_startup_check()
        name = click.prompt("Medical officer name").strip()
        email = click.prompt("Medical officer email").strip().lower()
        phone = click.prompt("Medical officer phone").strip()
        password = click.prompt(
            "Medical officer password", hide_input=True, confirmation_prompt=True
        )

        if not name or not email or not phone:
            raise click.ClickException("Name, email, and phone are required.")
        if len(password) < 8:
            raise click.ClickException(
                "Medical officer password must be at least 8 characters."
            )
        if User.query.filter_by(email=email).first():
            raise click.ClickException(f"An account with {email!r} already exists.")

        officer = User(
            full_name=name,
            email=email,
            phone_number=phone,
            password_hash=generate_password_hash(password),
            role="medical_officer",
            account_status="active",
        )
        try:
            db.session.add(officer)
            db.session.commit()
        except SQLAlchemyError as error:
            db.session.rollback()
            app.logger.exception("Failed to create medical officer account in the database")
            raise click.ClickException(
                "Could not save medical officer account to the database."
            ) from error

        click.echo(f"Medical officer account created for {email}.")


def current_user():
    identity = get_jwt_identity()
    return db.session.get(User, int(identity)) if identity is not None else None


def roles_required(*roles, allow_unverified_donor=False):
    def decorate(view):
        @wraps(view)
        @jwt_required()
        def wrapped(*args, **kwargs):
            user = current_user()
            if user is None:
                return jsonify(message="User not found."), 401
            if user.account_status != "active":
                return jsonify(message="Your account is inactive."), 403
            if not any(user_has_role(user, role) for role in roles):
                return jsonify(message="You are not authorized to access this resource."), 403
            if (
                "donor" in roles
                and not allow_unverified_donor
                and user.donor is not None
                and user.donor.verification_status != "accepted"
            ):
                return jsonify(message="Your donor application has not been accepted."), 403
            return view(*args, **kwargs)

        return wrapped

    return decorate


def user_has_role(user, role):
    if role == "donor":
        return user.role == role or user.donor is not None
    if role == "requester":
        return user.role == role or user.requester is not None
    return user.role == role


def json_body():
    return request.get_json(silent=True) or {}


def form_boolean(value):
    return value is True or str(value or "").strip().lower() in {"true", "1", "on"}


def form_body():
    return request.form.to_dict() if request.mimetype == "multipart/form-data" else json_body()


def consume_public_request_quota(client_address, now=None):
    now = now or datetime.utcnow()
    epoch_seconds = int((now - datetime(1970, 1, 1)).total_seconds())
    window_seconds = 15 * 60
    window_start = datetime(1970, 1, 1) + timedelta(
        seconds=epoch_seconds // window_seconds * window_seconds
    )
    secret = app.config["SECRET_KEY"]
    secret_bytes = secret if isinstance(secret, bytes) else str(secret).encode("utf-8")
    client_key = hmac.new(
        secret_bytes,
        str(client_address or "unknown").encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    with db.engine.begin() as connection:
        connection.execute(
            text(
                "DELETE FROM public_request_rate_limits "
                "WHERE window_start < :retention_cutoff"
            ),
            {"retention_cutoff": now - timedelta(days=1)},
        )
        connection.execute(
            text(
                (
                    "INSERT INTO public_request_rate_limits "
                    "(client_key, window_start, request_count) "
                    "VALUES (:client_key, :window_start, 1) "
                    "ON CONFLICT (client_key, window_start) DO UPDATE "
                    "SET request_count = "
                    "public_request_rate_limits.request_count + 1"
                    if database_backend == "postgresql"
                    else "INSERT INTO public_request_rate_limits "
                    "(client_key, window_start, request_count) "
                    "VALUES (:client_key, :window_start, 1) "
                    "ON DUPLICATE KEY UPDATE "
                    "request_count = request_count + 1"
                )
            ),
            {"client_key": client_key, "window_start": window_start},
        )
        count = connection.execute(
            text(
                "SELECT request_count FROM public_request_rate_limits "
                "WHERE client_key = :client_key AND window_start = :window_start"
            ),
            {"client_key": client_key, "window_start": window_start},
        ).scalar_one()

    return count <= 5, max(
        1, int((window_start + timedelta(seconds=window_seconds) - now).total_seconds())
    )


def parse_health_questionnaire(value):
    try:
        answers = json.loads(value) if isinstance(value, str) else value
    except (TypeError, ValueError):
        raise ValueError("Health questionnaire must be valid JSON.")
    if not isinstance(answers, dict):
        raise ValueError("Complete the health questionnaire.")
    if any(answers.get(field) not in {"yes", "no"} for field in QUESTIONNAIRE_FIELDS):
        raise ValueError("Answer every health questionnaire question.")
    details = str(answers.get("details") or "").strip()
    if len(details) > 1000:
        raise ValueError("Health questionnaire details must be 1000 characters or fewer.")
    return {**{field: answers[field] for field in QUESTIONNAIRE_FIELDS}, "details": details}


def valid_phone_number(value):
    return bool(re.fullmatch(r"\d{10}", str(value or "").strip()))


def phone_number_in_use(phone, exclude_user_id=None):
    query = User.query.filter(User.phone_number == phone)
    if exclude_user_id is not None:
        query = query.filter(User.user_id != exclude_user_id)
    return query.first() is not None


def valid_gender(value):
    return str(value or "").strip().lower() in VALID_GENDERS


def donor_consent_complete(data):
    return all(form_boolean(data.get(field)) for field in DONOR_CONSENT_FIELDS)


def supabase_storage_request(method, bucket, object_name, content=None, mimetype=None):
    if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
        raise OSError("Supabase Storage credentials are not configured.")
    if bucket not in SUPABASE_DOCUMENT_BUCKETS.values():
        raise ValueError("Unrecognized Supabase Storage bucket.")

    encoded_bucket = urllib.parse.quote(bucket, safe="")
    encoded_object = urllib.parse.quote(object_name, safe="")
    url = f"{SUPABASE_URL}/storage/v1/object/{encoded_bucket}"
    headers = {
        "apikey": SUPABASE_SERVICE_ROLE_KEY,
        "Authorization": f"Bearer {SUPABASE_SERVICE_ROLE_KEY}",
    }
    if method == "DELETE":
        data = json.dumps({"prefixes": [object_name]}).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif method == "GET":
        data = None
        url += f"/{encoded_object}"
    elif method == "POST":
        if content is None or not mimetype:
            raise ValueError("Upload content and MIME type are required.")
        data = content
        headers["Content-Type"] = mimetype
        url += f"/{encoded_object}"
    else:
        raise ValueError("Unsupported Supabase Storage operation.")

    storage_request = urllib.request.Request(
        url,
        data=data,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(storage_request, timeout=30) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise FileNotFoundError("Supabase Storage object was not found.") from error
        raise OSError(
            f"Supabase Storage request failed with HTTP {error.code}."
        ) from error
    except urllib.error.URLError as error:
        raise OSError("Could not reach Supabase Storage.") from error


def parse_supabase_storage_reference(reference):
    match = SUPABASE_STORAGE_REFERENCE.fullmatch(str(reference or ""))
    return (match.group(1), match.group(2)) if match else None


def store_application_documents(required, previous=None):
    previous = previous or {}
    stored = {}
    pending_files = []
    for field in (
        "identity_document",
        "medical_certificate",
        "donation_certificate",
    ):
        uploaded = request.files.get(field)
        if uploaded is None or not uploaded.filename:
            if required and field in {"identity_document", "medical_certificate"} and not previous.get(field):
                raise ValueError(
                    "Upload both an identity proof and a medical certificate."
                )
            stored[field] = previous.get(field)
            continue

        extension = os.path.splitext(uploaded.filename)[1].lower()
        signature, mimetype = ALLOWED_DOCUMENTS.get(extension, (None, None))
        if signature is None:
            raise ValueError("Documents must be PDF, JPG, JPEG, or PNG files.")
        content = uploaded.stream.read(MAX_DOCUMENT_SIZE + 1)
        uploaded.stream.seek(0)
        if len(content) > MAX_DOCUMENT_SIZE:
            raise ValueError("Each document must be 2 MB or smaller.")
        if not content.startswith(signature):
            raise ValueError("A document's file type does not match its contents.")

        filename = secrets.token_hex(24) + extension
        bucket = SUPABASE_DOCUMENT_BUCKETS[field]
        if SUPABASE_URL:
            reference = f"supabase://{bucket}/{filename}"
            pending_files.append((reference, bucket, filename, content, mimetype))
        else:
            reference = os.path.join(PRIVATE_UPLOAD_DIR, filename)
            pending_files.append((reference, None, filename, content, mimetype))
        stored[field] = f"supabase://{bucket}/{filename}" if SUPABASE_URL else filename

    if not SUPABASE_URL and pending_files:
        os.makedirs(PRIVATE_UPLOAD_DIR, exist_ok=True)
    created_paths = []
    try:
        for reference, bucket, filename, content, mimetype in pending_files:
            created_paths.append(reference)
            if bucket:
                supabase_storage_request(
                    "POST", bucket, filename, content=content, mimetype=mimetype
                )
            else:
                with open(reference, "xb") as document:
                    document.write(content)
    except OSError:
        discard_private_files(created_paths)
        raise
    return stored, created_paths


def discard_private_files(paths):
    for path in paths:
        storage_reference = parse_supabase_storage_reference(path)
        if storage_reference:
            bucket, object_name = storage_reference
            try:
                supabase_storage_request("DELETE", bucket, object_name)
            except FileNotFoundError:
                pass
            except OSError:
                app.logger.exception(
                    "Failed to clean up Supabase Storage object %s", object_name
                )
            continue
        if str(path).startswith("supabase://"):
            app.logger.error("Invalid Supabase Storage reference during cleanup.")
            continue

        local_path = (
            path if os.path.isabs(path) else os.path.join(PRIVATE_UPLOAD_DIR, path)
        )
        try:
            os.remove(local_path)
        except FileNotFoundError:
            pass


def donor_age(date_of_birth, today=None):
    today = today or date.today()
    return today.year - date_of_birth.year - (
        (today.month, today.day) < (date_of_birth.month, date_of_birth.day)
    )


def donor_age_is_valid(age):
    return 18 < age < 65


def normalized_email(value):
    return str(value or "").strip().lower()


def valid_email_address(value):
    email = normalized_email(value)
    return bool(
        email
        and len(email) <= 254
        and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)
    )


def request_email_otp_hash(email, challenge_id, code):
    secret = app.config["SECRET_KEY"]
    secret_bytes = secret if isinstance(secret, bytes) else str(secret).encode("utf-8")
    value = f"blood-request-email-otp:{email}:{challenge_id}:{code}".encode("utf-8")
    return hmac.new(secret_bytes, value, hashlib.sha256).hexdigest()


def request_tracking_otp_hash(phone, challenge_id, code):
    secret = app.config["SECRET_KEY"]
    secret_bytes = secret if isinstance(secret, bytes) else str(secret).encode("utf-8")
    value = f"blood-request-tracking-otp:{phone}:{challenge_id}:{code}".encode("utf-8")
    return hmac.new(secret_bytes, value, hashlib.sha256).hexdigest()


def request_tracking_identity():
    authorization = request.headers.get("Authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    try:
        identity = URLSafeTimedSerializer(
            app.config["SECRET_KEY"], salt="blood-request-tracking-session"
        ).loads(token, max_age=REQUEST_TRACKING_SESSION_TTL_SECONDS)
    except BadSignature:
        return None
    if (
        not isinstance(identity, dict)
        or not valid_phone_number(identity.get("phone"))
        or not valid_email_address(identity.get("email"))
    ):
        return None
    return identity


def parse_date(value, field_name):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise ValueError(f"{field_name} must be a date in YYYY-MM-DD format.")


def serialize_user(user):
    roles = ["donor"] if user_has_role(user, "donor") else []
    if user.role != "requester" and user.role not in roles:
        roles.append(user.role)
    if user.role == "requester" and "donor" in roles:
        active_role = "donor"
    else:
        active_role = user.role
    if not roles and user.role != "requester":
        roles = [user.role]
    return {
        "id": user.user_id,
        "name": user.full_name,
        "email": user.email,
        "phone": user.phone_number,
        "gender": user.gender,
        "address": user.address,
        "role": active_role,
        "roles": roles,
        "city": user.city,
        "pincode": user.pincode,
    }


def serialize_request(record, viewer_role=None, viewer_user_id=None):
    match_status_by_donor_id = {
        match.donor_id: getattr(match, "response_status", "accepted")
        for match in record.donor_matches
    }
    matches = [
        (match.donor, match.accepted_at, match.completed_at)
        for match in record.donor_matches
        if getattr(match, "response_status", "accepted")
        in {"accepted", "not_eligible", "not_donated"}
    ]
    matched_donor_ids = {donor.donor_id for donor, _, _ in matches}
    if (
        record.accepted_donor is not None
        and record.accepted_donor.donor_id not in matched_donor_ids
    ):
        matches.append((record.accepted_donor, record.accepted_at, None))

    payload = {
        "id": record.request_id,
        "hospital_id": getattr(record, "hospital_id", None),
        "blood_group": record.blood_group,
        "units": record.required_units,
        "matched_units": sum(
            match_status_by_donor_id.get(donor.donor_id, "accepted")
            in {"accepted", "not_eligible"}
            or completed_at is not None
            for donor, _, completed_at in matches
        ),
        "successful_units": sum(completed_at is not None for _, _, completed_at in matches),
        "remaining_units": max(
            record.required_units
            - sum(completed_at is not None for _, _, completed_at in matches),
            0,
        ),
        "hospital": record.hospital_name,
        "city": record.city,
        "urgency": record.urgency,
        "required_by": (
            record.required_by.isoformat()
            if getattr(record, "required_by", None)
            else None
        ),
        "purpose": getattr(record, "purpose", None),
        "fulfillment_path": getattr(record, "fulfillment_path", None),
        "status": record.request_status,
        "date": record.created_at.date().isoformat() if record.created_at else None,
        "accepted_at": record.accepted_at.isoformat(timespec="seconds") + "Z"
        if record.accepted_at
        else None,
    }
    assigned_match = next(
        (
            (donor, accepted_at, completed_at)
            for donor, accepted_at, completed_at in matches
            if viewer_user_id is not None and donor.user_id == viewer_user_id
        ),
        None,
    )
    assigned_donor_view = (
        viewer_role in {"donor", "both"}
        and assigned_match is not None
    )
    requester = getattr(record, "requester", None)
    requester_view = (
        viewer_role in {"requester", "both"}
        and viewer_user_id is not None
        and requester is not None
        and requester.user_id == viewer_user_id
    )
    guest_requester_view = viewer_role == "guest_requester"
    admin_view = viewer_role == "admin"

    if requester_view or guest_requester_view or admin_view:
        payload.update(patient=record.patient_name, age=record.patient_age)

    if requester_view or guest_requester_view or admin_view:
        payload["accepted_donors"] = [
            {
                "donor_id": donor.donor_id,
                "name": donor.user.full_name,
                "blood_group": donor.blood_group,
                "age": donor.age,
                "city": donor.user.city or "",
                "phone": donor.user.phone_number,
                "status": (
                    match_status_by_donor_id.get(donor.donor_id)
                    if match_status_by_donor_id.get(donor.donor_id)
                    in {"not_eligible", "not_donated"}
                    else "completed" if completed_at else "accepted"
                ),
                "accepted_at": accepted_at.isoformat(timespec="seconds") + "Z"
                if accepted_at
                else None,
            }
            for donor, accepted_at, completed_at in matches
        ]
        if payload["accepted_donors"]:
            payload["accepted_donor"] = payload["accepted_donors"][0]

    if guest_requester_view:
        payload.update(
            patient_gender=getattr(record, "patient_gender", None),
            required_units=record.required_units,
            hospital_address=getattr(record, "hospital_address", None),
            pincode=getattr(record, "pincode", None),
            notes=getattr(record, "notes", None),
        )

    if assigned_donor_view:
        donor, accepted_at, completed_at = assigned_match
        requester = getattr(record, "requester", None)
        requester_user = getattr(requester, "user", None) if requester else None
        if requester_user is not None:
            payload["attender"] = {
                "name": requester_user.full_name,
                "phone": requester_user.phone_number,
            }
        else:
            payload["attender"] = {
                "name": getattr(record, "attender_name", None),
                "phone": getattr(record, "attender_phone", None),
            }
        payload["donor_status"] = "completed" if completed_at else "accepted"
        donor_match_status = match_status_by_donor_id.get(donor.donor_id)
        if donor_match_status in {"not_eligible", "not_donated"}:
            payload["donor_status"] = donor_match_status
        payload["donor_accepted_at"] = (
            accepted_at.isoformat(timespec="seconds") + "Z" if accepted_at else None
        )

    if admin_view:
        requester = getattr(record, "requester", None)
        requester_user = getattr(requester, "user", None) if requester else None
        payload["attender"] = {
            "name": getattr(record, "attender_name", None)
            or getattr(requester_user, "full_name", None),
            "phone": getattr(record, "attender_phone", None)
            or getattr(requester_user, "phone_number", None),
            "email": getattr(record, "attender_email", None)
            or getattr(requester_user, "email", None),
        }
        if requester_user is not None:
            payload["requester"] = {
                "name": requester_user.full_name,
                "email": getattr(requester_user, "email", None),
                "phone": requester_user.phone_number,
            }
        elif getattr(record, "attender_email", None):
            payload["requester"] = {
                "name": getattr(record, "attender_name", None),
                "email": record.attender_email,
                "phone": getattr(record, "attender_phone", None),
            }

    return payload


def serialize_bank_stock(stock):
    bank = stock.blood_bank
    return {
        "id": stock.stock_id,
        "bank_id": bank.blood_bank_id,
        "name": bank.blood_bank_name,
        "address": bank.address,
        "city": bank.city,
        "pincode": bank.pincode,
        "contact": bank.contact_number,
        "email": bank.email,
        "status": bank.status,
        "latitude": float(bank.latitude) if getattr(bank, "latitude", None) is not None else None,
        "longitude": float(bank.longitude) if getattr(bank, "longitude", None) is not None else None,
        "associated_hospital_id": getattr(bank, "associated_hospital_id", None),
        "inside_hospital_premises": bool(
            getattr(bank, "inside_hospital_premises", False)
        ),
        "blood_group": stock.blood_group,
        "units": stock.available_units,
        "updated": stock.last_updated.date().isoformat() if stock.last_updated else None,
        "updated_at": (
            stock.last_updated.isoformat(timespec="seconds") + "Z"
            if stock.last_updated
            else None
        ),
    }


def donor_is_eligible(donor, today=None):
    today = today or date.today()
    if not donor_age_is_valid(donor.age):
        return False
    if donor.last_donation_date is None:
        return True
    return (today - donor.last_donation_date).days >= DONATION_INTERVAL_DAYS


def donor_has_active_accepted_request_filter():
    return DonorDetails.request_matches.any(
        db.and_(
            BloodRequestDonor.response_status == "accepted",
            BloodRequestDonor.completed_at.is_(None),
        )
    )


def city_name_variants(city):
    """Return all known spellings for a city (lowercase) for city-matching queries.

    Blood Bridge uses a canonical internal spelling (e.g. "Mangaluru") while donors
    may have registered using a different common spelling (e.g. "Mangalore").  Using
    this helper everywhere city names are compared prevents missed matches.
    """
    canonical = HOSPITAL_CITY_ALIASES.get(str(city or "").strip().casefold(), "")
    all_variants = HOSPITAL_CITY_VARIANTS.get(canonical, [canonical] if canonical else [])
    # Always include the raw value itself so an unrecognised city still works.
    raw = str(city or "").strip()
    return list({v.casefold() for v in all_variants} | ({raw.casefold()} if raw else set()))


def same_city(city_a, city_b):
    """Return True when two city strings refer to the same city (alias-aware)."""
    a = str(city_a or "").strip().casefold()
    b = str(city_b or "").strip().casefold()
    if a == b:
        return True
    canon_a = HOSPITAL_CITY_ALIASES.get(a)
    canon_b = HOSPITAL_CITY_ALIASES.get(b)
    if canon_a and canon_b:
        return canon_a == canon_b
    return False


def eligible_donors_for_request(
    record,
    requester_user_id=None,
    requester_email=None,
):
    variants = city_name_variants(record.city)
    requester_email = normalized_email(requester_email)
    donors = (
        db.session.query(DonorDetails, User)
        .join(User, User.user_id == DonorDetails.user_id)
        .filter(
            DonorDetails.blood_group == record.blood_group,
            DonorDetails.availability_status == "available",
            DonorDetails.verification_status == "accepted",
            User.account_status == "active",
            db.func.lower(db.func.trim(User.city)).in_(variants),
            ~donor_has_active_accepted_request_filter(),
        )
        .all()
    )
    if requester_user_id is not None:
        donors = [
            (donor, user)
            for donor, user in donors
            if user.user_id != requester_user_id
        ]
    if requester_email:
        donors = [
            (donor, user)
            for donor, user in donors
            if normalized_email(user.email) != requester_email
        ]
    return [
        (donor, user)
        for donor, user in donors
        if donor_is_eligible(donor)
    ]


def notify_eligible_donors(
    record,
    requester_user_id=None,
    requester_email=None,
):
    eligible_donors = eligible_donors_for_request(
        record,
        requester_user_id=requester_user_id,
        requester_email=requester_email,
    )
    existing_matches = (
        BloodRequestDonor.query.filter_by(request_id=record.request_id)
        .with_for_update()
        .all()
    )
    matches_by_donor_id = {match.donor_id: match for match in existing_matches}
    notified_donors = []
    now = datetime.utcnow()
    required_by = (
        record.required_by.isoformat()
        if getattr(record, "required_by", None)
        else "not specified"
    )
    message = (
        f"A {record.blood_group} blood request at {record.hospital_name} in "
        f"{record.city} is required by {required_by}."
    )

    for donor, user in eligible_donors:
        match = matches_by_donor_id.get(donor.donor_id)
        if match is not None and (
            match.response_status != "pending" or match.completed_at is not None
        ):
            continue
        if match is None:
            match = BloodRequestDonor(
                request_id=record.request_id,
                donor_id=donor.donor_id,
                accepted_at=now,
                response_status="pending",
                notified_at=now,
            )
            db.session.add(match)
            matches_by_donor_id[donor.donor_id] = match
        else:
            match.notified_at = now

        notification = (
            Notification.query.filter_by(
                user_id=user.user_id,
                request_id=record.request_id,
                notification_type="blood_request",
            )
            .order_by(Notification.created_at.desc())
            .first()
        )
        if notification is None:
            notification = Notification(
                user_id=user.user_id,
                request_id=record.request_id,
                message=message,
                notification_type="blood_request",
            )
            db.session.add(notification)
        else:
            notification.message = message
            notification.is_read = False
            notification.created_at = now
        notified_donors.append((donor, user))

    return notified_donors


def _send_brevo_email(api_key, sender, recipient, message, timeout):
    sender_name, sender_email = parseaddr(sender)
    recipient_name, recipient_email = parseaddr(recipient)
    if not sender_email or not recipient_email:
        raise ValueError("Email sender or recipient address is invalid.")

    plain_body = message.get_body(preferencelist=("plain",))
    payload = {
        "sender": {"email": sender_email},
        "to": [{"email": recipient_email}],
        "subject": message["Subject"],
        "textContent": (
            plain_body.get_content() if plain_body else message.get_content()
        ),
    }
    html_body = message.get_body(preferencelist=("html",))
    if html_body:
        payload["htmlContent"] = html_body.get_content()
    if sender_name:
        payload["sender"]["name"] = sender_name
    if recipient_name:
        payload["to"][0]["name"] = recipient_name

    request = urllib.request.Request(
        "https://api.brevo.com/v3/smtp/email",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "accept": "application/json",
            "api-key": api_key,
            "content-type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.status


def send_email_messages(messages, request_id):
    if not messages:
        return {"status": "sent", "sent": 0, "failed": 0}

    brevo_api_key = os.getenv("BREVO_API_KEY", "").strip()
    if brevo_api_key:
        sender_email = os.getenv("BREVO_SENDER_EMAIL", "").strip()
        sender_name = os.getenv("BREVO_SENDER_NAME", "Blood Bridge").strip()
        if not sender_email:
            app.logger.error("BREVO_SENDER_EMAIL is not configured.")
            return {
                "status": "configuration_error",
                "sent": 0,
                "failed": len(messages),
            }
        sender = formataddr((sender_name, sender_email)) if sender_name else sender_email
    else:
        smtp_username = os.getenv("SMTP_USERNAME", "").strip()
        smtp_password = os.getenv("SMTP_PASSWORD", "")
        if not smtp_username or not smtp_password:
            app.logger.warning(
                "Email provider credentials are not configured for blood request %s",
                request_id,
            )
            return {"status": "not_configured", "sent": 0, "failed": len(messages)}
        sender = os.getenv("SMTP_FROM", smtp_username).strip()

    try:
        timeout = float(os.getenv("SMTP_TIMEOUT_SECONDS", "10"))
        smtp_port = int(os.getenv("SMTP_PORT", "587"))
    except ValueError:
        app.logger.error("Email timeout and SMTP port settings must be numeric.")
        return {
            "status": "configuration_error",
            "sent": 0,
            "failed": len(messages),
        }
    if (
        not sender
        or timeout <= 0
        or (not brevo_api_key and not 1 <= smtp_port <= 65535)
    ):
        app.logger.error("Email sender or SMTP configuration is invalid.")
        return {
            "status": "configuration_error",
            "sent": 0,
            "failed": len(messages),
        }

    for _, message in messages:
        if "From" not in message:
            message["From"] = sender

    sent = 0
    failed = 0
    if brevo_api_key:
        for recipient_label, message in messages:
            try:
                status_code = _send_brevo_email(
                    brevo_api_key,
                    message["From"],
                    message["To"],
                    message,
                    timeout,
                )
                if 200 <= status_code < 300:
                    sent += 1
                else:
                    app.logger.warning(
                        "Brevo API returned HTTP %s for %s (request %s)",
                        status_code,
                        recipient_label,
                        request_id,
                    )
                    failed += 1
            except urllib.error.HTTPError as error:
                app.logger.error(
                    "Brevo API returned HTTP %s for %s (request %s)",
                    error.code,
                    recipient_label,
                    request_id,
                )
                failed += 1
            except (urllib.error.URLError, OSError):
                app.logger.exception(
                    "Brevo email delivery failed for %s (request %s)",
                    recipient_label,
                    request_id,
                )
                failed += 1
            except ValueError:
                app.logger.warning(
                    "Skipping invalid email address for %s (request %s)",
                    recipient_label,
                    request_id,
                )
                failed += 1
    else:
        smtp_host = os.getenv("SMTP_HOST", "smtp.gmail.com").strip()
        if not smtp_host:
            app.logger.error("SMTP_HOST is not configured.")
            return {
                "status": "configuration_error",
                "sent": 0,
                "failed": len(messages),
            }
        try:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=timeout) as smtp:
                smtp.ehlo()
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo()
                smtp.login(smtp_username, smtp_password)
                for recipient_label, message in messages:
                    refused = smtp.send_message(message)
                    if refused:
                        app.logger.warning(
                            "SMTP refused email for %s (request %s)",
                            recipient_label,
                            request_id,
                        )
                        failed += 1
                    else:
                        sent += 1
        except (OSError, smtplib.SMTPException):
            app.logger.exception(
                "Email delivery failed for blood request %s", request_id
            )
            failed += len(messages) - sent

    status = "sent" if failed == 0 else "partial_failure" if sent else "failed"
    if sent:
        app.logger.info(
            "Email provider accepted %s message(s) for blood request %s",
            sent,
            request_id,
        )
    return {"status": status, "sent": sent, "failed": failed}


def email_matching_donors(
    record,
    requester_user_id,
    recipient_user_ids=None,
    requester_email=None,
):
    try:
        city_variants = city_name_variants(record.city)
        donor_filters = [
            DonorDetails.blood_group == record.blood_group,
            DonorDetails.availability_status == "available",
            DonorDetails.verification_status == "accepted",
            User.account_status == "active",
            db.func.lower(db.func.trim(User.city)).in_(city_variants),
            ~donor_has_active_accepted_request_filter(),
            ~DonorDetails.request_matches.any(
                db.and_(
                    BloodRequestDonor.request_id == record.request_id,
                    db.or_(
                        BloodRequestDonor.response_status.in_(
                            (
                                "accepted",
                                "declined",
                                "medically_unfit",
                                "not_eligible",
                                "not_donated",
                            )
                        ),
                        BloodRequestDonor.completed_at.isnot(None),
                    ),
                )
            ),
        ]
        if requester_user_id is not None:
            donor_filters.append(User.user_id != requester_user_id)
        if requester_email:
            donor_filters.append(
                db.func.lower(db.func.trim(User.email))
                != normalized_email(requester_email)
            )
        if recipient_user_ids is not None:
            donor_filters.append(User.user_id.in_(recipient_user_ids))
        query = (
            db.session.query(DonorDetails, User)
            .join(User, User.user_id == DonorDetails.user_id)
            .filter(*donor_filters)
        )
        donors = query.all()
        recipients = [
            (user.user_id, user.email, user.full_name)
            for donor, user in donors
            if donor_is_eligible(donor) and user.email
        ]
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception(
            "Could not find matching donors for blood request %s",
            record.request_id,
        )
        return {"status": "lookup_failed", "sent": 0, "failed": 0}
    db.session.rollback()

    if not recipients:
        return {"status": "no_matching_donors", "sent": 0, "failed": 0}

    dashboard_url = (
        os.getenv("PUBLIC_APP_URL", "http://127.0.0.1:5000").rstrip("/")
        + "/donor-dashboard.html"
    )
    required_date = (
        record.required_by.isoformat()
        if getattr(record, "required_by", None)
        else "Not specified"
    )
    messages = []
    failed = 0
    for user_id, recipient_email, recipient_name in recipients:
        message = EmailMessage()
        try:
            message["Subject"] = "A blood request matches your donor profile"
            message["To"] = recipient_email
            plain_content = (
                f"Hello {recipient_name},\n\n"
                "A new blood request matches your donor profile.\n\n"
                f"Blood group: {record.blood_group}\n"
                f"Hospital: {record.hospital_name}\n"
                f"City: {record.city}\n"
                f"Required date: {required_date}\n\n"
                f"Sign in to review the request: {dashboard_url}\n\n"
                "Patient details are available after you sign in to Blood Bridge."
            )
            safe_name = html.escape(recipient_name)
            safe_blood_group = html.escape(record.blood_group)
            safe_hospital = html.escape(record.hospital_name)
            safe_city = html.escape(record.city)
            safe_required_date = html.escape(required_date)
            safe_dashboard_url = html.escape(dashboard_url, quote=True)
            html_content = f"""\
<!doctype html>
<html>
  <body style="font-family:Arial,sans-serif;color:#202124;line-height:1.5;">
    <p>Hello <strong>{safe_name}</strong>,</p>
    <p>A new blood request matches your donor profile.</p>
    <p>
      <strong>Blood group: {safe_blood_group}</strong><br>
      <strong>Hospital: {safe_hospital}</strong><br>
      <strong>City: {safe_city}</strong><br>
      <strong>Required date: {safe_required_date}</strong>
    </p>
    <p><a href="{safe_dashboard_url}">Sign in to review the request</a></p>
    <p>Patient details are available after you sign in to Blood Bridge.</p>
  </body>
</html>"""
            message.set_content(plain_content)
            message.add_alternative(html_content, subtype="html")
        except ValueError:
            app.logger.warning(
                "Skipping invalid email address for donor user %s (request %s)",
                user_id,
                record.request_id,
            )
            failed += 1
            continue
        messages.append((user_id, message))

    delivery = send_email_messages(messages, record.request_id)
    delivery["failed"] += failed
    delivery["status"] = (
        "sent"
        if delivery["failed"] == 0
        else "partial_failure" if delivery["sent"] else "failed"
    )
    return delivery


def email_requester_after_donor_acceptance(record, donor, donor_number):
    requester = getattr(record, "requester", None)
    requester_user = getattr(requester, "user", None) if requester else None
    recipient_email = getattr(record, "attender_email", None) or getattr(
        requester_user, "email", None
    )
    if not recipient_email:
        app.logger.warning(
            "No requester email is available for accepted blood request %s",
            record.request_id,
        )
        return False

    message = EmailMessage()
    try:
        message["Subject"] = f"Donor {donor_number} accepted your blood request"
        message["To"] = recipient_email
        message.set_content(
            f"Donor {donor_number} has accepted your blood request.\n\n"
            f"Donor name: {donor.user.full_name}\n"
            f"Blood group: {donor.blood_group}\n"
            f"Contact number: {donor.user.phone_number}\n\n"
            "Please contact the donor to coordinate."
        )
    except ValueError:
        app.logger.warning(
            "Invalid requester email for accepted blood request %s",
            record.request_id,
        )
        return False

    result = send_email_messages([("requester", message)], record.request_id)
    return result["status"] == "sent" and result["sent"] == 1


INELIGIBLE_MESSAGE = (
    "You must be older than 18 and younger than 65, and complete 90 days after your last donation."
)


@app.get("/api/health")
def health():
    return jsonify(status="ok", database=database_backend)


@app.post("/api/auth/register")
def register_user():
    role = str(json_body().get("role") or "requester").strip().lower()
    if role == "requester":
        return jsonify(
            message="Requester accounts are no longer available. Submit a blood request without signing in."
        ), 410
    if role == "admin":
        return jsonify(message="Public registration for admin is not allowed."), 403
    return jsonify(
        message="Use the dedicated donor application."
    ), 400


@app.post("/api/auth/login")
def login():
    data = json_body()
    email = normalized_email(data.get("email"))
    password = str(data.get("password") or "")
    user = User.query.filter_by(email=email).first() if email else None
    if user is None or not check_password_hash(user.password_hash, password):
        return jsonify(message="Invalid email or password."), 401
    if user.account_status != "active":
        return jsonify(message="Your account is inactive."), 403
    if user.role == "requester" and not user_has_role(user, "donor"):
        return jsonify(
            message="Requester accounts are no longer supported. Blood requests do not require an account."
        ), 403
    if user.role == "blood_bank":
        return jsonify(message="Blood bank logins are no longer supported."), 403
    token = create_access_token(identity=str(user.user_id))
    return jsonify(token=token, user=serialize_user(user))


@app.get("/api/auth/me")
@jwt_required()
def auth_me():
    user = current_user()
    if user is None:
        return jsonify(message="User not found."), 401
    if user.role == "requester" and not user_has_role(user, "donor"):
        return jsonify(message="Requester accounts are no longer supported."), 403
    if user.role == "blood_bank":
        return jsonify(message="Blood bank logins are no longer supported."), 403
    return jsonify(user=serialize_user(user))


@app.post("/api/donors/register")
@jwt_required(optional=True)
def register_donor():
    data = form_body()
    user = current_user()
    name = str(data.get("name") or "").strip()
    email = normalized_email(data.get("email"))
    phone = str(data.get("phone") or "").strip()
    gender = str(data.get("gender") or "").strip().lower()
    address = str(data.get("address") or "").strip()
    password = str(data.get("password") or "")
    identity_document_type = str(data.get("identity_document_type") or "").strip().lower()
    if user is not None and email != normalized_email(user.email):
        return jsonify(message="Incorrect email address."), 400
    if not valid_phone_number(phone):
        return jsonify(message="Enter a valid 10-digit phone number."), 400
    if not valid_gender(gender):
        return jsonify(message="Select a valid gender."), 400
    if not address or len(address) > 255:
        return jsonify(message="Enter an address of 255 characters or fewer."), 400
    if identity_document_type not in {"aadhaar", "identity_card"}:
        return jsonify(message="Select Aadhaar or another identity card for identity proof."), 400
    if not donor_consent_complete(data):
        return jsonify(message="Accept every donor declaration to continue."), 400
    blood_group = str(data.get("blood_group") or "").strip().upper()
    valid_groups = {"A+", "A-", "B+", "B-", "O+", "O-", "AB+", "AB-"}
    try:
        date_of_birth = parse_date(data.get("dob"), "Date of birth")
        age = donor_age(date_of_birth) if date_of_birth else int(data.get("age") or 0)
        last_donation = parse_date(data.get("last_donation"), "Last donation date")
        questionnaire = parse_health_questionnaire(data.get("health_questionnaire"))
    except (TypeError, ValueError) as error:
        return jsonify(message=str(error)), 400

    if not date_of_birth:
        return jsonify(message="Date of birth is required."), 400
    if date_of_birth > date.today():
        return jsonify(message="Date of birth cannot be in the future."), 400
    if not data.get("city") or (
        user is None and (not name or not email or not phone or not password)
    ):
        return jsonify(message="Name, email, phone, password and city are required."), 400
    if not donor_age_is_valid(age):
        return jsonify(message="Donors must be older than 18 and younger than 65."), 400
    if user is None and (
        len(password) < 8
        or not re.search(r"[0-9]", password)
        or not re.search(r"[a-z]", password)
    ):
        return jsonify(
            message="Password should be at least 8 characters including a number and a lowercase letter."
        ), 400
    if blood_group not in valid_groups:
        return jsonify(message="Select a valid blood group."), 400
    if last_donation and last_donation > date.today():
        return jsonify(message="Last donation date cannot be in the future."), 400
    if user is not None:
        if not user_has_role(user, "donor"):
            return jsonify(message="Sign in with a donor account to update its application."), 403
        if user.donor is not None:
            return jsonify(message="You already have a donor application."), 409
        if phone != user.phone_number:
            return jsonify(message="Use the same phone number as your donor account."), 400
        if user.gender and user.gender != gender:
            return jsonify(message="Use the same gender as your existing account."), 400
    else:
        if phone_number_in_use(phone):
            return jsonify(
                message="This phone number is already registered. Use your existing account or enter a different number."
            ), 409
        if User.query.filter_by(email=email).first():
            return jsonify(
                message="An account with this email already exists. Sign in to add donor access to that account."
            ), 409

    try:
        documents, created_paths = store_application_documents(required=True)
    except ValueError as error:
        return jsonify(message=str(error)), 400
    except OSError:
        app.logger.exception("Failed to store donor application documents")
        return jsonify(message="Could not securely store uploaded documents."), 500

    if user is not None:
        user.city = str(data["city"]).strip()
    else:
        user = User(
            full_name=name,
            email=email,
            phone_number=phone,
            password_hash=generate_password_hash(password),
            role="donor",
            gender=gender,
            address=address,
            city=str(data["city"]).strip(),
            pincode=data.get("pincode"),
        )
    if user is not None:
        user.gender = gender
        user.address = address
    donor = DonorDetails(
        age=age,
        date_of_birth=date_of_birth,
        blood_group=blood_group,
        last_donation_date=last_donation,
        verification_status="pending",
        application_submitted_at=datetime.utcnow(),
        health_questionnaire=questionnaire,
        identity_document_type=identity_document_type,
        identity_document_path=documents["identity_document"],
        medical_certificate_path=documents["medical_certificate"],
        donation_certificate_path=documents.get("donation_certificate"),
        donor_consent_version=DONOR_CONSENT_VERSION,
        donor_consent_at=datetime.utcnow(),
        availability_status="available" if form_boolean(data.get("available")) else "unavailable",
        eligible_status="eligible",
    )
    user.donor = donor
    eligible = donor_is_eligible(donor)
    donor.eligible_status = "eligible" if eligible else "ineligible"
    if not eligible:
        donor.availability_status = "unavailable"
    try:
        db.session.add(user)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        discard_private_files(created_paths)
        app.logger.exception("Failed to save donor registration to the database")
        return jsonify(message="Could not save donor registration to the database."), 500
    return jsonify(
        message="Donor application submitted for verification.",
        user=serialize_user(user),
        verification_status=donor.verification_status,
    ), 201


@app.get("/api/donors/application")
@roles_required("donor", allow_unverified_donor=True)
def donor_application():
    user = current_user()
    donor = DonorDetails.query.filter_by(user_id=user.user_id).first()
    if donor is None:
        return jsonify(message="Donor application not found."), 404
    return jsonify(
        id=donor.donor_id,
        status=donor.verification_status,
        remarks=donor.verification_remarks or "",
        submitted_at=donor.application_submitted_at.isoformat(),
        name=user.full_name,
        email=user.email,
        phone=user.phone_number,
        age=donor.age,
        date_of_birth=donor.date_of_birth.isoformat() if donor.date_of_birth else None,
        gender=user.gender,
        address=user.address or "",
        blood_group=donor.blood_group,
        last_donation=donor.last_donation_date.isoformat()
        if donor.last_donation_date
        else None,
        available=donor.availability_status == "available",
        city=user.city or "",
        health_questionnaire=donor.health_questionnaire or {},
        identity_document_type=donor.identity_document_type or "",
        consent_version=donor.donor_consent_version or "",
        consent_at=donor.donor_consent_at.isoformat() + "Z"
        if donor.donor_consent_at
        else None,
        has_identity_document=bool(donor.identity_document_path),
        has_medical_certificate=bool(donor.medical_certificate_path),
        has_donation_certificate=bool(donor.donation_certificate_path),
    )


@app.patch("/api/donors/application")
@roles_required("donor", allow_unverified_donor=True)
def resubmit_donor_application():
    user = current_user()
    donor = db.session.execute(
        db.select(DonorDetails)
        .where(DonorDetails.user_id == user.user_id)
        .with_for_update()
    ).scalar_one_or_none()
    if donor is None:
        return jsonify(message="Donor application not found."), 404
    if donor.verification_status != "defective":
        return jsonify(message="Only defective applications can be corrected and resubmitted."), 409

    data = form_body()
    if normalized_email(data.get("email")) != normalized_email(user.email):
        return jsonify(message="Incorrect email address."), 400
    name = str(data.get("name") or "").strip()
    phone = str(data.get("phone") or "").strip()
    gender = str(data.get("gender") or "").strip().lower()
    address = str(data.get("address") or "").strip()
    identity_document_type = str(data.get("identity_document_type") or "").strip().lower()
    city = str(data.get("city") or "").strip()
    blood_group = str(data.get("blood_group") or "").strip().upper()
    valid_groups = {"A+", "A-", "B+", "B-", "O+", "O-", "AB+", "AB-"}
    try:
        date_of_birth = parse_date(data.get("dob"), "Date of birth")
        last_donation = parse_date(data.get("last_donation"), "Last donation date")
        questionnaire = parse_health_questionnaire(data.get("health_questionnaire"))
    except ValueError as error:
        return jsonify(message=str(error)), 400
    if date_of_birth is None:
        date_of_birth = donor.date_of_birth
    if (
        not name
        or not valid_phone_number(phone)
        or not valid_gender(gender)
        or not address
        or len(address) > 255
        or not city
        or date_of_birth is None
        or date_of_birth > date.today()
        or blood_group not in valid_groups
    ):
        return jsonify(message="Provide valid personal details, date of birth, blood group and city."), 400
    age = donor_age(date_of_birth)
    if not donor_age_is_valid(age):
        return jsonify(message="Donors must be older than 18 and younger than 65."), 400
    if identity_document_type not in {"aadhaar", "identity_card"}:
        return jsonify(message="Select Aadhaar or another identity card for identity proof."), 400
    if not donor_consent_complete(data):
        return jsonify(message="Accept every donor declaration to continue."), 400
    if phone_number_in_use(phone, exclude_user_id=user.user_id):
        return jsonify(message="This phone number is already registered to another account."), 409
    if last_donation and last_donation > date.today():
        return jsonify(message="Last donation date cannot be in the future."), 400
    try:
        documents, created_paths = store_application_documents(
            required=True,
            previous={
                "identity_document": donor.identity_document_path,
                "medical_certificate": donor.medical_certificate_path,
                "donation_certificate": donor.donation_certificate_path,
            },
        )
    except ValueError as error:
        return jsonify(message=str(error)), 400
    except OSError:
        app.logger.exception("Failed to store corrected donor application documents")
        return jsonify(message="Could not securely store uploaded documents."), 500

    old_paths = {
        donor.identity_document_path,
        donor.medical_certificate_path,
        donor.donation_certificate_path,
    }
    donor.age = age
    donor.date_of_birth = date_of_birth
    donor.blood_group = blood_group
    donor.last_donation_date = last_donation
    donor.health_questionnaire = questionnaire
    donor.identity_document_type = identity_document_type
    donor.identity_document_path = documents["identity_document"]
    donor.medical_certificate_path = documents["medical_certificate"]
    donor.donation_certificate_path = documents.get("donation_certificate")
    donor.donor_consent_version = DONOR_CONSENT_VERSION
    donor.donor_consent_at = datetime.utcnow()
    donor.verification_status = "pending"
    donor.verification_remarks = None
    donor.application_submitted_at = datetime.utcnow()
    eligible = donor_is_eligible(donor)
    donor.eligible_status = "eligible" if eligible else "ineligible"
    donor.availability_status = (
        "available" if form_boolean(data.get("available")) and eligible else "unavailable"
    )
    user.full_name = name
    user.phone_number = phone
    user.gender = gender
    user.address = address
    user.city = city
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        discard_private_files(created_paths)
        app.logger.exception("Failed to resubmit donor application")
        return jsonify(message="Could not resubmit donor application."), 500

    replaced_paths = [
        previous
        for previous in old_paths
        if previous
        and previous not in {
            donor.identity_document_path,
            donor.medical_certificate_path,
            donor.donation_certificate_path,
        }
    ]
    discard_private_files(replaced_paths)
    return jsonify(message="Your corrections were submitted for verification.", status="pending")


@app.get("/api/donors/me")
@roles_required("donor")
def donor_profile():
    user = current_user()
    donor = DonorDetails.query.filter_by(user_id=user.user_id).first()
    if donor is None:
        return jsonify(message="Donor profile not found."), 404
    eligible = donor_is_eligible(donor)
    next_date = (
        donor.last_donation_date + timedelta(days=DONATION_INTERVAL_DAYS)
        if donor.last_donation_date
        else None
    )
    return jsonify(
        id=donor.donor_id,
        name=user.full_name,
        email=user.email,
        phone=user.phone_number,
        blood_group=donor.blood_group,
        city=user.city,
        available=donor.availability_status == "available" and eligible,
        eligible=eligible,
        last_donation=donor.last_donation_date.isoformat() if donor.last_donation_date else None,
        next_eligible=next_date.isoformat() if next_date else None,
        total_donations=DonationHistory.query.filter_by(donor_id=donor.donor_id).count(),
    )


@app.patch("/api/donors/me/availability")
@roles_required("donor")
def donor_availability():
    donor = DonorDetails.query.filter_by(user_id=current_user().user_id).first()
    if donor is None:
        return jsonify(message="Donor profile not found."), 404
    value = json_body().get("available")
    if not isinstance(value, bool):
        return jsonify(message="Availability must be true or false."), 400

    eligible = donor_is_eligible(donor)
    donor.eligible_status = "eligible" if eligible else "ineligible"
    if value and not eligible:
        donor.availability_status = "unavailable"
        db.session.commit()
        return jsonify(message=INELIGIBLE_MESSAGE, available=False, eligible=False), 400

    donor.availability_status = "available" if value else "unavailable"
    db.session.commit()
    return jsonify(message="Availability updated.", available=value, eligible=eligible)


@app.get("/api/donors/debug-status")
@roles_required("donor")
def donor_debug_status():
    """Temporary debug endpoint — shows why incoming requests may be hidden."""
    user = current_user()
    donor = DonorDetails.query.filter_by(user_id=user.user_id).first()
    if donor is None:
        return jsonify(message="Donor profile not found."), 404
    city_variants = city_name_variants(donor.user.city)
    pending_matches = BloodRequestDonor.query.filter_by(
        donor_id=donor.donor_id,
        response_status="pending",
    ).all()
    requests_info = []
    for m in pending_matches:
        req = db.session.get(BloodRequest, m.request_id)
        requests_info.append({
            "request_id": m.request_id,
            "request_status": req.request_status if req else "NOT FOUND",
            "request_city": req.city if req else None,
            "request_blood_group": req.blood_group if req else None,
            "completed_at": m.completed_at.isoformat() if m.completed_at else None,
        })
    return jsonify(
        donor_id=donor.donor_id,
        blood_group=donor.blood_group,
        availability_status=donor.availability_status,
        verification_status=donor.verification_status,
        eligible=donor_is_eligible(donor),
        city=donor.user.city,
        city_variants=city_variants,
        account_status=user.account_status,
        pending_match_rows=len(pending_matches),
        pending_matches=requests_info,
    )


@app.get("/api/donors/incoming-requests")
@roles_required("donor")
def donor_incoming_requests():
    user = current_user()
    donor = DonorDetails.query.filter_by(user_id=user.user_id).first()
    if donor is None:
        return jsonify(message="Donor profile not found."), 404
    donor_city = (donor.user.city or "").strip().lower()
    if (
        donor.availability_status != "available"
        or not donor_is_eligible(donor)
        or not donor_city
    ):
        return jsonify([])

    donor_city_variants = city_name_variants(donor.user.city)
    records = (
        BloodRequest.query.filter_by(
            request_status="pending",
            blood_group=donor.blood_group,
        )
        .filter(BloodRequest.created_at > donor.created_at)
        .filter(db.func.lower(db.func.trim(BloodRequest.city)).in_(donor_city_variants))
        .filter(
            BloodRequest.donor_matches.any(
                db.and_(
                    BloodRequestDonor.donor_id == donor.donor_id,
                    BloodRequestDonor.response_status == "pending",
                    BloodRequestDonor.completed_at.is_(None),
                )
            )
        )
        .order_by(BloodRequest.created_at.desc())
        .all()
    )
    return jsonify(
        [
            serialize_request(record, viewer_role="donor", viewer_user_id=user.user_id)
            for record in records
        ]
    )


@app.post("/api/blood-requests/email-otp")
def send_blood_request_email_otp():
    try:
        allowed, retry_after = consume_public_request_quota(
            f"email-otp:{request.remote_addr}"
        )
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not apply email verification rate limit")
        return jsonify(message="Email verification is temporarily unavailable."), 503
    if not allowed:
        response = jsonify(
            message="Too many verification requests from this network. Try again later."
        )
        response.headers["Retry-After"] = str(retry_after)
        return response, 429

    data = json_body()
    if str(data.get("website") or "").strip():
        return jsonify(message="Could not send an email verification code."), 400
    email = normalized_email(data.get("email"))
    if not valid_email_address(email):
        return jsonify(message="Enter a valid email address."), 400

    now = datetime.utcnow()
    try:
        db.session.execute(
            db.delete(BloodRequestEmailOtp).where(
                BloodRequestEmailOtp.expires_at < now - timedelta(days=1)
            )
        )
        challenge = db.session.execute(
            db.select(BloodRequestEmailOtp)
            .where(BloodRequestEmailOtp.email == email)
            .with_for_update()
        ).scalar_one_or_none()
        if challenge is not None:
            elapsed = (now - challenge.last_sent_at).total_seconds()
            if elapsed < REQUEST_EMAIL_OTP_RESEND_SECONDS:
                retry_after = max(
                    1, REQUEST_EMAIL_OTP_RESEND_SECONDS - int(elapsed)
                )
                db.session.rollback()
                response = jsonify(
                    message="Wait before requesting another verification code."
                )
                response.headers["Retry-After"] = str(retry_after)
                return response, 429

        challenge_id = secrets.token_urlsafe(24)
        code = f"{secrets.randbelow(1_000_000):06d}"
        if challenge is None:
            challenge = BloodRequestEmailOtp(
                email=email,
                challenge_id=challenge_id,
                code_hash=request_email_otp_hash(email, challenge_id, code),
                expires_at=now + timedelta(minutes=REQUEST_EMAIL_OTP_TTL_MINUTES),
                attempt_count=0,
                last_sent_at=now,
            )
            db.session.add(challenge)
        else:
            challenge.challenge_id = challenge_id
            challenge.code_hash = request_email_otp_hash(email, challenge_id, code)
            challenge.expires_at = now + timedelta(
                minutes=REQUEST_EMAIL_OTP_TTL_MINUTES
            )
            challenge.attempt_count = 0
            challenge.last_sent_at = now
            challenge.verified_at = None
            challenge.consumed_at = None
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not save blood request email verification")
        return jsonify(message="Email verification is temporarily unavailable."), 503

    message = EmailMessage()
    message["To"] = email
    message["Subject"] = "Your Blood Bridge verification code"
    message.set_content(
        "Please verify your email address.\n\n"
        f"Your Blood Bridge verification code is {code}.\n\n"
        f"This code expires in {REQUEST_EMAIL_OTP_TTL_MINUTES} minutes and can "
        "only be used once. Enter it on the request form to verify your email "
        "address.\n\n"
        "Do not share this code with anyone. Blood Bridge staff will never ask "
        "you for it by phone or email.\n\n"
        "If you did not request this code, you can ignore this message.\n\n"
        "Blood Bridge"
    )
    html_content = f"""\
<!doctype html>
<html>
  <body style="margin:0;padding:24px 12px;background:#f3f4f6;font-family:Arial,sans-serif;color:#202124;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;">
      <tr>
        <td align="center">
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;border:1px solid #e1e4e8;border-radius:8px;background:#ffffff;">
            <tr>
              <td style="padding:28px 32px;">
                <p style="margin:0 0 20px;font-size:22px;font-weight:700;">Please verify your email address</p>
                <p style="margin:0 0 18px;font-size:15px;line-height:1.6;">Use this code to verify your email for your Blood Bridge request:</p>
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;margin:0 0 20px;">
                  <tr>
                    <td class="otp-code" align="center" style="border:1px solid #d6dbe1;border-radius:6px;background:#f8fafc;padding:18px 12px;color:#2457c5;font-family:Arial,sans-serif;font-size:32px;font-weight:700;letter-spacing:8px;">
                      {code}
                    </td>
                  </tr>
                </table>
                <p style="margin:0 0 14px;font-size:14px;line-height:1.6;">This code expires in <strong>{REQUEST_EMAIL_OTP_TTL_MINUTES} minutes</strong> and can only be used once.</p>
                <p style="margin:0 0 14px;font-size:14px;line-height:1.6;"><strong>Do not share this code with anyone.</strong> Blood Bridge staff will never ask you for it by phone or email.</p>
                <p style="margin:0;font-size:14px;line-height:1.6;">Enter the code on the request form to verify your email address.</p>
              </td>
            </tr>
            <tr>
              <td style="border-top:1px solid #e1e4e8;padding:18px 32px;color:#6b7280;font-size:12px;line-height:1.6;">
                If you did not request this code, you can ignore this email.<br>
                Blood Bridge
              </td>
            </tr>
          </table>
        </td>
      </tr>
    </table>
  </body>
</html>"""
    message.add_alternative(html_content, subtype="html")
    delivery = send_email_messages([("requester", message)], "email-verification")
    if delivery.get("status") != "sent" or delivery.get("sent") != 1:
        try:
            challenge = db.session.get(BloodRequestEmailOtp, email)
            if challenge is not None and challenge.challenge_id == challenge_id:
                challenge.consumed_at = datetime.utcnow()
                db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Could not invalidate unsent email verification code")
        return jsonify(
            message="Could not send the verification code. Check the email service configuration and try again."
        ), 503

    return jsonify(
        message=(
            "The email provider accepted the verification message. "
            "Check your inbox and spam folder."
        ),
        challenge_id=challenge_id,
        expires_in=REQUEST_EMAIL_OTP_TTL_MINUTES * 60,
        resend_after=REQUEST_EMAIL_OTP_RESEND_SECONDS,
    )


@app.post("/api/blood-requests/email-otp/verify")
def verify_blood_request_email_otp():
    data = json_body()
    email = normalized_email(data.get("email"))
    challenge_id = str(data.get("challenge_id") or "").strip()
    code = str(data.get("code") or "").strip()
    if (
        not valid_email_address(email)
        or not challenge_id
        or len(challenge_id) > 43
        or not re.fullmatch(r"\d{6}", code)
    ):
        return jsonify(message="Enter the verification code sent to your email."), 400

    now = datetime.utcnow()
    try:
        challenge = db.session.execute(
            db.select(BloodRequestEmailOtp)
            .where(
                BloodRequestEmailOtp.email == email,
                BloodRequestEmailOtp.challenge_id == challenge_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if (
            challenge is None
            or challenge.consumed_at is not None
            or challenge.expires_at <= now
        ):
            db.session.rollback()
            return jsonify(
                message="This verification code is invalid or expired. Request a new code."
            ), 400
        expected_hash = request_email_otp_hash(email, challenge_id, code)
        if challenge.verified_at is not None:
            db.session.rollback()
            if hmac.compare_digest(challenge.code_hash, expected_hash):
                return jsonify(message="Email address verified.")
            return jsonify(message="That verification code is incorrect."), 400
        if challenge.attempt_count >= REQUEST_EMAIL_OTP_MAX_ATTEMPTS:
            db.session.rollback()
            return jsonify(
                message="Too many incorrect codes. Request a new verification code."
            ), 429

        if not hmac.compare_digest(challenge.code_hash, expected_hash):
            challenge.attempt_count += 1
            attempts_exhausted = (
                challenge.attempt_count >= REQUEST_EMAIL_OTP_MAX_ATTEMPTS
            )
            db.session.commit()
            return jsonify(
                message=(
                    "Too many incorrect codes. Request a new verification code."
                    if attempts_exhausted
                    else "That verification code is incorrect. Try again."
                )
            ), 429 if attempts_exhausted else 400

        challenge.verified_at = now
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not verify blood request email")
        return jsonify(message="Email verification is temporarily unavailable."), 503

    return jsonify(message="Email address verified.")


@app.post("/api/blood-requests")
def create_blood_request():
    try:
        allowed, retry_after = consume_public_request_quota(request.remote_addr)
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not apply public blood request rate limit")
        return jsonify(message="Blood request submission is temporarily unavailable."), 503
    if not allowed:
        response = jsonify(
            message="Too many requests from this network. Please try again later."
        )
        response.headers["Retry-After"] = str(retry_after)
        return response, 429

    data = json_body()
    if str(data.get("website") or "").strip():
        return jsonify(message="Could not submit this request."), 400

    try:
        raw_age = data.get("patient_age")
        raw_units = data.get("units_required")
        if isinstance(raw_age, bool) or isinstance(raw_units, bool):
            raise ValueError
        patient_age = int(raw_age)
        units = int(raw_units)
    except (TypeError, ValueError):
        return jsonify(message="Patient age and required units must be numbers."), 400

    blood_group = str(data.get("blood_group") or "").strip().upper()
    patient_name = str(data.get("patient_name") or "").strip()
    patient_gender = str(data.get("patient_gender") or "").strip().lower()
    hospital = str(data.get("hospital_name") or "").strip()
    hospital_address = str(data.get("hospital_address") or "").strip()
    city = str(data.get("city") or "").strip()
    pincode = str(data.get("pincode") or "").strip()
    raw_hospital_id = data.get("hospital_id")
    selected_hospital = None
    if raw_hospital_id not in (None, ""):
        try:
            if isinstance(raw_hospital_id, bool) or not re.fullmatch(
                r"\d+", str(raw_hospital_id).strip()
            ):
                raise ValueError
            hospital_id = int(str(raw_hospital_id).strip())
        except (TypeError, ValueError):
            return jsonify(message="Select a valid hospital."), 400
        if not 1 <= hospital_id <= 9223372036854775807:
            return jsonify(message="Select a valid hospital."), 400
        try:
            selected_hospital = db.session.get(Hospital, hospital_id)
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Could not validate selected hospital")
            return jsonify(message="Hospital validation is temporarily unavailable."), 503
        if selected_hospital is None:
            return jsonify(message="The selected hospital does not exist."), 400
        request_city = canonical_directory_city(data.get("city"))
        if (
            not selected_hospital.verified
            or not selected_hospital.is_active
            or selected_hospital.review_status != "verified"
            or request_city != canonical_directory_city(selected_hospital.city)
        ):
            return jsonify(message="Select an active hospital in the selected city."), 400
        hospital = selected_hospital.hospital_name
        hospital_address = selected_hospital.address or ""
        pincode = selected_hospital.pincode or ""
        city = selected_hospital.city or MANGALURU_DIRECTORY_CITY
    attender_name = str(data.get("attender_name") or "").strip()
    attender_phone = str(data.get("attender_phone") or "").strip()
    attender_email = normalized_email(data.get("attender_email"))
    email_otp_challenge_id = str(
        data.get("email_otp_challenge_id") or ""
    ).strip()
    purpose = str(data.get("purpose") or "").strip().lower()
    notes = str(data.get("notes") or "").strip()
    valid_groups = {"A+", "A-", "B+", "B-", "O+", "O-", "AB+", "AB-"}
    valid_purposes = {
        "surgery",
        "accident_emergency",
        "medical_treatment",
        "delivery",
        "others",
    }
    try:
        required_by = parse_date(data.get("required_by"), "Required by date")
    except ValueError as error:
        return jsonify(message=str(error)), 400

    if (
        not patient_name
        or len(patient_name) > 150
        or not 0 <= patient_age <= 120
        or patient_gender not in VALID_GENDERS
        or not 1 <= units <= 1000
        or blood_group not in valid_groups
        or required_by is None
        or required_by < date.today()
        or not hospital
        or len(hospital) > 200
        or len(hospital_address) > 255
        or (
            selected_hospital is None
            and not re.fullmatch(r"\d{6}", pincode)
        )
        or len(pincode) > 20
        or not city
        or len(city) > 100
        or not attender_name
        or len(attender_name) > 150
        or not valid_phone_number(attender_phone)
        or not valid_email_address(attender_email)
        or (purpose and purpose not in valid_purposes)
        or len(notes) > 2000
    ):
        return jsonify(message="Review the request details and correct any invalid fields."), 400
    if not email_otp_challenge_id or len(email_otp_challenge_id) > 43:
        return jsonify(message="Verify your email address before submitting the request."), 403

    try:
        lifelink_matches = lifelink_blood_bank_candidates(
            blood_group, city, units
        )
    except LifeLinkApiError as error:
        app.logger.warning("LifeLink stock lookup failed: %s", error)
        return jsonify(
            message=f"Could not check connected blood-bank stock: {error}"
        ), 502

    record = BloodRequest(
        public_id=secrets.token_urlsafe(24),
        requester_id=None,
        patient_name=patient_name,
        patient_age=patient_age,
        patient_gender=patient_gender,
        blood_group=blood_group,
        required_units=units,
        required_by=required_by,
        hospital_id=selected_hospital.hospital_id if selected_hospital else None,
        hospital_name=hospital,
        hospital_address=hospital_address,
        city=city,
        pincode=pincode,
        attender_name=attender_name,
        attender_phone=attender_phone,
        attender_email=attender_email,
        purpose=purpose,
        notes=notes or None,
        urgency="high",
        request_status="pending",
    )
    try:
        bank_matches = [
            bank
            for bank in blood_bank_candidates_for_request(
                blood_group, city, units
            )
            if bank.get("stock_is_recent")
        ]
        bank_matches.extend(lifelink_matches)
        bank_matches = deduplicate_blood_bank_candidates(bank_matches)
        bank_matches = rank_blood_bank_candidates(
            bank_matches, selected_hospital
        )
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not rank eligible blood-bank matches")
        return jsonify(
            message="Blood-bank availability is temporarily unavailable."
        ), 503

    try:
        email_challenge = db.session.execute(
            db.select(BloodRequestEmailOtp)
            .where(
                BloodRequestEmailOtp.email == attender_email,
                BloodRequestEmailOtp.challenge_id == email_otp_challenge_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        now = datetime.utcnow()
        if (
            email_challenge is None
            or email_challenge.verified_at is None
            or email_challenge.consumed_at is not None
            or email_challenge.expires_at <= now
        ):
            db.session.rollback()
            return jsonify(
                message="Verify your email address before submitting the request."
            ), 403
        email_challenge.consumed_at = now
        db.session.add(record)
        db.session.flush()
<<<<<<< HEAD
        is_kmc_hospital_selected = (
            selected_hospital is not None
            and selected_hospital.hospital_name == KMC_HOSPITAL_NAME
        )
        bank_matches = [
            bank
            for bank in blood_bank_candidates_for_request(
                blood_group, city, units
            )
            if bank.get("stock_is_recent")
        ]
        bank_matches.extend(lifelink_matches)
        bank_matches = deduplicate_blood_bank_candidates(bank_matches)
        # Strip the associated_hospital_name badge from every result when the
        # patient did NOT select KMC Hospital — the badge must only appear for
        # KMC Hospital selections.
        if not is_kmc_hospital_selected:
            for bank in bank_matches:
                bank["associated_hospital_name"] = None
        else:
            # KMC Hospital selected: sort KMC Blood Centre to the top.
            bank_matches.sort(
                key=lambda b: 0 if b.get("associated_hospital_name") else 1
            )
=======
>>>>>>> feature-branch
        # Persist which path fulfilled this request so the tracking page can
        # hide Raise / Cancel when a blood bank already had stock.
        record.fulfillment_path = "blood_bank" if bank_matches else "donors"
        if bank_matches:
            # Blood bank has stock — mark the request as satisfied immediately.
            record.request_status = "satisfied"
            notified_donors = []
        else:
            notified_donors = notify_eligible_donors(
                record,
                requester_email=attender_email,
            )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Failed to save blood request to the database")
        return jsonify(message="Could not save blood request to the database."), 500
    if bank_matches:
        email_notifications = {
            "status": "not_needed_blood_bank_stock",
            "sent": 0,
            "failed": 0,
        }
    else:
        email_notifications = email_matching_donors(
            record,
            None,
            [recipient.user_id for _, recipient in notified_donors],
            requester_email=attender_email,
        )
    return jsonify(
        message="Blood request created successfully.",
        request={
            "status": record.request_status,
        },
        blood_bank_matches=bank_matches,
        availability_confirmed=False,
        fulfillment_path="blood_bank" if bank_matches else "donors",
        donor_notifications=len(notified_donors),
        email_notifications=email_notifications,
    ), 201


@app.post("/api/request-tracking/email-otp")
def send_request_tracking_email_otp():
    try:
        allowed, retry_after = consume_public_request_quota(
            f"request-tracking-otp:{request.remote_addr}"
        )
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not apply request tracking rate limit")
        return jsonify(message="Request tracking is temporarily unavailable."), 503
    if not allowed:
        response = jsonify(message="Too many attempts. Try again later.")
        response.headers["Retry-After"] = str(retry_after)
        return response, 429

    phone = str(json_body().get("phone") or "").strip()
    if not valid_phone_number(phone):
        return jsonify(message="Enter the 10-digit mobile number used for the request."), 400

    now = datetime.utcnow()
    try:
        db.session.execute(
            db.delete(BloodRequestTrackingOtp).where(
                BloodRequestTrackingOtp.expires_at < now - timedelta(days=1)
            )
        )
        latest_request = (
            BloodRequest.query.filter_by(attender_phone=phone)
            .order_by(BloodRequest.created_at.desc())
            .first()
        )
        email = (
            normalized_email(latest_request.attender_email)
            if latest_request is not None
            else ""
        )
        if not valid_email_address(email):
            db.session.rollback()
            return jsonify(
                message="No blood request found for this phone number."
            ), 404

        previous_challenge = (
            BloodRequestTrackingOtp.query.filter_by(phone=phone)
            .order_by(BloodRequestTrackingOtp.last_sent_at.desc())
            .with_for_update()
            .first()
        )
        if previous_challenge is not None:
            elapsed = (now - previous_challenge.last_sent_at).total_seconds()
            if elapsed < REQUEST_EMAIL_OTP_RESEND_SECONDS:
                retry_after = max(
                    1, REQUEST_EMAIL_OTP_RESEND_SECONDS - int(elapsed)
                )
                db.session.rollback()
                response = jsonify(
                    message="Wait before requesting another verification code."
                )
                response.headers["Retry-After"] = str(retry_after)
                return response, 429

        challenge_id = secrets.token_urlsafe(24)
        code = f"{secrets.randbelow(1_000_000):06d}"
        challenge = BloodRequestTrackingOtp(
            phone=phone,
            email=email,
            challenge_id=challenge_id,
            code_hash=request_tracking_otp_hash(phone, challenge_id, code),
            expires_at=now + timedelta(minutes=REQUEST_EMAIL_OTP_TTL_MINUTES),
            attempt_count=0,
            last_sent_at=now,
        )
        db.session.add(challenge)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not save request tracking verification")
        return jsonify(message="Request tracking is temporarily unavailable."), 503

    if email:
        message = EmailMessage()
        message["To"] = email
        message["Subject"] = "Your Blood Bridge verification code"
        message.set_content(
            "Please verify your email address.\n\n"
            f"Your Blood Bridge request tracking verification code is {code}.\n\n"
            f"This code expires in {REQUEST_EMAIL_OTP_TTL_MINUTES} minutes and can "
            "only be used once. Enter it on the request tracking page to verify "
            "your email address.\n\n"
            "Do not share this code with anyone. Blood Bridge staff will never ask "
            "you for it by phone or email.\n\n"
            "If you did not request this code, you can ignore this message.\n\n"
            "Blood Bridge"
        )
        html_content = f"""\
<!doctype html>
<html>
  <body style="margin:0;padding:24px 12px;background:#f3f4f6;font-family:Arial,sans-serif;color:#202124;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;">
      <tr>
        <td align="center">
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;border:1px solid #e1e4e8;border-radius:8px;background:#ffffff;">
            <tr>
              <td style="padding:28px 32px;">
                <p style="margin:0 0 20px;font-size:22px;font-weight:700;">Please verify your email address</p>
                <p style="margin:0 0 18px;font-size:15px;line-height:1.6;">Use this code to access your Blood Bridge request status:</p>
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;margin:0 0 20px;">
                  <tr>
                    <td class="otp-code" align="center" style="border:1px solid #d6dbe1;border-radius:6px;background:#f8fafc;padding:18px 12px;color:#2457c5;font-family:Arial,sans-serif;font-size:32px;font-weight:700;letter-spacing:8px;">
                      {code}
                    </td>
                  </tr>
                </table>
                <p style="margin:0 0 14px;font-size:14px;line-height:1.6;">This code expires in <strong>{REQUEST_EMAIL_OTP_TTL_MINUTES} minutes</strong> and can only be used once.</p>
                <p style="margin:0 0 14px;font-size:14px;line-height:1.6;"><strong>Do not share this code with anyone.</strong> Blood Bridge staff will never ask you for it by phone or email.</p>
                <p style="margin:0;font-size:14px;line-height:1.6;">Enter the code on the request tracking page to verify your email address.</p>
              </td>
            </tr>
            <tr>
              <td style="border-top:1px solid #e1e4e8;padding:18px 32px;color:#6b7280;font-size:12px;line-height:1.6;">
                If you did not request this code, you can ignore this email.<br>
                Blood Bridge
              </td>
            </tr>
          </table>
        </td>
      </tr>
    </table>
  </body>
</html>"""
        message.add_alternative(html_content, subtype="html")
        delivery = send_email_messages([("requester", message)], "request-tracking")
        if delivery.get("status") != "sent" or delivery.get("sent") != 1:
            try:
                challenge.consumed_at = datetime.utcnow()
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                app.logger.exception(
                    "Could not invalidate unsent request tracking code"
                )
            return jsonify(
                message="Could not send the verification code. Check the email service configuration and try again."
            ), 503

    return jsonify(
        message="A verification code has been emailed to the address used for your request.",
        challenge_id=challenge_id,
        expires_in=REQUEST_EMAIL_OTP_TTL_MINUTES * 60,
        resend_after=REQUEST_EMAIL_OTP_RESEND_SECONDS,
    )


@app.post("/api/request-tracking/email-otp/verify")
def verify_request_tracking_email_otp():
    try:
        allowed, retry_after = consume_public_request_quota(
            f"request-tracking-verify:{request.remote_addr}"
        )
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not apply request tracking verification limit")
        return jsonify(message="Request tracking is temporarily unavailable."), 503
    if not allowed:
        response = jsonify(message="Too many attempts. Try again later.")
        response.headers["Retry-After"] = str(retry_after)
        return response, 429

    data = json_body()
    phone = str(data.get("phone") or "").strip()
    challenge_id = str(data.get("challenge_id") or "").strip()
    code = str(data.get("code") or "").strip()
    if (
        not valid_phone_number(phone)
        or not challenge_id
        or len(challenge_id) > 43
        or not re.fullmatch(r"\d{6}", code)
    ):
        return jsonify(message="Enter the six-digit code sent to your email."), 400

    now = datetime.utcnow()
    try:
        challenge = db.session.execute(
            db.select(BloodRequestTrackingOtp)
            .where(
                BloodRequestTrackingOtp.phone == phone,
                BloodRequestTrackingOtp.challenge_id == challenge_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if (
            challenge is None
            or challenge.email is None
            or challenge.consumed_at is not None
            or challenge.expires_at <= now
        ):
            db.session.rollback()
            return jsonify(
                message="This verification code is invalid or expired. Request a new code."
            ), 400
        if challenge.attempt_count >= REQUEST_EMAIL_OTP_MAX_ATTEMPTS:
            db.session.rollback()
            return jsonify(
                message="Too many incorrect codes. Request a new verification code."
            ), 429

        expected_hash = request_tracking_otp_hash(phone, challenge_id, code)
        if not hmac.compare_digest(challenge.code_hash, expected_hash):
            challenge.attempt_count += 1
            attempts_exhausted = (
                challenge.attempt_count >= REQUEST_EMAIL_OTP_MAX_ATTEMPTS
            )
            db.session.commit()
            return jsonify(
                message=(
                    "Too many incorrect codes. Request a new verification code."
                    if attempts_exhausted
                    else "That verification code is incorrect. Try again."
                )
            ), 429 if attempts_exhausted else 400

        challenge.verified_at = now
        challenge.consumed_at = now
        db.session.commit()
        token = URLSafeTimedSerializer(
            app.config["SECRET_KEY"], salt="blood-request-tracking-session"
        ).dumps({"phone": phone, "email": challenge.email})
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not verify request tracking code")
        return jsonify(message="Request tracking is temporarily unavailable."), 503

    return jsonify(
        message="Phone number verified.",
        access_token=token,
        expires_in=REQUEST_TRACKING_SESSION_TTL_SECONDS,
    )


@app.get("/api/request-tracking/requests")
def get_tracked_blood_requests():
    identity = request_tracking_identity()
    if identity is None:
        return jsonify(message="Verify your phone number to view blood requests."), 401
    records = (
        BloodRequest.query.filter_by(
            attender_phone=identity["phone"],
            attender_email=identity["email"],
        )
        .order_by(BloodRequest.created_at.desc())
        .all()
    )
    return jsonify(
        [
            serialize_request(record, viewer_role="guest_requester")
            for record in records
        ]
    )


def normalized_hospital_text(value):
    return " ".join(str(value or "").casefold().split())


def canonical_directory_city(value):
    return HOSPITAL_CITY_ALIASES.get(str(value or "").strip().casefold())


def canonical_hospital_district(value):
    return HOSPITAL_DISTRICT_ALIASES.get(str(value or "").strip().casefold())


def serialize_hospital(hospital, include_admin_fields=False):
    payload = {
        "id": hospital.hospital_id,
        "hospital_name": hospital.hospital_name,
        "district": hospital.district,
        "state": hospital.state,
        "city": hospital.city,
        "locality": hospital.locality,
        "street": hospital.street,
        "address": hospital.address,
        "phone": hospital.phone,
        "pincode": hospital.pincode,
        "website": hospital.website,
        "latitude": float(hospital.latitude) if hospital.latitude is not None else None,
        "longitude": float(hospital.longitude) if hospital.longitude is not None else None,
        "source": hospital.source,
        "last_synced_at": hospital.last_synced_at.isoformat()
        if hospital.last_synced_at
        else None,
    }
    if include_admin_fields:
        payload.update(
            osm_id=hospital.osm_id,
            osm_type=hospital.osm_type,
            verified=hospital.verified,
            is_active=hospital.is_active,
            review_status=hospital.review_status,
        )
    return payload


def validated_blood_bank_location(data, existing=None):
    fields = {}
    for field, limit in (("latitude", 90), ("longitude", 180)):
        current = getattr(existing, field, None) if existing is not None else None
        value = data.get(field, current)
        if value in (None, ""):
            fields[field] = None
            continue
        if isinstance(value, bool):
            return None, f"{field.capitalize()} must be a valid coordinate."
        try:
            coordinate = float(value)
        except (TypeError, ValueError):
            return None, f"{field.capitalize()} must be a valid coordinate."
        if not math.isfinite(coordinate) or not -limit <= coordinate <= limit:
            return None, f"{field.capitalize()} is outside the valid range."
        fields[field] = coordinate

    association_value = data.get(
        "associated_hospital_id",
        getattr(existing, "associated_hospital_id", None)
        if existing is not None
        else None,
    )
    if association_value in (None, ""):
        fields["associated_hospital_id"] = None
    else:
        try:
            if isinstance(association_value, bool):
                raise ValueError
            associated_hospital_id = int(association_value)
        except (TypeError, ValueError):
            return None, "Select a valid associated hospital."
        if associated_hospital_id < 1:
            return None, "Select a valid associated hospital."
        if db.session.get(Hospital, associated_hospital_id) is None:
            return None, "The associated hospital does not exist."
        fields["associated_hospital_id"] = associated_hospital_id

    inside_value = data.get(
        "inside_hospital_premises",
        getattr(existing, "inside_hospital_premises", False)
        if existing is not None
        else False,
    )
    if inside_value in (True, "true", "1", 1):
        fields["inside_hospital_premises"] = True
    elif inside_value in (False, "false", "0", 0, None, ""):
        fields["inside_hospital_premises"] = False
    else:
        return None, "Specify whether the blood bank is inside the hospital premises."
    if fields["inside_hospital_premises"] and not fields["associated_hospital_id"]:
        return None, "Select an associated hospital before marking the bank as inside."
    return fields, None


@app.get("/api/cities")
def supported_hospital_cities():
    return jsonify(
        [
            {
                "display_name": display_name,
                "city": config["city"],
                "state": config["state"],
                "enabled": config["enabled"],
                "message": None
                if config["enabled"]
                else "Hospital directory coming soon for this city.",
            }
            for display_name, config in HOSPITAL_CITIES.items()
        ]
    )


@app.get("/api/hospitals")
def public_hospitals():
    city = canonical_directory_city(request.args.get("city"))
    if city is None:
        return jsonify(message="Select a valid city."), 400
    config = next(
        (item for item in HOSPITAL_CITIES.values() if item["city"] == city), None
    )
    if config is None or not config["enabled"]:
        return jsonify(
            hospitals=[],
            sync={"city": city, "status": "coming_soon"},
            message="Hospital directory coming soon for this city.",
        )

    # All canonical city name spellings that may appear in the hospitals table (CSV
    # imports often use a different form than the internal canonical name).
    city_variants = HOSPITAL_CITY_VARIANTS.get(city, [city])

    try:
        # Only return hospitals that are verified and active.  All hospitals
        # imported through the trusted CSV/OSM pipeline are auto-marked
        # verified+active on import, so no secondary fallback is needed.
        hospitals = (
            Hospital.query.filter(
                Hospital.city.in_(city_variants),
                Hospital.verified.is_(True),
                Hospital.is_active.is_(True),
                Hospital.review_status == "verified",
            )
            .order_by(Hospital.hospital_name.asc())
            .all()
        )

        # Try to get sync state for Mangaluru; for other cities it may not exist.
        try:
            from hospital_sync import (
                HospitalImportError,
                get_sync_state,
                serialize_sync_state,
                trigger_hospital_sync,
            )
            if city == "Mangaluru":
                trigger_hospital_sync()
            sync_state = get_sync_state()
            sync_info = serialize_sync_state(sync_state)
        except Exception:
            sync_info = {"city": city, "status": "ok"}

    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not load public hospital directory")
        return jsonify(message="Hospital directory is temporarily unavailable."), 503

    return jsonify(
        hospitals=[serialize_hospital(hospital) for hospital in hospitals],
        sync=sync_info,
    )


@app.get("/api/hospitals/<int:hospital_id>")
def public_hospital_detail(hospital_id):
    try:
        hospital = db.session.get(Hospital, hospital_id)
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not load hospital %s", hospital_id)
        return jsonify(message="Hospital directory is temporarily unavailable."), 503
    if hospital is None:
        return jsonify(message="Hospital not found."), 404
    # Only expose hospitals that are verified and active.  Deactivated hospitals
    # must not be selectable by patients even if they know the ID.
    if not hospital.verified or not hospital.is_active or hospital.review_status != "verified":
        return jsonify(message="Hospital not found."), 404
    return jsonify(serialize_hospital(hospital))


@app.post("/api/road-distance")
def public_road_distance():
    try:
        allowed, retry_after = consume_public_request_quota(request.remote_addr)
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not apply road-distance rate limit")
        return jsonify(message="Road-distance lookup is temporarily unavailable."), 503
    if not allowed:
        response = jsonify(message="Too many requests. Please try again later.")
        response.headers["Retry-After"] = str(retry_after)
        return response, 429

    data = json_body()
    try:
        hospital_id = int(data.get("hospital_id"))
        blood_bank_id = int(data.get("blood_bank_id"))
    except (TypeError, ValueError):
        return jsonify(message="Valid hospital and blood-bank IDs are required."), 400
    if hospital_id < 1 or blood_bank_id < 1:
        return jsonify(message="Valid hospital and blood-bank IDs are required."), 400

    try:
        hospital = db.session.get(Hospital, hospital_id)
        bank = db.session.get(BloodBank, blood_bank_id)
        if (
            hospital is None
            or bank is None
            or not hospital.verified
            or not hospital.is_active
            or hospital.review_status != "verified"
            or bank.status != "active"
        ):
            return jsonify(message="Hospital or blood bank was not found."), 404
        if (
            bank.inside_hospital_premises
            and bank.associated_hospital_id == hospital.hospital_id
        ):
            return jsonify(distance_km=None, inside_selected_hospital=True)
        distance_meters = calculate_road_distance(
            hospital, bank, str(bank.blood_bank_id)
        )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not calculate road distance")
        return jsonify(message="Road-distance lookup is temporarily unavailable."), 503

    return jsonify(
        distance_km=round(distance_meters / 1000, 1)
        if distance_meters is not None
        else None,
        inside_selected_hospital=False,
    )


def tracked_blood_request(request_id, identity, lock=False):
    query = BloodRequest.query.filter_by(
        request_id=request_id,
        attender_phone=identity["phone"],
        attender_email=identity["email"],
    )
    if lock:
        query = query.with_for_update()
    return query.first()


@app.post("/api/request-tracking/requests/<int:request_id>/complete")
def complete_tracked_donation(request_id):
    identity = request_tracking_identity()
    if identity is None:
        return jsonify(message="Verify your phone number to update this request."), 401
    try:
        donor_id = int(json_body().get("donor_id") or 0)
    except (TypeError, ValueError):
        return jsonify(message="Select a valid donor."), 400
    if donor_id < 1:
        return jsonify(message="Select a donor to confirm."), 400

    record = tracked_blood_request(request_id, identity, lock=True)
    if record is None:
        return jsonify(message="Blood request not found."), 404
    if record.request_status not in {"pending", "accepted"}:
        return jsonify(message="This request is not active."), 409

    match = (
        BloodRequestDonor.query.filter_by(
            request_id=record.request_id, donor_id=donor_id
        )
        .with_for_update()
        .first()
    )
    if match is None and record.accepted_donor_id == donor_id:
        donor = db.session.get(DonorDetails, donor_id)
        if donor is not None:
            match = BloodRequestDonor(
                request_id=record.request_id,
                donor_id=donor_id,
                accepted_at=record.accepted_at or datetime.utcnow(),
                response_status="accepted",
                donor=donor,
            )
            db.session.add(match)
    if (
        match is None
        or getattr(match, "response_status", "accepted") != "accepted"
        or match.completed_at is not None
    ):
        return jsonify(message="This donor has no pending completion for the request."), 409

    donor = match.donor
    completed_date = date.today()
    match.completed_at = datetime.utcnow()
    donor.last_donation_date = completed_date
    donor.eligible_status = "ineligible"
    donor.availability_status = "unavailable"
    db.session.add(
        DonationHistory(
            donor_id=donor.donor_id,
            blood_group=donor.blood_group,
            donation_date=completed_date,
            hospital_name=record.hospital_name,
        )
    )
    request_matches = BloodRequestDonor.query.filter_by(
        request_id=record.request_id
    ).with_for_update().all()
    if sum(item.completed_at is not None for item in request_matches) >= record.required_units:
        record.request_status = "completed"
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception(
            "Requester could not confirm donation for blood request %s", request_id
        )
        return jsonify(message="Could not confirm this donation."), 500
    return jsonify(
        message="Donation completion confirmed.",
        request=serialize_request(record, viewer_role="guest_requester"),
    )


@app.post("/api/request-tracking/requests/<int:request_id>/cancel")
def cancel_tracked_blood_request(request_id):
    identity = request_tracking_identity()
    if identity is None:
        return jsonify(message="Verify your phone number to cancel this request."), 401
    record = tracked_blood_request(request_id, identity, lock=True)
    if record is None:
        return jsonify(message="Blood request not found."), 404
    existing_matches = (
        BloodRequestDonor.query.filter_by(request_id=record.request_id)
        .with_for_update()
        .all()
    )
    has_accepted_history = any(
        match.response_status in {"accepted", "not_eligible"}
        or match.completed_at is not None
        for match in existing_matches
    )
    if record.request_status != "pending" or has_accepted_history:
        return jsonify(
            message="Only pending requests without an accepted donor can be cancelled."
        ), 409
    record.request_status = "cancelled"
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Failed to cancel tracked blood request %s", request_id)
        return jsonify(message="Could not cancel this blood request."), 500
    return jsonify(
        message="Blood request cancelled successfully.",
        request=serialize_request(record, viewer_role="guest_requester"),
    )


def release_reraise_donor(donor, released_request_id):
    if donor is None:
        return

    has_another_active_acceptance = BloodRequestDonor.query.filter(
        BloodRequestDonor.donor_id == donor.donor_id,
        BloodRequestDonor.request_id != released_request_id,
        BloodRequestDonor.response_status == "accepted",
        BloodRequestDonor.completed_at.is_(None),
    ).first() is not None
    if has_another_active_acceptance:
        return

    donor.eligible_status = (
        "eligible" if donor_is_eligible(donor) else "ineligible"
    )
    if donor.eligible_status == "eligible":
        donor.availability_status = "available"
    else:
        donor.availability_status = "unavailable"


@app.post("/api/request-tracking/requests/<int:request_id>/reraise")
def reraise_tracked_blood_request(request_id):
    identity = request_tracking_identity()
    if identity is None:
        return jsonify(message="Verify your phone number to raise this request again."), 401
    body = json_body()
    idempotency_key = str(body.get("idempotency_key") or "").strip()
    try:
        donor_id = int(body.get("donor_id") or 0)
    except (TypeError, ValueError):
        donor_id = 0
    if donor_id < 1:
        return jsonify(message="Select the donor to release."), 400
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", idempotency_key):
        return jsonify(message="Refresh the page and try raising the request again."), 400

    record = tracked_blood_request(request_id, identity, lock=True)
    if record is None:
        return jsonify(message="Blood request not found."), 404
    prior_submission = BloodRequestReraise.query.filter_by(
        idempotency_key=idempotency_key
    ).first()
    if prior_submission is not None:
        if prior_submission.request_id != record.request_id:
            return jsonify(message="This request could not be raised again."), 409
        return jsonify(
            message="This request was already raised again.",
            notification_count=prior_submission.notification_count,
            idempotent=True,
        )
    if record.request_status in {"completed", "cancelled"}:
        return jsonify(message="This request is no longer active."), 409

    existing_matches = BloodRequestDonor.query.filter_by(
        request_id=record.request_id
    ).with_for_update().all()
    completed_units = sum(match.completed_at is not None for match in existing_matches)
    if completed_units >= record.required_units:
        record.request_status = "completed"
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception(
                "Could not update completed request %s during re-raise",
                request_id,
            )
            return jsonify(message="Could not raise this blood request again."), 500
        return jsonify(message="All requested units are already completed."), 409

    latest_reraise = (
        BloodRequestReraise.query.filter_by(request_id=record.request_id)
        .order_by(BloodRequestReraise.created_at.desc())
        .first()
    )
    if latest_reraise is not None:
        elapsed = (datetime.utcnow() - latest_reraise.created_at).total_seconds()
        if elapsed < 15 * 60:
            retry_after = max(1, int(15 * 60 - elapsed))
            response = jsonify(
                message="Please wait before raising this request again."
            )
            response.headers["Retry-After"] = str(retry_after)
            return response, 429

    reraised = BloodRequestReraise(
        request_id=record.request_id,
        requester_user_id=None,
        idempotency_key=idempotency_key,
        notification_count=0,
    )
    db.session.add(reraised)

    selected_match = next(
        (
            match
            for match in existing_matches
            if match.donor_id == donor_id
            and match.response_status == "accepted"
            and match.completed_at is None
        ),
        None,
    )
    if selected_match is None:
        return jsonify(message="This donor has no active acceptance for the request."), 409

    selected_match.response_status = "not_donated"
    release_reraise_donor(selected_match.donor, record.request_id)

    if record.accepted_donor_id == donor_id:
        record.accepted_donor_id = None
        record.accepted_at = None
    other_accepted_match = any(
        match.donor_id != donor_id
        and match.response_status == "accepted"
        and match.completed_at is None
        for match in existing_matches
    )
    record.request_status = "accepted" if other_accepted_match else "pending"
    try:
        requester_email = getattr(record, "attender_email", None)
        notified_donors = notify_eligible_donors(
            record,
            requester_email=requester_email,
        )
        reraised.notification_count = len(notified_donors)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Failed to raise blood request %s again", request_id)
        return jsonify(message="Could not raise this blood request again."), 500

    if notified_donors:
        email_matching_donors(
            record,
            None,
            [user.user_id for _, user in notified_donors],
            requester_email=requester_email,
        )
    return jsonify(
        message="Your request has been raised again.",
        notification_count=len(notified_donors),
        request=serialize_request(record, viewer_role="guest_requester"),
    )


@app.get("/api/blood-requests/mine")
@jwt_required()
def my_requests():
    user = current_user()
    if user is None:
        return jsonify(message="User not found."), 401
    if user.account_status != "active":
        return jsonify(message="Your account is inactive."), 403
    has_donor_role = user_has_role(user, "donor")
    requested_role = request.args.get("role")
    if requested_role not in {None, "donor"}:
        return jsonify(message="Select a valid account role."), 400
    if requested_role == "donor" and not has_donor_role:
        return jsonify(message="You are not authorized to access this resource."), 403
    donor = DonorDetails.query.filter_by(user_id=user.user_id).first() if has_donor_role else None
    if (
        donor is not None
        and donor.verification_status != "accepted"
    ):
        return jsonify(message="Your donor application has not been accepted."), 403
    include_donor = has_donor_role
    viewer_role = "admin" if user.role == "admin" else "donor"
    records_by_id = {}
    if include_donor:
        if donor:
            records_by_id.update(
                (record.request_id, record)
                for record in BloodRequest.query.filter_by(
                    accepted_donor_id=donor.donor_id
                ).all()
            )
            records_by_id.update(
                (record.request_id, record)
                for record in BloodRequest.query.join(BloodRequestDonor)
                .filter(
                    BloodRequestDonor.donor_id == donor.donor_id,
                    BloodRequestDonor.response_status.in_(
                        ("accepted", "not_eligible", "not_donated")
                    ),
                )
                .all()
            )
    if user.role == "admin":
        records_by_id.update(
            (record.request_id, record) for record in BloodRequest.query.all()
        )
        viewer_role = "admin"
    elif not has_donor_role:
        return jsonify(message="You are not authorized to access these requests."), 403
    records = list(records_by_id.values())
    records.sort(key=lambda item: item.created_at, reverse=True)
    return jsonify(
        [
            serialize_request(record, viewer_role=viewer_role, viewer_user_id=user.user_id)
            for record in records
        ]
    )


@app.post("/api/blood-requests/<int:request_id>/respond")
@roles_required("donor")
def respond_to_request(request_id):
    user = current_user()
    donor = DonorDetails.query.filter_by(user_id=user.user_id).first()
    if donor is None:
        return jsonify(message="Donor profile not found."), 404
    response_status = str(json_body().get("status") or "").strip().lower()
    if response_status not in {"declined", "medically_unfit"}:
        return jsonify(message="Select a valid request response."), 400

    record = db.session.execute(
        db.select(BloodRequest)
        .where(BloodRequest.request_id == request_id)
        .with_for_update()
    ).scalar_one_or_none()
    if record is None:
        return jsonify(message="Blood request not found."), 404
    if record.request_status != "pending":
        return jsonify(message="This request is no longer available."), 409
    if record.blood_group != donor.blood_group or not same_city(record.city, donor.user.city):
        return jsonify(message="This request does not match your donor profile."), 403

    match = (
        BloodRequestDonor.query.filter_by(
            request_id=record.request_id, donor_id=donor.donor_id
        )
        .with_for_update()
        .first()
    )
    if match is None:
        return jsonify(message="This request was not sent to your donor account."), 403
    if match.response_status != "pending":
        return jsonify(message="You have already responded to this request."), 409
    match.response_status = response_status
    notification = Notification.query.filter_by(
        user_id=user.user_id,
        request_id=record.request_id,
        notification_type="blood_request",
    ).first()
    if notification is not None:
        notification.is_read = True
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception(
            "Failed to record donor response for blood request %s", request_id
        )
        return jsonify(message="Could not record your response."), 500
    return jsonify(message="Your response was recorded.", status=response_status)


@app.post("/api/blood-requests/<int:request_id>/accept")
@roles_required("donor")
def accept_request(request_id):
    user = current_user()
    donor = DonorDetails.query.filter_by(user_id=user.user_id).first()
    if donor is None:
        return jsonify(message="Donor profile not found."), 404
    if donor.availability_status != "available":
        return jsonify(message="Mark yourself available before accepting a request."), 400
    if not donor_age_is_valid(donor.age) or not donor_is_eligible(donor):
        return jsonify(message=INELIGIBLE_MESSAGE), 400

    record = db.session.execute(
        db.select(BloodRequest)
        .where(BloodRequest.request_id == request_id)
        .with_for_update()
    ).scalar_one_or_none()
    if record is None:
        return jsonify(message="Blood request not found."), 404
    if record.request_status != "pending":
        return jsonify(message="This request has already been filled or is unavailable."), 409
    if record.blood_group != donor.blood_group:
        return jsonify(message="This request does not match your blood group."), 403
    if not same_city(record.city, donor.user.city):
        return jsonify(message="This request is only available to donors in the same city."), 403

    existing_matches = (
        BloodRequestDonor.query.filter_by(request_id=record.request_id)
        .with_for_update()
        .all()
    )
    existing_match = next(
        (match for match in existing_matches if match.donor_id == donor.donor_id),
        None,
    )
    if existing_match is None:
        return jsonify(message="This request was not sent to your donor account."), 403
    if existing_match.response_status != "pending":
        return jsonify(message="You have already responded to this request."), 409

    matched_units = accepted_units_in_current_round(record, existing_matches)
    if matched_units >= record.required_units:
        return jsonify(message="This request has already been filled."), 409

    accepted_at = datetime.utcnow()
    existing_match.response_status = "accepted"
    existing_match.accepted_at = accepted_at
    if record.accepted_donor_id is None:
        record.accepted_donor_id = donor.donor_id
        record.accepted_at = accepted_at
    record.request_status = (
        "accepted" if matched_units + 1 >= record.required_units else "pending"
    )
    send_acceptance_email = (
        getattr(existing_match, "acceptance_email_sent_at", None) is None
    )
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Failed to accept blood request")
        return jsonify(message="Could not accept this blood request."), 500

    requester_notified = False
    if send_acceptance_email:
        requester_notified = email_requester_after_donor_acceptance(
            record, donor, matched_units + 1
        )
        if requester_notified:
            existing_match.acceptance_email_sent_at = datetime.utcnow()
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                app.logger.exception(
                    "Could not record acceptance email status for blood request %s",
                    request_id,
                )
    return jsonify(
        message="Request accepted successfully.",
        requester_notified=requester_notified,
        request=serialize_request(record, viewer_role="donor", viewer_user_id=user.user_id),
    )


def accepted_units_in_current_round(record, matches):
    successful_units = sum(match.completed_at is not None for match in matches)
    latest_reraise = (
        BloodRequestReraise.query.filter_by(request_id=record.request_id)
        .order_by(BloodRequestReraise.created_at.desc())
        .first()
    )
    if latest_reraise is None:
        return sum(
            match.response_status == "accepted" or match.completed_at is not None
            for match in matches
        )
    return successful_units + sum(
        match.response_status == "accepted"
        and match.completed_at is None
        and match.accepted_at is not None
        and match.accepted_at >= latest_reraise.created_at
        for match in matches
    )


@app.patch("/api/blood-requests/<int:request_id>/cancel")
@roles_required("admin")
def cancel_request(request_id):
    user = current_user()
    if user is None:
        return jsonify(message="User not found."), 401
    if user.account_status != "active":
        return jsonify(message="Your account is inactive."), 403
    record = db.session.execute(
        db.select(BloodRequest)
        .where(BloodRequest.request_id == request_id)
        .with_for_update()
    ).scalar_one_or_none()
    if record is None:
        return jsonify(message="Blood request not found."), 404
    existing_matches = (
        BloodRequestDonor.query.filter_by(request_id=record.request_id)
        .with_for_update()
        .all()
    )
    has_accepted_history = any(
        match.response_status in {"accepted", "not_eligible"}
        or match.completed_at is not None
        for match in existing_matches
    )
    if record.request_status != "pending" or has_accepted_history:
        return jsonify(
            message="A request with an accepted donor cannot be cancelled."
        ), 409
    record.request_status = "cancelled"
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Failed to cancel blood request")
        return jsonify(message="Could not cancel this blood request."), 500
    return jsonify(
        message="Request cancelled successfully.",
        request=serialize_request(record, viewer_role="admin", viewer_user_id=user.user_id),
    )


@app.patch("/api/blood-requests/<int:request_id>/complete")
@roles_required("admin")
def complete_request(request_id):
    user = current_user()
    if user is None:
        return jsonify(message="User not found."), 401
    if user.account_status != "active":
        return jsonify(message="Your account is inactive."), 403
    try:
        donor_id = int(json_body().get("donor_id") or 0)
    except (TypeError, ValueError):
        return jsonify(message="Select a valid donor."), 400
    if donor_id < 1:
        return jsonify(message="Select a donor to confirm."), 400

    record = db.session.execute(
        db.select(BloodRequest)
        .where(BloodRequest.request_id == request_id)
        .with_for_update()
    ).scalar_one_or_none()
    if record is None:
        return jsonify(message="Blood request not found."), 404
    if record.request_status not in {"pending", "accepted"}:
        return jsonify(message="This request is not active."), 409

    match = (
        BloodRequestDonor.query.filter_by(
            request_id=record.request_id, donor_id=donor_id
        )
        .with_for_update()
        .first()
    )
    if match is None and record.accepted_donor_id == donor_id:
        donor = db.session.get(DonorDetails, donor_id)
        if donor is not None:
            match = BloodRequestDonor(
                request_id=record.request_id,
                donor_id=donor_id,
                accepted_at=record.accepted_at or datetime.utcnow(),
                response_status="accepted",
                donor=donor,
            )
            db.session.add(match)
    if (
        match is None
        or getattr(match, "response_status", "accepted") != "accepted"
        or match.completed_at is not None
    ):
        return jsonify(message="This donor has no pending completion for the request."), 409

    donor = match.donor
    completed_date = date.today()
    match.completed_at = datetime.utcnow()
    donor.last_donation_date = completed_date
    donor.eligible_status = "ineligible"
    donor.availability_status = "unavailable"
    db.session.add(
        DonationHistory(
            donor_id=donor.donor_id,
            blood_group=donor.blood_group,
            donation_date=completed_date,
            hospital_name=record.hospital_name,
        )
    )
    request_matches = (
        BloodRequestDonor.query.filter_by(request_id=record.request_id)
        .with_for_update()
        .all()
    )
    successful_units = sum(
        match.completed_at is not None for match in request_matches
    )
    if successful_units >= record.required_units:
        record.request_status = "completed"
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Failed to complete blood request")
        return jsonify(message="Could not complete this blood request."), 500
    return jsonify(
        message="Donation completion confirmed.",
        request=serialize_request(
            record, viewer_role="admin", viewer_user_id=user.user_id
        ),
    )


@app.patch("/api/blood-requests/<int:request_id>/not-donated")
@roles_required("admin")
def mark_donation_not_donated(request_id):
    user = current_user()
    if user is None:
        return jsonify(message="User not found."), 401
    if user.account_status != "active":
        return jsonify(message="Your account is inactive."), 403
    try:
        donor_id = int(json_body().get("donor_id") or 0)
    except (TypeError, ValueError):
        return jsonify(message="Select a valid donor."), 400
    if donor_id < 1:
        return jsonify(message="Select a donor to update."), 400

    record = db.session.execute(
        db.select(BloodRequest)
        .where(BloodRequest.request_id == request_id)
        .with_for_update()
    ).scalar_one_or_none()
    if record is None:
        return jsonify(message="Blood request not found."), 404
    if record.request_status not in {"pending", "accepted"}:
        return jsonify(message="This request is not active."), 409

    match = (
        BloodRequestDonor.query.filter_by(
            request_id=record.request_id, donor_id=donor_id
        )
        .with_for_update()
        .first()
    )
    if match is None and record.accepted_donor_id == donor_id:
        donor = db.session.get(DonorDetails, donor_id)
        if donor is not None:
            match = BloodRequestDonor(
                request_id=record.request_id,
                donor_id=donor_id,
                accepted_at=record.accepted_at or datetime.utcnow(),
                response_status="accepted",
                donor=donor,
            )
            db.session.add(match)
    if (
        match is None
        or getattr(match, "response_status", "accepted") != "accepted"
        or match.completed_at is not None
    ):
        return jsonify(message="This donor has no pending completion for the request."), 409

    match.response_status = "not_donated"
    if record.accepted_donor_id == donor_id:
        record.accepted_donor_id = None
        record.accepted_at = None
    record.request_status = "pending"
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception(
            "Failed to mark donor %s as not donated for request %s",
            donor_id,
            request_id,
        )
        return jsonify(message="Could not update this donor's request status."), 500
    return jsonify(
        message="Donor marked as not donated. The request remains pending.",
        request=serialize_request(
            record, viewer_role="admin", viewer_user_id=user.user_id
        ),
    )


@app.get("/api/admin/stats")
@roles_required("admin")
def admin_stats():
    try:
        registered_banks = BloodBank.query.filter_by(status="active").count()
        hospital_counts = {
            district: count
            for district, count in db.session.query(
                Hospital.district, db.func.count(Hospital.hospital_id)
            )
            .group_by(Hospital.district)
            .all()
        }
        stats = {
            "total_donors": DonorDetails.query.count(),
            "total_requesters": RequesterDetails.query.count(),
            "total_requests": BloodRequest.query.count(),
            "pending_requests": BloodRequest.query.filter_by(
                request_status="pending"
            ).count(),
            "blood_banks": registered_banks,
            "total_hospitals": Hospital.query.count(),
            "active_hospitals": Hospital.query.filter_by(is_active=True).count(),
            "inactive_hospitals": Hospital.query.filter_by(is_active=False).count(),
            "hospitals_by_district": hospital_counts,
        }
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not load admin dashboard statistics")
        return jsonify(message="Dashboard statistics are temporarily unavailable."), 503
    return jsonify(
        **stats,
    )


def validated_hospital_fields(data, existing=None):
    existing = existing or {}
    name = str(data.get("hospital_name", existing.get("hospital_name", "")) or "").strip()
    district_value = data.get("district", existing.get("district", ""))
    district = canonical_hospital_district(district_value)
    if not name or len(name) > 255:
        return None, "Hospital name is required and must be 255 characters or fewer."
    if district is None:
        return None, "Select a valid hospital district."

    fields = {"hospital_name": name, "district": district}
    limits = {
        "state": 100,
        "city": 100,
        "locality": 150,
        "street": 255,
        "address": 4000,
        "phone": 30,
        "pincode": 10,
        "website": 255,
    }
    for field, limit in limits.items():
        value = data.get(field, existing.get(field))
        value = str(value or "").strip() or None
        if value is not None and len(value) > limit:
            return None, f"{field.replace('_', ' ').capitalize()} must be {limit} characters or fewer."
        fields[field] = value
    website = fields["website"]
    if website:
        try:
            parsed_website = urllib.parse.urlsplit(website)
        except ValueError:
            return None, "Website must be a valid HTTP or HTTPS URL."
        if parsed_website.scheme not in {"http", "https"} or not parsed_website.netloc:
            return None, "Website must be a valid HTTP or HTTPS URL."

    for field, limit in (("latitude", 90), ("longitude", 180)):
        value = data.get(field, existing.get(field))
        if value in (None, ""):
            fields[field] = None
            continue
        if isinstance(value, bool):
            return None, f"{field.capitalize()} must be a valid coordinate."
        try:
            coordinate = float(value)
        except (TypeError, ValueError):
            return None, f"{field.capitalize()} must be a valid coordinate."
        if not -limit <= coordinate <= limit:
            return None, f"{field.capitalize()} is outside the valid range."
        fields[field] = coordinate
    return fields, None


@app.get("/api/admin/hospitals")
@roles_required("admin")
def admin_hospitals():
    district_value = request.args.get("district", "").strip()
    district = canonical_hospital_district(district_value) if district_value else None
    if district_value and district is None:
        return jsonify(message="Select a valid district."), 400
    search = request.args.get("search", "").strip()
    if len(search) > 100:
        return jsonify(message="Search must be 100 characters or fewer."), 400
    query = Hospital.query
    if district:
        query = query.filter(Hospital.district == district)
    if search:
        query = query.filter(Hospital.hospital_name.contains(search, autoescape=True))
    try:
        records = query.order_by(Hospital.hospital_name.asc()).all()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not load admin hospital directory")
        return jsonify(message="Hospital directory is temporarily unavailable."), 503
    return jsonify(
        [serialize_hospital(hospital, include_admin_fields=True) for hospital in records]
    )


@app.get("/api/admin/hospitals/sync")
@roles_required("admin")
def admin_hospital_sync_status():
    from hospital_sync import get_sync_state, serialize_sync_state

    try:
        return jsonify(serialize_sync_state(get_sync_state()))
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not load hospital synchronization status")
        return jsonify(message="Hospital synchronization status is unavailable."), 503


@app.post("/api/admin/hospitals/sync")
@roles_required("admin")
def start_admin_hospital_sync():
    from hospital_sync import (
        HospitalImportError,
        get_sync_state,
        serialize_sync_state,
        trigger_hospital_sync,
    )

    try:
        started = trigger_hospital_sync(force=True)
        state = serialize_sync_state(get_sync_state())
    except (HospitalImportError, SQLAlchemyError):
        db.session.rollback()
        app.logger.exception("Could not start requested hospital synchronization")
        return jsonify(message="Could not start hospital synchronization."), 503
    return jsonify(
        message=(
            "OpenStreetMap synchronization started."
            if started
            else "Hospital synchronization is already running."
        ),
        started=started,
        sync=state,
    ), 202


@app.patch("/api/admin/hospitals/<int:hospital_id>")
@roles_required("admin")
def update_admin_hospital(hospital_id):
    try:
        record = db.session.get(Hospital, hospital_id)
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not load hospital %s for editing", hospital_id)
        return jsonify(message="Hospital directory is temporarily unavailable."), 503
    if record is None:
        return jsonify(message="Hospital not found."), 404
    data = json_body()
    editable_fields = {
        "hospital_name",
        "district",
        "state",
        "city",
        "locality",
        "street",
        "address",
        "phone",
        "pincode",
        "website",
        "latitude",
        "longitude",
    }
    supplied_fields = editable_fields.intersection(data)
    action = str(data.get("action") or "").strip().lower()
    if action not in {"", "activate", "deactivate"}:
        return jsonify(message="Choose a valid hospital action."), 400
    if not action and not supplied_fields:
        return jsonify(message="Provide hospital details or a review action."), 400

    fields = {}
    if supplied_fields:
        current_values = {
            field: getattr(record, field)
            for field in editable_fields
        }
        fields, error = validated_hospital_fields(data, existing=current_values)
        if error:
            return jsonify(message=error), 400
        try:
            duplicates = Hospital.query.filter_by(district=fields["district"]).all()
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Could not check for duplicate hospital records")
            return jsonify(message="Hospital directory is temporarily unavailable."), 503
        if any(
            other.hospital_id != record.hospital_id
            and normalized_hospital_text(other.hospital_name)
            == normalized_hospital_text(fields["hospital_name"])
            and normalized_hospital_text(other.address)
            == normalized_hospital_text(fields["address"])
            for other in duplicates
        ):
            return jsonify(message="A hospital with the same name and address already exists."), 409
        for field, value in fields.items():
            setattr(record, field, value)

    if action == "activate":
        # Ensure the record is marked verified when activated (safe for all
        # imported hospitals which are auto-verified on import).
        record.verified = True
        record.review_status = "verified"
        record.is_active = True
    elif action == "deactivate":
        record.is_active = False

    record.updated_at = utc_now_naive()
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Failed to update hospital %s", hospital_id)
        return jsonify(message="Could not update hospital record."), 500
    return jsonify(
        message="Hospital record updated.",
        hospital=serialize_hospital(record, include_admin_fields=True),
    )


# ---------------------------------------------------------------------------
# Embedded CSV hospital data — 80 hospitals across 4 cities.
# Source: lifelink_hospitals_80-v2.csv
# ---------------------------------------------------------------------------
_CSV_HOSPITALS = [
    # Mangalore (20)
    {"hospital_name": "A.J. Hospital & Research Centre", "city": "Mangaluru", "district": "Dakshina Kannada", "locality": "Kuntikana", "pincode": "575004", "phone": "0824 222 5533", "latitude": 12.9001, "longitude": 74.8465},
    {"hospital_name": "Father Muller Medical College Hospital", "city": "Mangaluru", "district": "Dakshina Kannada", "locality": "Kankanady", "pincode": "575002", "phone": "0824 223 8000", "latitude": 12.8648, "longitude": 74.8559},
    {"hospital_name": "KMC Hospital", "city": "Mangaluru", "district": "Dakshina Kannada", "locality": "Ambedkar Circle", "pincode": "575001", "phone": "0824 242 2271", "latitude": 12.8725, "longitude": 74.8475},
    {"hospital_name": "Indiana Hospital & Heart Institute", "city": "Mangaluru", "district": "Dakshina Kannada", "locality": "Pumpwell", "pincode": "575002", "phone": "0824 288 0880", "latitude": 12.8615, "longitude": 74.8687},
    {"hospital_name": "Unity Hospital", "city": "Mangaluru", "district": "Dakshina Kannada", "locality": "Highland / Kankanady", "pincode": "575002", "phone": "0824 424 5555", "latitude": 12.8687, "longitude": 74.8535},
    {"hospital_name": "S.C.S. Hospital", "city": "Mangaluru", "district": "Dakshina Kannada", "locality": "Balmatta", "pincode": "575002", "phone": None, "latitude": 12.8732, "longitude": 74.8548},
    {"hospital_name": "Wenlock District Hospital", "city": "Mangaluru", "district": "Dakshina Kannada", "locality": "Hampankatta", "pincode": "575001", "phone": None, "latitude": 12.8693, "longitude": 74.8434},
    {"hospital_name": "Government Lady Goschen Hospital", "city": "Mangaluru", "district": "Dakshina Kannada", "locality": "Hampankatta", "pincode": "575001", "phone": "0824 244 5611", "latitude": 12.8674, "longitude": 74.8436},
    {"hospital_name": "E.S.I.C. Hospital", "city": "Mangaluru", "district": "Dakshina Kannada", "locality": "Kadri / Shivabagh", "pincode": "575002", "phone": "0824 221 8630", "latitude": 12.8837, "longitude": 74.8596},
    {"hospital_name": "Yenepoya Medical College Hospital", "city": "Mangaluru", "district": "Dakshina Kannada", "locality": "Deralakatte", "pincode": "575018", "phone": "0824 220 6000", "latitude": 12.8124, "longitude": 74.8832},
    {"hospital_name": "K.S. Hegde Medical Academy Hospital", "city": "Mangaluru", "district": "Dakshina Kannada", "locality": "Deralakatte", "pincode": "575018", "phone": "089710 10000", "latitude": 12.8091, "longitude": 74.8924},
    {"hospital_name": "Tejasvini Hospital", "city": "Mangaluru", "district": "Dakshina Kannada", "locality": "Kadri", "pincode": "575002", "phone": None, "latitude": 12.8853, "longitude": 74.8562},
    {"hospital_name": "Highland Hospital", "city": "Mangaluru", "district": "Dakshina Kannada", "locality": "Falnir", "pincode": "575002", "phone": None, "latitude": 12.8681, "longitude": 74.8519},
    {"hospital_name": "City Hospital Research & Diagnostic Centre", "city": "Mangaluru", "district": "Dakshina Kannada", "locality": "M.G. Road", "pincode": "575003", "phone": None, "latitude": 12.8831, "longitude": 74.8469},
    {"hospital_name": "Colaco Hospital", "city": "Mangaluru", "district": "Dakshina Kannada", "locality": "Balmatta", "pincode": "575002", "phone": None, "latitude": 12.8739, "longitude": 74.8576},
    {"hospital_name": "A.J. Institute of Medical Sciences Hospital", "city": "Mangaluru", "district": "Dakshina Kannada", "locality": "Kuntikana", "pincode": "575004", "phone": "0824 222 5533", "latitude": 12.9008, "longitude": 74.8458},
    {"hospital_name": "Fr. Muller Hospital Thumbay", "city": "Mangaluru", "district": "Dakshina Kannada", "locality": "Thumbay", "pincode": "574143", "phone": None, "latitude": 12.8735, "longitude": 75.0021},
    {"hospital_name": "Kankanady Government Hospital", "city": "Mangaluru", "district": "Dakshina Kannada", "locality": "Kankanady", "pincode": "575002", "phone": None, "latitude": 12.8654, "longitude": 74.8582},
    {"hospital_name": "Global Multispeciality Hospital", "city": "Mangaluru", "district": "Dakshina Kannada", "locality": "Urwa", "pincode": "575006", "phone": "0824 656 5975", "latitude": 12.8984, "longitude": 74.8351},
    {"hospital_name": "Concetta Hospital", "city": "Mangaluru", "district": "Dakshina Kannada", "locality": "Kinnigoli", "pincode": "574150", "phone": "0824 229 5121", "latitude": 13.0815, "longitude": 74.8567},
    # Bengaluru (20)
    {"hospital_name": "Bangalore Baptist Hospital", "city": "Bengaluru", "district": "Bengaluru Urban", "locality": "Hebbal", "pincode": "560024", "phone": "080 2333 0323", "latitude": 13.0359, "longitude": 77.5897},
    {"hospital_name": "Bowring and Lady Curzon Hospital", "city": "Bengaluru", "district": "Bengaluru Urban", "locality": "Shivajinagar", "pincode": "560001", "phone": "080 2559 1362", "latitude": 12.9818, "longitude": 77.6039},
    {"hospital_name": "Victoria Hospital", "city": "Bengaluru", "district": "Bengaluru Urban", "locality": "Fort / City Market", "pincode": "560002", "phone": "080 2670 1150", "latitude": 12.9634, "longitude": 77.5737},
    {"hospital_name": "Jayadeva Institute of Cardiovascular Sciences", "city": "Bengaluru", "district": "Bengaluru Urban", "locality": "Jayanagar 9th Block", "pincode": "560069", "phone": "080 2653 4600", "latitude": 12.9182, "longitude": 77.5991},
    {"hospital_name": "Kidwai Memorial Institute of Oncology", "city": "Bengaluru", "district": "Bengaluru Urban", "locality": "Hombegowda Nagar", "pincode": "560029", "phone": "080 2609 4000", "latitude": 12.9372, "longitude": 77.5973},
    {"hospital_name": "St. John's Medical College Hospital", "city": "Bengaluru", "district": "Bengaluru Urban", "locality": "Koramangala", "pincode": "560034", "phone": "080 2553 0724", "latitude": 12.9293, "longitude": 77.6206},
    {"hospital_name": "Ramaiah Memorial Hospital", "city": "Bengaluru", "district": "Bengaluru Urban", "locality": "MSR Nagar", "pincode": "560054", "phone": "080 2360 8888", "latitude": 13.0285, "longitude": 77.5694},
    {"hospital_name": "Sagar Hospitals", "city": "Bengaluru", "district": "Bengaluru Urban", "locality": "Jayanagar", "pincode": "560041", "phone": "080 4288 8888", "latitude": 12.9279, "longitude": 77.5936},
    {"hospital_name": "Manipal Hospital Old Airport Road", "city": "Bengaluru", "district": "Bengaluru Urban", "locality": "Kodihalli", "pincode": "560017", "phone": "1800 102 4647", "latitude": 12.9584, "longitude": 77.6488},
    {"hospital_name": "Narayana Health City", "city": "Bengaluru", "district": "Bengaluru Urban", "locality": "Bommasandra", "pincode": "560099", "phone": "1860 208 0208", "latitude": 12.8058, "longitude": 77.6946},
    {"hospital_name": "NIMHANS", "city": "Bengaluru", "district": "Bengaluru Urban", "locality": "Hosur Road", "pincode": "560029", "phone": "080 2699 5000", "latitude": 12.9432, "longitude": 77.5968},
    {"hospital_name": "St. Philomena's Hospital", "city": "Bengaluru", "district": "Bengaluru Urban", "locality": "Vivek Nagar", "pincode": "560047", "phone": "080 4016 4433", "latitude": 12.9576, "longitude": 77.6146},
    {"hospital_name": "Mallige Medical Centre", "city": "Bengaluru", "district": "Bengaluru Urban", "locality": "Crescent Road", "pincode": "560001", "phone": "080 2220 3333", "latitude": 12.9845, "longitude": 77.5826},
    {"hospital_name": "Mallya Hospital", "city": "Bengaluru", "district": "Bengaluru Urban", "locality": "Vittal Mallya Road", "pincode": "560001", "phone": "080 2227 7979", "latitude": 12.9718, "longitude": 77.5962},
    {"hospital_name": "ESI Hospital Rajajinagar", "city": "Bengaluru", "district": "Bengaluru Urban", "locality": "Rajajinagar", "pincode": "560010", "phone": "080 2332 4112", "latitude": 12.9964, "longitude": 77.5543},
    {"hospital_name": "K.C. General Hospital", "city": "Bengaluru", "district": "Bengaluru Urban", "locality": "Malleswaram", "pincode": "560003", "phone": None, "latitude": 12.9961, "longitude": 77.5714},
    {"hospital_name": "Vanivilas Women and Children Hospital", "city": "Bengaluru", "district": "Bengaluru Urban", "locality": "Fort", "pincode": "560002", "phone": "080 2670 5206", "latitude": 12.9625, "longitude": 77.5748},
    {"hospital_name": "Rajiv Gandhi Institute of Chest Diseases", "city": "Bengaluru", "district": "Bengaluru Urban", "locality": "Hombegowda Nagar", "pincode": "560029", "phone": None, "latitude": 12.9365, "longitude": 77.5955},
    {"hospital_name": "Sakra World Hospital", "city": "Bengaluru", "district": "Bengaluru Urban", "locality": "Bellandur", "pincode": "560103", "phone": "080 4969 4969", "latitude": 12.9261, "longitude": 77.6845},
    {"hospital_name": "Aster CMI Hospital", "city": "Bengaluru", "district": "Bengaluru Urban", "locality": "Hebbal", "pincode": "560092", "phone": "080 4342 0100", "latitude": 13.0543, "longitude": 77.5917},
    # Mysore (20)
    {"hospital_name": "Apollo BGS Hospitals", "city": "Mysuru", "district": "Mysuru", "locality": "Kuvempunagar", "pincode": "570023", "phone": "0821 256 8888", "latitude": 12.2959, "longitude": 76.6258},
    {"hospital_name": "Narayana Multispeciality Hospital", "city": "Mysuru", "district": "Mysuru", "locality": "Devanur", "pincode": "570019", "phone": "080 6750 6913", "latitude": 12.3422, "longitude": 76.6784},
    {"hospital_name": "Manipal Hospital Mysore", "city": "Mysuru", "district": "Mysuru", "locality": "Bannimantap", "pincode": "570015", "phone": "1800 102 4647", "latitude": 12.3401, "longitude": 76.6562},
    {"hospital_name": "JSS Hospital", "city": "Mysuru", "district": "Mysuru", "locality": "M.G. Road / Agrahara", "pincode": "570004", "phone": "0821 233 5555", "latitude": 12.2974, "longitude": 76.6548},
    {"hospital_name": "K.R. Hospital", "city": "Mysuru", "district": "Mysuru", "locality": "Irwin Road", "pincode": "570001", "phone": "0821 252 0512", "latitude": 12.3137, "longitude": 76.6517},
    {"hospital_name": "CSI Holdsworth Memorial Hospital", "city": "Mysuru", "district": "Mysuru", "locality": "Mandi Mohalla", "pincode": "570001", "phone": None, "latitude": 12.3204, "longitude": 76.6534},
    {"hospital_name": "DRM Multispeciality Hospital", "city": "Mysuru", "district": "Mysuru", "locality": "V.V. Mohalla", "pincode": "570002", "phone": "0821 400 1000", "latitude": 12.3228, "longitude": 76.6311},
    {"hospital_name": "Sigma Hospital", "city": "Mysuru", "district": "Mysuru", "locality": "Saraswathipuram", "pincode": "570009", "phone": "0821 426 6661", "latitude": 12.3018, "longitude": 76.6345},
    {"hospital_name": "Cauvery Heart and Multispeciality Hospital", "city": "Mysuru", "district": "Mysuru", "locality": "Siddhartha Layout", "pincode": "570011", "phone": "0821 254 4444", "latitude": 12.2996, "longitude": 76.6805},
    {"hospital_name": "Nethradhama Super Speciality Eye Hospital", "city": "Mysuru", "district": "Mysuru", "locality": "Chamarajapuram", "pincode": "570005", "phone": "080 2663 3770", "latitude": 12.3039, "longitude": 76.6416},
    {"hospital_name": "Vikram Hospital", "city": "Mysuru", "district": "Mysuru", "locality": "V.V. Mohalla", "pincode": "570002", "phone": "0821 242 8000", "latitude": 12.3264, "longitude": 76.6352},
    {"hospital_name": "Bhanavi Hospital", "city": "Mysuru", "district": "Mysuru", "locality": "Kuvempunagar", "pincode": "570023", "phone": None, "latitude": 12.2917, "longitude": 76.6285},
    {"hospital_name": "Brindavan Hospital", "city": "Mysuru", "district": "Mysuru", "locality": "Jayalakshmipuram", "pincode": "570012", "phone": None, "latitude": 12.3211, "longitude": 76.6254},
    {"hospital_name": "Shubhodaya Hospital", "city": "Mysuru", "district": "Mysuru", "locality": "Teachers Layout", "pincode": "570011", "phone": None, "latitude": 12.2971, "longitude": 76.6852},
    {"hospital_name": "Secure Hospitals", "city": "Mysuru", "district": "Mysuru", "locality": "Lakshmipuram", "pincode": "570004", "phone": None, "latitude": 12.3015, "longitude": 76.6462},
    {"hospital_name": "Annapoorna Orthopaedic and Speciality Hospital", "city": "Mysuru", "district": "Mysuru", "locality": "Lakshmipuram", "pincode": "570004", "phone": None, "latitude": 12.3017, "longitude": 76.6465},
    {"hospital_name": "Manasa Orthopaedic Hospital", "city": "Mysuru", "district": "Mysuru", "locality": "Bogadi", "pincode": "570009", "phone": None, "latitude": 12.3029, "longitude": 76.6124},
    {"hospital_name": "Nagarajegowda Memorial Hospital", "city": "Mysuru", "district": "Mysuru", "locality": "Hootagalli", "pincode": "570018", "phone": "0821 428 0777", "latitude": 12.3486, "longitude": 76.5829},
    {"hospital_name": "Nethra Eye Hospital", "city": "Mysuru", "district": "Mysuru", "locality": "Saraswathipuram", "pincode": "570009", "phone": None, "latitude": 12.3005, "longitude": 76.6331},
    {"hospital_name": "Government Maternity Hospital", "city": "Mysuru", "district": "Mysuru", "locality": "Jayanagar", "pincode": "570014", "phone": None, "latitude": 12.2882, "longitude": 76.6468},
    # Udupi (20)
    {"hospital_name": "Adarsha Hospital", "city": "Udupi", "district": "Udupi", "locality": "Brahmagiri", "pincode": "576101", "phone": "0820 253 5289", "latitude": 13.3377, "longitude": 74.7429},
    {"hospital_name": "Kasturba Hospital", "city": "Udupi", "district": "Udupi", "locality": "Manipal", "pincode": "576104", "phone": "0820 257 1201", "latitude": 13.3536, "longitude": 74.7897},
    {"hospital_name": "Dr. T.M.A. Pai Hospital", "city": "Udupi", "district": "Udupi", "locality": "Kunjibettu", "pincode": "576102", "phone": "0820 252 1201", "latitude": 13.3418, "longitude": 74.7568},
    {"hospital_name": "C.S.I. Lombard Memorial Hospital", "city": "Udupi", "district": "Udupi", "locality": "Udupi", "pincode": "576101", "phone": "0820 252 0384", "latitude": 13.3441, "longitude": 74.7453},
    {"hospital_name": "Dr. A.V. Baliga Memorial Hospital", "city": "Udupi", "district": "Udupi", "locality": "Doddanagudde", "pincode": "576102", "phone": "0820 253 5299", "latitude": 13.3512, "longitude": 74.7584},
    {"hospital_name": "District Hospital Udupi", "city": "Udupi", "district": "Udupi", "locality": "Ajjarkad", "pincode": "576101", "phone": None, "latitude": 13.3342, "longitude": 74.7424},
    {"hospital_name": "Government Women and Children Hospital", "city": "Udupi", "district": "Udupi", "locality": "Ajjarkad", "pincode": "576101", "phone": None, "latitude": 13.3338, "longitude": 74.7419},
    {"hospital_name": "Prasad Nethralaya", "city": "Udupi", "district": "Udupi", "locality": "A.J. Alse Road", "pincode": "576101", "phone": "9481423095", "latitude": 13.3396, "longitude": 74.7478},
    {"hospital_name": "City Hospital", "city": "Udupi", "district": "Udupi", "locality": "Udupi", "pincode": "576101", "phone": None, "latitude": 13.3389, "longitude": 74.7469},
    {"hospital_name": "Gandhi Hospital", "city": "Udupi", "district": "Udupi", "locality": "Udupi", "pincode": "576101", "phone": None, "latitude": 13.3392, "longitude": 74.7461},
    {"hospital_name": "Mitra Hospital", "city": "Udupi", "district": "Udupi", "locality": "Udupi", "pincode": "576101", "phone": None, "latitude": 13.3435, "longitude": 74.7518},
    {"hospital_name": "Lalith Hospital", "city": "Udupi", "district": "Udupi", "locality": "Udupi", "pincode": "576101", "phone": None, "latitude": 13.3385, "longitude": 74.7455},
    {"hospital_name": "Mahesh Hospital", "city": "Udupi", "district": "Udupi", "locality": "Udupi", "pincode": "576103", "phone": None, "latitude": 13.4331, "longitude": 74.7458},
    {"hospital_name": "Sunag Ortho Health Care", "city": "Udupi", "district": "Udupi", "locality": "Maruthi Veethika", "pincode": "576103", "phone": "0820 252 5259", "latitude": 13.3398, "longitude": 74.7466},
    {"hospital_name": "Anugraha Medical Centre", "city": "Udupi", "district": "Udupi", "locality": "Kunjibettu", "pincode": "576102", "phone": "0820 252 4081", "latitude": 13.3426, "longitude": 74.7601},
    {"hospital_name": "Shirdi Sai Baba Cancer Hospital and Research Centre", "city": "Udupi", "district": "Udupi", "locality": "Manipal", "pincode": "576104", "phone": None, "latitude": 13.3529, "longitude": 74.7889},
    {"hospital_name": "Manipal Hospital", "city": "Udupi", "district": "Udupi", "locality": "Saralebettu", "pincode": "576104", "phone": "093600 95923", "latitude": 13.3582, "longitude": 74.7934},
    {"hospital_name": "Dr. TMA Pai Rotary Hospital", "city": "Udupi", "district": "Udupi", "locality": "Karkala", "pincode": "574104", "phone": None, "latitude": 13.2144, "longitude": 74.9968},
    {"hospital_name": "Spandana Maternity and General Hospital", "city": "Udupi", "district": "Udupi", "locality": "Mangalore Road, Karkala", "pincode": "574104", "phone": "8861103944", "latitude": 13.2112, "longitude": 74.9951},
    {"hospital_name": "Surgeons Hospital", "city": "Udupi", "district": "Udupi", "locality": "Koteshwar", "pincode": "576222", "phone": "9535321487", "latitude": 13.5934, "longitude": 74.6968},
]


@app.post("/api/admin/hospitals/import-csv")
@roles_required("admin")
def admin_import_csv_hospitals():
    """Import the embedded CSV hospitals (80 records across 4 cities) into the database.

    Query params:
        refresh=true  — update phone/pincode/coordinates on existing CSV records too.

    Returns a summary of inserted / updated / skipped counts per city.
    """
    refresh = request.args.get("refresh", "").lower() in {"1", "true", "yes"}
    source = "csv_lifelink"

    def _normalized(value):
        return " ".join(str(value or "").casefold().split())

    cities = list({r["city"] for r in _CSV_HOSPITALS})
    try:
        existing_records = Hospital.query.filter(
            Hospital.city.in_(cities)
        ).all()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not load existing hospitals for CSV import")
        return jsonify(message="Hospital directory is temporarily unavailable."), 503

    # Index CSV-sourced records by (city, normalized name).
    existing_by_key = {
        (rec.city, _normalized(rec.hospital_name)): rec
        for rec in existing_records
        if rec.source == source
    }

    synced_at = utc_now_naive()
    summary = {"inserted": 0, "updated": 0, "skipped": 0, "total": len(_CSV_HOSPITALS)}
    pending_additions = []

    for incoming in _CSV_HOSPITALS:
        key = (incoming["city"], _normalized(incoming["hospital_name"]))
        existing = existing_by_key.get(key)

        if existing is not None:
            if refresh:
                existing.locality = incoming.get("locality")
                existing.phone = incoming.get("phone")
                existing.pincode = incoming.get("pincode")
                existing.latitude = incoming.get("latitude")
                existing.longitude = incoming.get("longitude")
                existing.verified = True
                existing.is_active = True
                existing.review_status = "verified"
                existing.last_synced_at = synced_at
                summary["updated"] += 1
            else:
                summary["skipped"] += 1
            continue

        pending_additions.append(
            Hospital(
                hospital_name=incoming["hospital_name"],
                district=incoming["district"],
                state="Karnataka",
                city=incoming["city"],
                locality=incoming.get("locality"),
                street=None,
                address=None,
                phone=incoming.get("phone"),
                pincode=incoming.get("pincode"),
                website=None,
                latitude=incoming.get("latitude"),
                longitude=incoming.get("longitude"),
                osm_id=None,
                osm_type=None,
                source=source,
                verified=True,
                is_active=True,
                review_status="verified",
                last_synced_at=synced_at,
            )
        )
        summary["inserted"] += 1

    try:
        db.session.add_all(pending_additions)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Failed to save CSV hospital records")
        return jsonify(message="Could not save hospital records."), 500

    return jsonify(message="CSV hospital import complete.", summary=summary)


@app.post("/api/admin/blood-requests/backfill-donor-matches")
@roles_required("admin")
def admin_backfill_donor_matches():
    """Back-fill missing BloodRequestDonor rows for pending requests.

    When a donor received a notification email but no BloodRequestDonor row
    was created (due to a city-name mismatch bug that has since been fixed),
    this endpoint creates the missing rows so the request appears on the
    donor dashboard.
    """
    now = datetime.utcnow()
    inserted = 0
    skipped = 0
    try:
        pending_requests = BloodRequest.query.filter_by(
            request_status="pending"
        ).all()

        for record in pending_requests:
            requester_email = getattr(record, "attender_email", None)
            eligible = eligible_donors_for_request(
                record,
                requester_email=requester_email,
            )
            existing_matches = BloodRequestDonor.query.filter_by(
                request_id=record.request_id
            ).all()
            existing_donor_ids = {m.donor_id for m in existing_matches}
            message = (
                f"A {record.blood_group} blood request at {record.hospital_name} in "
                f"{record.city} is required by "
                f"{record.required_by.isoformat() if record.required_by else 'not specified'}."
            )
            for donor, user in eligible:
                if donor.donor_id in existing_donor_ids:
                    skipped += 1
                    continue
                match = BloodRequestDonor(
                    request_id=record.request_id,
                    donor_id=donor.donor_id,
                    accepted_at=now,
                    response_status="pending",
                    notified_at=now,
                )
                db.session.add(match)
                # Ensure a notification row exists too.
                notification = Notification.query.filter_by(
                    user_id=user.user_id,
                    request_id=record.request_id,
                    notification_type="blood_request",
                ).first()
                if notification is None:
                    db.session.add(Notification(
                        user_id=user.user_id,
                        request_id=record.request_id,
                        message=message,
                        notification_type="blood_request",
                    ))
                inserted += 1

        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Failed to backfill donor match rows")
        return jsonify(message="Could not backfill donor matches."), 500

    return jsonify(
        message="Backfill complete.",
        inserted=inserted,
        skipped=skipped,
    )


@app.get("/api/medical-officer/stats")
@roles_required("medical_officer")
def medical_officer_stats():
    return jsonify(
        total_applications=DonorDetails.query.count(),
        pending_applications=DonorDetails.query.filter_by(
            verification_status="pending"
        ).count(),
        accepted_applications=DonorDetails.query.filter_by(
            verification_status="accepted"
        ).count(),
        rejected_applications=DonorDetails.query.filter_by(
            verification_status="rejected"
        ).count(),
        defective_applications=DonorDetails.query.filter_by(
            verification_status="defective"
        ).count(),
    )


def serialize_donor_application(donor, include_details=True):
    user = donor.user
    application = {
        "id": donor.donor_id,
        "name": user.full_name,
        "email": user.email,
        "phone": user.phone_number,
        "blood_group": donor.blood_group,
        "submitted_at": donor.application_submitted_at.isoformat()
        if donor.application_submitted_at
        else None,
        "status": donor.verification_status,
        "remarks": donor.verification_remarks or "",
    }
    if include_details:
        application.update(
            gender=user.gender,
            address=user.address or "",
            city=user.city or "",
            age=donor.age,
            date_of_birth=donor.date_of_birth.isoformat() if donor.date_of_birth else None,
            last_donation=donor.last_donation_date.isoformat()
            if donor.last_donation_date
            else None,
            available=donor.availability_status == "available",
            health_questionnaire=donor.health_questionnaire or {},
            identity_document_type=donor.identity_document_type or "",
            consent_version=donor.donor_consent_version or "",
            consent_at=donor.donor_consent_at.isoformat() + "Z"
            if donor.donor_consent_at
            else None,
            has_identity_document=bool(donor.identity_document_path),
            has_medical_certificate=bool(donor.medical_certificate_path),
            has_donation_certificate=bool(donor.donation_certificate_path),
        )
    return application


@app.get("/api/medical-officer/applications")
@roles_required("medical_officer")
def medical_officer_applications():
    status = request.args.get("status", "").strip().lower()
    if status and status not in {"pending", "accepted", "rejected", "defective"}:
        return jsonify(message="Select a valid application status."), 400
    query = DonorDetails.query.join(User).order_by(
        DonorDetails.application_submitted_at.desc()
    )
    if status:
        query = query.filter(DonorDetails.verification_status == status)
    return jsonify(
        [serialize_donor_application(donor, include_details=False) for donor in query.all()]
    )


@app.get("/api/medical-officer/applications/<int:donor_id>")
@roles_required("medical_officer")
def medical_officer_application(donor_id):
    donor = db.session.get(DonorDetails, donor_id)
    if donor is None:
        return jsonify(message="Donor application not found."), 404
    return jsonify(serialize_donor_application(donor))


@app.patch("/api/medical-officer/applications/<int:donor_id>/status")
@roles_required("medical_officer")
def update_donor_application_status(donor_id):
    donor = db.session.execute(
        db.select(DonorDetails)
        .where(DonorDetails.donor_id == donor_id)
        .with_for_update()
    ).scalar_one_or_none()
    if donor is None:
        return jsonify(message="Donor application not found."), 404
    data = json_body()
    status = str(data.get("status") or "").strip().lower()
    remarks = str(data.get("remarks") or "").strip()
    if status not in {"accepted", "rejected", "defective"}:
        return jsonify(message="Select accept, reject, or mark as defective."), 400
    if status in {"rejected", "defective"} and not remarks:
        return jsonify(message="Remarks are required for rejected or defective applications."), 400
    if len(remarks) > 2000:
        return jsonify(message="Remarks must be 2000 characters or fewer."), 400
    if donor.verification_status != "pending":
        return jsonify(message="Only pending applications can be reviewed."), 409

    donor.verification_status = status
    donor.verification_remarks = remarks or None
    if status != "accepted":
        donor.availability_status = "unavailable"
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Failed to update donor application %s", donor_id)
        return jsonify(message="Could not update donor application status."), 500
    return jsonify(
        message="Donor application status updated.",
        status=donor.verification_status,
        remarks=donor.verification_remarks or "",
    )


@app.get("/api/medical-officer/applications/<int:donor_id>/documents/<document_type>")
@roles_required("medical_officer")
def medical_officer_application_document(donor_id, document_type):
    field_by_type = {
        "identity": ("identity_document_path", "identity_document"),
        "medical-certificate": ("medical_certificate_path", "medical_certificate"),
        "donation-certificate": ("donation_certificate_path", "donation_certificate"),
    }
    document = field_by_type.get(document_type)
    if document is None:
        return jsonify(message="Document not found."), 404
    field, bucket_key = document
    donor = db.session.get(DonorDetails, donor_id)
    if donor is None:
        return jsonify(message="Donor application not found."), 404
    filename = getattr(donor, field)
    if not filename:
        return jsonify(message="Document not found."), 404
    storage_reference = parse_supabase_storage_reference(filename)
    if str(filename).startswith("supabase://"):
        expected_bucket = SUPABASE_DOCUMENT_BUCKETS[bucket_key]
        if not storage_reference or storage_reference[0] != expected_bucket:
            return jsonify(message="Document not found."), 404
        storage_bucket, object_name = storage_reference
        try:
            document_content = supabase_storage_request(
                "GET", storage_bucket, object_name
            )
        except FileNotFoundError:
            return jsonify(message="Document not found."), 404
        except OSError:
            app.logger.exception(
                "Failed to retrieve Supabase Storage document for donor %s", donor_id
            )
            return jsonify(message="Could not retrieve the document."), 502
        document_source = BytesIO(document_content)
        filename = object_name
    else:
        if not re.fullmatch(r"[a-f0-9]{48}\.(?:pdf|jpg|jpeg|png)", filename):
            return jsonify(message="Document not found."), 404
        path = os.path.realpath(os.path.join(PRIVATE_UPLOAD_DIR, filename))
        if os.path.commonpath(
            (os.path.realpath(PRIVATE_UPLOAD_DIR), path)
        ) != os.path.realpath(PRIVATE_UPLOAD_DIR) or not os.path.isfile(path):
            return jsonify(message="Document not found."), 404
        document_source = path

    _, mimetype = ALLOWED_DOCUMENTS[os.path.splitext(filename)[1].lower()]
    response = send_file(
        document_source,
        mimetype=mimetype,
        as_attachment=False,
        download_name=f"{document_type}.{os.path.splitext(filename)[1].lower().lstrip('.')}",
        conditional=False,
        max_age=0,
    )
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get("/api/admin/donors")
@roles_required("admin")
def admin_donors():
    donors = (
        DonorDetails.query.filter_by(verification_status="accepted")
        .order_by(DonorDetails.created_at.desc())
        .all()
    )
    return jsonify(
        [
            {
                "id": donor.donor_id,
                "name": donor.user.full_name,
                "blood_group": donor.blood_group,
                "city": donor.user.city or "",
                "available": donor.availability_status == "available",
                "total_donations": DonationHistory.query.filter_by(
                    donor_id=donor.donor_id
                ).count(),
            }
            for donor in donors
        ]
    )


@app.get("/api/admin/requesters")
@roles_required("admin")
def admin_requesters():
    requesters = (
        RequesterDetails.query.join(User)
        .order_by(RequesterDetails.created_at.desc())
        .all()
    )
    return jsonify(
        [
            {
                "id": requester.requester_id,
                "name": requester.user.full_name,
                "email": requester.user.email,
                "phone": requester.user.phone_number,
                "city": requester.user.city or "",
                "created": (
                    requester.created_at.date().isoformat()
                    if requester.created_at
                    else None
                ),
            }
            for requester in requesters
        ]
    )


@app.get("/api/admin/blood-requests")
@roles_required("admin")
def admin_requests():
    records = BloodRequest.query.order_by(BloodRequest.created_at.desc()).all()
    return jsonify([serialize_request(record, viewer_role="admin") for record in records])


def bank_stock_query():
    query = (
        BloodBankStock.query.join(BloodBank)
        .filter(BloodBank.status == "active")
    )
    city = request.args.get("city", "").strip()
    blood_group = request.args.get("blood_group", "").strip().upper()
    if city:
        query = query.filter(BloodBank.city.ilike(city))
    if blood_group:
        query = query.filter(BloodBankStock.blood_group == blood_group)
    return query.order_by(BloodBank.city, BloodBank.blood_bank_name, BloodBankStock.blood_group)


def valid_coordinate_pair(latitude, longitude):
    if isinstance(latitude, bool) or isinstance(longitude, bool):
        return None
    try:
        latitude = float(latitude)
        longitude = float(longitude)
    except (TypeError, ValueError):
        return None
    if (
        not math.isfinite(latitude)
        or not math.isfinite(longitude)
        or not -90 <= latitude <= 90
        or not -180 <= longitude <= 180
    ):
        return None
    return round(latitude, 7), round(longitude, 7)


def location_geocode_query(location):
    if isinstance(location, dict):
        values = (
            location.get("name"),
            location.get("address"),
            location.get("city"),
            location.get("pincode"),
        )
    else:
        values = (
            getattr(location, "hospital_name", None)
            or getattr(location, "blood_bank_name", None),
            getattr(location, "address", None),
            getattr(location, "locality", None),
            getattr(location, "city", None),
            getattr(location, "district", None),
            getattr(location, "state", None),
            getattr(location, "pincode", None),
        )
    return ", ".join(dict.fromkeys(str(value).strip() for value in values if value))


def osm_geocode(query):
    global _last_osm_geocode_at
    query_hash = hashlib.sha256(query.casefold().encode("utf-8")).hexdigest()
    now = utc_now_naive()
    cached = OSMGeocodeCache.query.filter_by(query_hash=query_hash).first()
    if cached is not None and cached.expires_at > now:
        return valid_coordinate_pair(cached.latitude, cached.longitude)

    url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode(
        {"q": query, "format": "jsonv2", "limit": 1}
    )
    user_agent = os.getenv(
        "OSM_GEOCODER_USER_AGENT", "BloodBridge/1.0 (hospital blood-bank distance)"
    ).strip()
    request_object = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": user_agent},
        method="GET",
    )
    try:
        with _osm_geocode_lock:
            wait_seconds = 1.0 - (time.monotonic() - _last_osm_geocode_at)
            if wait_seconds > 0:
                time.sleep(wait_seconds)
            _last_osm_geocode_at = time.monotonic()
            with urllib.request.urlopen(request_object, timeout=8) as response:
                results = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        app.logger.warning("OpenStreetMap geocoding returned HTTP %s", error.code)
        results = []
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        app.logger.warning("OpenStreetMap geocoding failed: %s", error)
        results = []
    except (UnicodeDecodeError, json.JSONDecodeError):
        app.logger.warning("OpenStreetMap geocoding returned invalid JSON.")
        results = []

    coordinates = None
    if isinstance(results, list) and results:
        result = results[0]
        if isinstance(result, dict):
            coordinates = valid_coordinate_pair(result.get("lat"), result.get("lon"))

    if cached is None:
        cached = OSMGeocodeCache(query_hash=query_hash)
        db.session.add(cached)
    cached.latitude = coordinates[0] if coordinates else None
    cached.longitude = coordinates[1] if coordinates else None
    cached.checked_at = now
    cached.expires_at = now + timedelta(
        days=OSM_GEOCODE_CACHE_DAYS if coordinates else 1
    )
    db.session.flush()
    return coordinates


def ensure_location_coordinates(location):
    coordinates = valid_coordinate_pair(
        getattr(location, "latitude", None)
        if not isinstance(location, dict)
        else location.get("latitude"),
        getattr(location, "longitude", None)
        if not isinstance(location, dict)
        else location.get("longitude"),
    )
    if coordinates:
        return coordinates

    query = location_geocode_query(location)
    if not query:
        return None
    coordinates = osm_geocode(query)
    if coordinates:
        if isinstance(location, dict):
            location["latitude"], location["longitude"] = coordinates
        else:
            location.latitude, location.longitude = coordinates
            db.session.flush()
    return coordinates


def google_route_distance_meters(origin, destination):
    api_key = os.getenv("GOOGLE_MAPS_API_KEY", "").strip()
    if not api_key:
        app.logger.warning("GOOGLE_MAPS_API_KEY is not configured.")
        return None

    payload = {
        "origin": {
            "location": {
                "latLng": {"latitude": origin[0], "longitude": origin[1]}
            }
        },
        "destination": {
            "location": {
                "latLng": {
                    "latitude": destination[0],
                    "longitude": destination[1],
                }
            }
        },
        "travelMode": "DRIVE",
    }
    route_request = urllib.request.Request(
        GOOGLE_ROUTES_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-Goog-Api-Key": api_key,
            "X-Goog-FieldMask": "routes.distanceMeters",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(route_request, timeout=10) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        app.logger.warning("Google Routes API returned HTTP %s", error.code)
        return None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        app.logger.warning("Google Routes API request failed: %s", error)
        return None
    except (UnicodeDecodeError, json.JSONDecodeError):
        app.logger.warning("Google Routes API returned invalid JSON.")
        return None

    routes = result.get("routes") if isinstance(result, dict) else None
    if (
        not isinstance(routes, list)
        or not routes
        or not isinstance(routes[0], dict)
    ):
        app.logger.warning("Google Routes API returned no usable route.")
        return None
    distance_meters = routes[0].get("distanceMeters")
    if isinstance(distance_meters, bool) or not isinstance(distance_meters, int):
        app.logger.warning("Google Routes API returned an invalid road distance.")
        return None
    return distance_meters if distance_meters >= 0 else None


def calculate_road_distance(hospital, bank, bank_key):
    origin = valid_coordinate_pair(
        getattr(hospital, "latitude", None), getattr(hospital, "longitude", None)
    )
    bank_latitude = (
        bank.get("latitude")
        if isinstance(bank, dict)
        else getattr(bank, "latitude", None)
    )
    bank_longitude = (
        bank.get("longitude")
        if isinstance(bank, dict)
        else getattr(bank, "longitude", None)
    )
    destination = valid_coordinate_pair(
        bank_latitude,
        bank_longitude,
    )
    if not os.getenv("GOOGLE_MAPS_API_KEY", "").strip() and (
        origin is None or destination is None
    ):
        app.logger.warning("GOOGLE_MAPS_API_KEY is not configured.")
        return None
    if origin is None:
        origin = ensure_location_coordinates(hospital)
    if destination is None:
        destination = ensure_location_coordinates(bank)
    if origin is None or destination is None:
        app.logger.warning(
            "Road distance unavailable: coordinates could not be resolved "
            "(hospital_id=%s, bank=%s, hospital_coordinates=%s, "
            "bank_coordinates=%s).",
            getattr(hospital, "hospital_id", None),
            bank_key,
            "available" if origin is not None else "missing",
            "available" if destination is not None else "missing",
        )
        return None

    now = utc_now_naive()
    cache = RoadDistanceCache.query.filter_by(
        hospital_id=hospital.hospital_id,
        bank_key=bank_key,
    ).first()
    if (
        cache is not None
        and valid_coordinate_pair(cache.origin_latitude, cache.origin_longitude) == origin
        and valid_coordinate_pair(
            cache.destination_latitude, cache.destination_longitude
        )
        == destination
        and cache.expires_at > now
    ):
        return cache.distance_meters

    distance_meters = google_route_distance_meters(origin, destination)
    if distance_meters is None:
        return None
    if cache is None:
        cache = RoadDistanceCache(
            hospital_id=hospital.hospital_id,
            bank_key=bank_key,
        )
        db.session.add(cache)
    cache.origin_latitude = origin[0]
    cache.origin_longitude = origin[1]
    cache.destination_latitude = destination[0]
    cache.destination_longitude = destination[1]
    cache.distance_meters = distance_meters
    cache.cached_at = now
    cache.expires_at = now + timedelta(days=GOOGLE_DISTANCE_CACHE_DAYS)
    db.session.flush()
    return distance_meters


def rank_blood_bank_candidates(candidates, hospital):
    ranked = []
    hospital_id = hospital.hospital_id if hospital is not None else None
    if candidates and hospital_id is None:
        app.logger.warning(
            "Road distance unavailable: no hospital directory ID was selected."
        )
    for candidate in candidates:
        bank = dict(candidate)
        associated_id = bank.get("associated_hospital_id")
        try:
            associated_id = int(associated_id) if associated_id is not None else None
        except (TypeError, ValueError):
            associated_id = None
        is_kmc_association = (
            hospital is not None
            and hospital.hospital_name == KMC_HOSPITAL_NAME
            and associated_id in (None, hospital_id)
            and (
                bank.get("is_kmc_bank") is True
                or bank.get("associated_hospital_name")
                == KMC_ASSOCIATED_HOSPITAL_LABEL
            )
        )
        is_associated = hospital_id is not None and associated_id == hospital_id
        if is_kmc_association:
            is_associated = True
            bank["associated_hospital_name"] = KMC_ASSOCIATED_HOSPITAL_LABEL
        elif is_associated:
            bank["associated_hospital_name"] = hospital.hospital_name
        else:
            bank["associated_hospital_name"] = None

        inside_hospital = (
            is_associated and bank.get("inside_hospital_premises") is True
        )
        bank["inside_selected_hospital"] = inside_hospital
        distance_meters = None
        if not inside_hospital and hospital_id is not None:
            distance_meters = calculate_road_distance(
                hospital, bank, str(bank.get("bank_key") or "")
            )
        bank["distance_km"] = (
            round(distance_meters / 1000, 1)
            if distance_meters is not None
            else None
        )
        bank["_distance_meters"] = distance_meters
        ranked.append(bank)

    ranked.sort(
        key=lambda bank: (
            0 if bank["inside_selected_hospital"] else 1,
            bank["_distance_meters"] is None,
            bank["_distance_meters"]
            if bank["_distance_meters"] is not None
            else math.inf,
            str(bank.get("name") or "").casefold(),
        )
    )
    return [
        {
            key: value
            for key, value in bank.items()
            if key
            not in {
                "bank_key",
                "latitude",
                "longitude",
                "associated_hospital_id",
                "inside_hospital_premises",
                "is_kmc_bank",
                "_distance_meters",
            }
        }
        for bank in ranked
    ]


def blood_bank_candidates_for_request(blood_group, city, required_units):
    city_variants = city_name_variants(city)
    rows = (
        bank_stock_query()
        .filter(
            db.func.lower(db.func.trim(BloodBank.city)).in_(city_variants),
            BloodBankStock.blood_group == blood_group,
            BloodBankStock.available_units >= required_units,
        )
        .all()
    )
    now = datetime.utcnow()
    fresh_after = now - timedelta(hours=24)
    return [
        {
            "name": stock.blood_bank.blood_bank_name,
            "address": stock.blood_bank.address,
            "city": stock.blood_bank.city,
            "pincode": stock.blood_bank.pincode,
            "contact": stock.blood_bank.contact_number,
            "blood_group": stock.blood_group,
            "reported_units": stock.available_units,
            "updated_at": (
                stock.last_updated.isoformat(timespec="seconds") + "Z"
                if stock.last_updated
                else None
            ),
            "stock_is_recent": bool(
                stock.last_updated and fresh_after <= stock.last_updated <= now
            ),
            "availability_confirmed": False,
            "associated_hospital_name": (
                KMC_ASSOCIATED_HOSPITAL_LABEL
                if normalized_email(stock.blood_bank.email) == KMC_BLOOD_BANK_EMAIL
                else None
            ),
<<<<<<< HEAD
=======
            "bank_key": "bloodbank:"
            + str(
                getattr(stock.blood_bank, "blood_bank_id", None)
                or hashlib.sha256(
                    str(getattr(stock.blood_bank, "email", "unknown"))
                    .casefold()
                    .encode("utf-8")
                ).hexdigest()
            ),
            "latitude": getattr(stock.blood_bank, "latitude", None),
            "longitude": getattr(stock.blood_bank, "longitude", None),
            "associated_hospital_id": getattr(
                stock.blood_bank, "associated_hospital_id", None
            ),
            "inside_hospital_premises": bool(
                getattr(stock.blood_bank, "inside_hospital_premises", False)
            ),
            "is_kmc_bank": stock.blood_bank.email == KMC_BLOOD_BANK_EMAIL,
>>>>>>> feature-branch
            "_dedupe_key": (
                "kmc"
                if normalized_email(stock.blood_bank.email) == KMC_BLOOD_BANK_EMAIL
                else (
                    f"email:{normalized_email(stock.blood_bank.email)}"
                    if normalized_email(stock.blood_bank.email)
                    else None
                )
            ),
        }
        for stock in rows
    ]


def deduplicate_blood_bank_candidates(candidates):
    unique = []
    seen = set()
    for candidate in candidates:
        identity = candidate.get("_dedupe_key")
        if not identity:
            fields = tuple(
                normalized_email(candidate.get(field))
                for field in ("name", "address", "city", "contact")
            )
            identity = fields if any(fields) else None
        if identity is not None and identity in seen:
            continue
        if identity is not None:
            seen.add(identity)
        unique.append(
            {
                key: value
                for key, value in candidate.items()
                if not key.startswith("_")
            }
        )
    return unique


class LifeLinkApiError(RuntimeError):
    pass


def lifelink_base_urls():
    configured_base_urls = os.getenv("LIFELINK_BASE_URLS", "").strip()
    if not configured_base_urls:
        configured_base_urls = os.getenv("LIFELINK_BASE_URL", "")
    return [
        base_url.strip()
        for base_url in configured_base_urls.split(";")
        if base_url.strip()
    ]


def lifelink_api_json(path, params=None, base_url=None):
    if base_url is None:
        base_urls = lifelink_base_urls()
        configured_base_url = base_urls[0] if base_urls else ""
    else:
        configured_base_url = base_url.strip()
    if not configured_base_url:
        raise LifeLinkApiError(
            "Set LIFELINK_BASE_URL or LIFELINK_BASE_URLS in the backend environment."
        )
    base_url = configured_base_url.rstrip("/")

    parsed_base_url = urllib.parse.urlsplit(base_url)
    if (
        parsed_base_url.scheme not in {"http", "https"}
        or not parsed_base_url.netloc
        or parsed_base_url.username
        or parsed_base_url.password
        or parsed_base_url.query
        or parsed_base_url.fragment
    ):
        raise LifeLinkApiError("LIFELINK_BASE_URL must be an HTTP(S) base URL.")

    url = f"{base_url}/api/v1/{path.lstrip('/')}"
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    headers = {"Accept": "application/json"}
    api_request = urllib.request.Request(url, headers=headers, method="GET")

    try:
        with urllib.request.urlopen(api_request, timeout=8) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        if error.code in {401, 403}:
            raise LifeLinkApiError(
                f"LifeLink denied the public GET request (HTTP {error.code}); "
                "verify that the endpoint is public."
            ) from error
        raise LifeLinkApiError(
            f"LifeLink returned HTTP {error.code}."
        ) from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise LifeLinkApiError(
            "LifeLink could not be reached. Check its address, firewall, and network."
        ) from error
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise LifeLinkApiError("LifeLink returned invalid JSON.") from error

    if not isinstance(payload, dict):
        raise LifeLinkApiError("LifeLink returned an invalid response.")
    return payload


# Map internal canonical city names to the display names used by LifeLink.
# LifeLink registers its blood bank under "Mangalore", not "Mangaluru".
_LIFELINK_CITY_MAP = {
    "Mangaluru": "Mangalore",
    "Bengaluru": "Bangalore",
    "Mysuru": "Mysore",
}


def lifelink_blood_bank_candidates(blood_group, city, required_units):
    base_urls = lifelink_base_urls()
    if not base_urls:
        return []

    # Translate canonical internal city name to the name LifeLink stores.
    lifelink_city = _LIFELINK_CITY_MAP.get(city, city)

    matches = []
    for base_url in base_urls:
        availability = lifelink_api_json(
            "inventory/availability",
            {"blood_group": blood_group, "city": lifelink_city},
            base_url=base_url,
        )
        if availability.get("success") is not True:
            raise LifeLinkApiError("LifeLink could not verify inventory availability.")

        raw_units = availability.get("total_available_units")
        if isinstance(raw_units, bool):
            raise LifeLinkApiError("LifeLink returned an invalid stock quantity.")
        try:
            available_units = int(raw_units)
        except (TypeError, ValueError) as error:
            raise LifeLinkApiError(
                "LifeLink returned an invalid stock quantity."
            ) from error
        if available_units < required_units:
            continue

        summary = availability.get("blood_bank") or {}
        if not isinstance(summary, dict):
            raise LifeLinkApiError("LifeLink returned invalid blood-bank details.")

        profile = {}
        try:
            profile_payload = lifelink_api_json(
                "blood-bank/profile", base_url=base_url
            )
            if profile_payload.get("success") is False:
                raise LifeLinkApiError("LifeLink could not return the blood-bank profile.")
            profile = (
                profile_payload.get("blood_bank")
                or profile_payload.get("profile")
                or profile_payload
            )
            if not isinstance(profile, dict):
                raise LifeLinkApiError(
                    "LifeLink returned invalid blood-bank profile details."
                )
        except LifeLinkApiError as error:
            app.logger.warning("LifeLink profile lookup failed: %s", error)
            profile = {}

        def profile_value(*keys):
            for source in (profile, summary):
                for key in keys:
                    value = source.get(key)
                    if value is not None and str(value).strip():
                        return str(value).strip()
            return ""

        name = profile_value("name", "blood_bank_name") or "LifeLink Blood Bank"
        # Override the display name for the KMC bank regardless of what LifeLink returns.
        if (
            profile_value("blood_bank_id", "id") == KMC_BLOOD_BANK_LIFELINK_ID
            or profile_value("email") == KMC_BLOOD_BANK_EMAIL
        ):
            name = "KMC Blood Centre"
        contact = profile_value(
            "contact_number", "phone_number", "phone", "contact"
        )

        # Identify the KMC Blood Bank by its LifeLink external ID or by its registered
        # email in the profile, so the association badge can be shown on the frontend.
        lifelink_bank_id = profile_value("blood_bank_id", "id") or str(
            (availability.get("blood_bank") or {}).get("blood_bank_id", "")
        ).strip()
        lifelink_bank_email = normalized_email(profile_value("email"))
        is_kmc = (
            lifelink_bank_id == KMC_BLOOD_BANK_LIFELINK_ID
            or lifelink_bank_email == KMC_BLOOD_BANK_EMAIL
        )
        lifelink_identity = lifelink_bank_id or "|".join(
            (base_url.casefold(), name.casefold(), city.casefold())
        )
        profile_inside_value = next(
            (
                source["inside_hospital_premises"]
                for source in (profile, summary)
                if isinstance(source.get("inside_hospital_premises"), bool)
            ),
            None,
        )
        matches.append(
            {
                "name": name,
                "address": profile_value("address", "full_address"),
                "city": profile_value("city")
                or str(availability.get("city") or city),
                "pincode": profile_value("pincode", "postal_code"),
                "contact": contact,
                "blood_group": str(availability.get("blood_group") or blood_group),
                "reported_units": available_units,
                "updated_at": availability.get("updated_at")
                or availability.get("last_updated"),
                "stock_is_recent": True,
                "availability_confirmed": False,
                "associated_hospital_name": KMC_ASSOCIATED_HOSPITAL_LABEL if is_kmc else None,
<<<<<<< HEAD
=======
                "bank_key": "lifelink:"
                + hashlib.sha256(
                    lifelink_identity.casefold().encode("utf-8")
                ).hexdigest(),
                "latitude": profile_value("latitude", "lat") or None,
                "longitude": profile_value("longitude", "lng", "lon") or None,
                "associated_hospital_id": profile_value(
                    "associated_hospital_id"
                )
                or None,
                "inside_hospital_premises": (
                    profile_inside_value
                    if profile_inside_value is not None
                    else is_kmc and KMC_BLOOD_BANK_INSIDE_PREMISES
                ),
                "is_kmc_bank": is_kmc,
>>>>>>> feature-branch
                "_dedupe_key": (
                    "kmc"
                    if is_kmc
                    else (
                        f"email:{lifelink_bank_email}"
                        if lifelink_bank_email
                        else (
                            f"id:{lifelink_bank_id}"
                            if lifelink_bank_id
                            else None
                        )
                    )
                ),
            }
        )

    return matches


@app.get("/api/blood-banks")
def list_blood_banks():
    return jsonify([serialize_bank_stock(stock) for stock in bank_stock_query().all()])


@app.post("/api/blood-banks")
@roles_required("admin")
def add_blood_bank():
    data = json_body()
    name = str(data.get("name") or data.get("blood_bank_name") or "").strip()
    address = str(data.get("address") or "").strip()
    city = str(data.get("city") or "").strip()
    contact = str(data.get("contact") or data.get("contact_number") or "").strip()
    email = normalized_email(data.get("email"))

    if not all((name, address, city, contact, email)):
        return jsonify(message="Name, address, city, contact and email are required."), 400
    location_fields, error = validated_blood_bank_location(data)
    if error:
        return jsonify(message=error), 400
    if BloodBank.query.filter_by(email=email).first():
        return jsonify(message="A blood bank with this email already exists."), 409

    bank = BloodBank(
        blood_bank_name=name,
        address=address,
        city=city,
        pincode=str(data.get("pincode") or "").strip() or None,
        contact_number=contact,
        email=email,
        status="active",
        **location_fields,
    )
    for group in ("A+", "A-", "B+", "B-", "O+", "O-", "AB+", "AB-"):
        bank.stocks.append(BloodBankStock(blood_group=group, available_units=0))
    try:
        db.session.add(bank)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Failed to save blood bank to the database")
        return jsonify(message="Could not save blood bank to the database."), 500
    return jsonify(
        message="Blood bank created successfully.",
        bank={"id": bank.blood_bank_id, "name": bank.blood_bank_name, "email": bank.email},
    ), 201


@app.patch("/api/blood-banks/<int:stock_id>")
@roles_required("admin")
def update_blood_bank_stock(stock_id):
    stock = db.session.get(BloodBankStock, stock_id)
    if stock is None:
        return jsonify(message="Blood bank stock record not found."), 404

    data = json_body()
    bank = stock.blood_bank
    email = None
    if data.get("email") is not None:
        email = normalized_email(data["email"])
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            return jsonify(message="Enter a valid contact email."), 400
        if BloodBank.query.filter(
            db.func.lower(BloodBank.email) == email,
            BloodBank.blood_bank_id != bank.blood_bank_id,
        ).first():
            return jsonify(message="A blood bank with this email already exists."), 409

    try:
        units = int(data.get("units", stock.available_units))
    except (TypeError, ValueError):
        return jsonify(message="Units must be a non-negative number."), 400
    if units < 0:
        return jsonify(message="Units must be a non-negative number."), 400
    stock.available_units = units
    location_fields, error = validated_blood_bank_location(data, bank)
    if error:
        return jsonify(message=error), 400

    for key, attribute in (
        ("name", "blood_bank_name"),
        ("address", "address"),
        ("city", "city"),
        ("contact", "contact_number"),
    ):
        if data.get(key) is not None:
            setattr(bank, attribute, str(data[key]).strip())
    if email is not None:
        bank.email = email
    for field, value in location_fields.items():
        setattr(bank, field, value)
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Failed to update blood bank stock in the database")
        return jsonify(message="Could not update blood bank stock in the database."), 500
    return jsonify(message="Blood bank stock updated.", bank=serialize_bank_stock(stock))


@app.route("/", defaults={"path": "index.html"})
@app.route("/<path:path>")
def frontend(path):
    if path.startswith("api/"):
        return jsonify(message="API endpoint not found."), 404
    requested_path = os.path.join(FRONTEND_DIR, path)
    if os.path.isfile(requested_path):
        return send_from_directory(FRONTEND_DIR, path)
    return send_from_directory(FRONTEND_DIR, "index.html")


if __name__ == "__main__":
    with app.app_context():
        database_startup_check()
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
