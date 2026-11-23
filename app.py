import json
import os
import re
import secrets
import smtplib
import ssl
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from email.utils import formataddr, parseaddr
from functools import wraps

import click
from flask import Flask, jsonify, request, send_file, send_from_directory
from flask_cors import CORS
from flask_jwt_extended import JWTManager, create_access_token, get_jwt_identity, jwt_required
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import BigInteger, inspect, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FRONTEND_DIR = os.path.join(BASE_DIR, "frontend")
DONATION_INTERVAL_DAYS = int(os.getenv("DONATION_INTERVAL_DAYS", "90"))
PRIVATE_UPLOAD_DIR = os.getenv(
    "PRIVATE_UPLOAD_DIR", os.path.join(BASE_DIR, "instance", "private_uploads")
)
MAX_DOCUMENT_SIZE = 5 * 1024 * 1024
DONOR_CONSENT_VERSION = "1.0"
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


def mysql_database_url():
    """Build a MySQL-only URL. Never silently redirect data to a local database."""
    database_url = os.getenv("DATABASE_URL")
    if database_url:
        parsed_url = make_url(database_url)
        if parsed_url.drivername != "mysql+pymysql":
            raise RuntimeError(
                "DATABASE_URL must use mysql+pymysql. SQLite is intentionally disabled."
            )
        expected_database = os.getenv("MYSQL_DATABASE", "blood_bridge")
        if parsed_url.database != expected_database:
            raise RuntimeError(
                f"DATABASE_URL must target the {expected_database!r} MySQL database."
            )
        return database_url

    if "MYSQL_PASSWORD" not in os.environ:
        raise RuntimeError(
            "MySQL credentials are not configured. Set MYSQL_PASSWORD (and optionally "
            "MYSQL_HOST, MYSQL_PORT, MYSQL_USER, MYSQL_DATABASE) in PowerShell."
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


database_uri = mysql_database_url()
database_host = (make_url(database_uri).host or "localhost").lower()
remote_database = database_host not in {"localhost", "127.0.0.1", "::1"}

app = Flask(__name__, static_folder=FRONTEND_DIR, static_url_path="")
app.config.update(
    SQLALCHEMY_DATABASE_URI=database_uri,
    SQLALCHEMY_TRACK_MODIFICATIONS=False,
    SQLALCHEMY_ENGINE_OPTIONS=(
        {"connect_args": {"ssl": ssl.create_default_context()}}
        if remote_database
        else {}
    ),
    SEND_FILE_MAX_AGE_DEFAULT=0,
    SECRET_KEY=os.getenv("SECRET_KEY") or os.urandom(32),
    JWT_SECRET_KEY=os.getenv("JWT_SECRET_KEY") or os.urandom(32),
    JWT_ACCESS_TOKEN_EXPIRES=timedelta(hours=6),
    MAX_CONTENT_LENGTH=2 * MAX_DOCUMENT_SIZE + 1024 * 1024,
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


class BloodRequest(db.Model):
    __tablename__ = "blood_requests"

    request_id = db.Column(BigInteger, primary_key=True, autoincrement=True)
    requester_id = db.Column(
        BigInteger,
        db.ForeignKey("requester_details.requester_id"),
        nullable=False,
    )
    patient_name = db.Column(db.String(150), nullable=False)
    patient_age = db.Column(db.Integer, nullable=False)
    blood_group = db.Column(db.String(10), nullable=False)
    required_units = db.Column(db.Integer, nullable=False)
    hospital_name = db.Column(db.String(200), nullable=False)
    city = db.Column(db.String(100), nullable=False)
    pincode = db.Column(db.String(20))
    urgency = db.Column(db.String(32), nullable=False, default="medium")
    request_status = db.Column(db.String(32), nullable=False, default="pending")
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
        BigInteger, db.ForeignKey("users.user_id"), nullable=False
    )
    idempotency_key = db.Column(db.String(128), nullable=False, unique=True)
    notification_count = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class BloodBank(db.Model):
    __tablename__ = "blood_banks"

    blood_bank_id = db.Column(BigInteger, primary_key=True, autoincrement=True)
    blood_bank_name = db.Column(db.String(150), nullable=False)
    address = db.Column(db.String(255), nullable=False)
    city = db.Column(db.String(100), nullable=False)
    pincode = db.Column(db.String(20))
    contact_number = db.Column(db.String(20), nullable=False)
    email = db.Column(db.String(150), nullable=False, unique=True)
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


def database_startup_check():
    """Fail startup unless the configured MySQL database and project tables are usable."""
    try:
        with db.engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        existing_tables = set(inspect(db.engine).get_table_names())
    except SQLAlchemyError as error:
        raise RuntimeError(
            "Could not connect to MySQL. Check that MySQL Server is running, the "
            "credentials are correct, and blood_bridge_schema.sql was executed."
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
            "MySQL is connected, but the schema is incomplete. Run "
            "database/blood_bridge_schema.sql in MySQL Workbench. Missing: "
            + ", ".join(sorted(missing_tables))
        )
    BloodRequestDonor.__table__.create(db.engine, checkfirst=True)
    BloodRequestReraise.__table__.create(db.engine, checkfirst=True)
    with db.engine.begin() as connection:
        connection.execute(
            text(
                "INSERT IGNORE INTO blood_request_donors "
                "(request_id, donor_id, accepted_at) "
                "SELECT request_id, accepted_donor_id, COALESCE(accepted_at, created_at) "
                "FROM blood_requests WHERE accepted_donor_id IS NOT NULL"
            )
        )
    ensure_missing_columns(
        "blood_request_donors",
        {
            "response_status": "VARCHAR(24) NOT NULL DEFAULT 'accepted'",
            "notified_at": "DATETIME NULL",
        },
    )
    ensure_missing_columns(
        "donor_details",
        {
            "date_of_birth": "DATE NULL",
            "verification_status": "VARCHAR(20) NOT NULL DEFAULT 'pending'",
            "verification_remarks": "TEXT NULL",
            "health_questionnaire": "JSON NULL",
            "identity_document_type": "VARCHAR(32) NULL",
            "identity_document_path": "VARCHAR(255) NULL",
            "medical_certificate_path": "VARCHAR(255) NULL",
            "donor_consent_version": "VARCHAR(32) NULL",
            "donor_consent_at": "DATETIME NULL",
            "application_submitted_at": "DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP",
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
        "donor_consent_version",
        "donor_consent_at",
        "application_submitted_at",
    }
    missing_columns = verification_columns - donor_columns
    if missing_columns:
        raise RuntimeError(
            "MySQL is connected, but donor verification columns are missing. Run "
            "database/blood_bridge_schema.sql. Missing: "
            + ", ".join(sorted(missing_columns))
        )
    user_columns = {
        column["name"] for column in inspect(db.engine).get_columns("users")
    }
    missing_user_columns = {"gender", "address"} - user_columns
    if missing_user_columns:
        raise RuntimeError(
            "MySQL is connected, but donor/requester registration columns are missing. "
            "Run database/blood_bridge_schema.sql. Missing: "
            + ", ".join(sorted(missing_user_columns))
        )


@app.cli.command("create-admin")
def create_admin():
    """Create an admin account directly in MySQL without public admin signup."""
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
            app.logger.exception("Failed to create admin account in MySQL")
            raise click.ClickException("Could not save admin account to MySQL.") from error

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
            app.logger.exception("Failed to create medical officer account in MySQL")
            raise click.ClickException(
                "Could not save medical officer account to MySQL."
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


def store_application_documents(required, previous=None):
    previous = previous or {}
    stored = {}
    pending_files = []
    for field in ("identity_document", "medical_certificate"):
        uploaded = request.files.get(field)
        if uploaded is None or not uploaded.filename:
            if required and not previous.get(field):
                raise ValueError(
                    "Upload both an identity proof and a medical certificate."
                )
            stored[field] = previous.get(field)
            continue

        extension = os.path.splitext(uploaded.filename)[1].lower()
        signature, _ = ALLOWED_DOCUMENTS.get(extension, (None, None))
        if signature is None:
            raise ValueError("Documents must be PDF, JPG, JPEG, or PNG files.")
        content = uploaded.stream.read(MAX_DOCUMENT_SIZE + 1)
        uploaded.stream.seek(0)
        if len(content) > MAX_DOCUMENT_SIZE:
            raise ValueError("Each document must be 5 MB or smaller.")
        if not content.startswith(signature):
            raise ValueError("A document's file type does not match its contents.")
        filename = secrets.token_hex(24) + extension
        path = os.path.join(PRIVATE_UPLOAD_DIR, filename)
        stored[field] = filename
        pending_files.append((path, content))

    os.makedirs(PRIVATE_UPLOAD_DIR, exist_ok=True)
    created_paths = []
    try:
        for path, content in pending_files:
            with open(path, "xb") as document:
                document.write(content)
            created_paths.append(path)
    except OSError:
        discard_private_files(created_paths + [path])
        raise
    return stored, created_paths


def discard_private_files(paths):
    for path in paths:
        try:
            os.remove(path)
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


def parse_date(value, field_name):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise ValueError(f"{field_name} must be a date in YYYY-MM-DD format.")


def serialize_user(user):
    roles = [
        role for role in ("requester", "donor")
        if user_has_role(user, role)
    ]
    if not roles:
        roles = [user.role]
    return {
        "id": user.user_id,
        "name": user.full_name,
        "email": user.email,
        "phone": user.phone_number,
        "gender": user.gender,
        "address": user.address,
        "role": user.role,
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
        in {"accepted", "not_eligible"}
    ]
    matched_donor_ids = {donor.donor_id for donor, _, _ in matches}
    if (
        record.accepted_donor is not None
        and record.accepted_donor.donor_id not in matched_donor_ids
    ):
        matches.append((record.accepted_donor, record.accepted_at, None))

    payload = {
        "id": record.request_id,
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
    requester_view = (
        viewer_role in {"requester", "both"}
        and viewer_user_id is not None
        and record.requester.user_id == viewer_user_id
    )
    admin_view = viewer_role == "admin"

    if requester_view or admin_view:
        payload.update(patient=record.patient_name, age=record.patient_age)

    if requester_view or admin_view:
        payload["accepted_donors"] = [
            {
                "donor_id": donor.donor_id,
                "name": donor.user.full_name,
                "blood_group": donor.blood_group,
                "age": donor.age,
                "city": donor.user.city or "",
                "phone": donor.user.phone_number,
                "status": (
                    "not_eligible"
                    if match_status_by_donor_id.get(donor.donor_id) == "not_eligible"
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

    if assigned_donor_view:
        donor, accepted_at, completed_at = assigned_match
        requester_user = record.requester.user
        payload["attender"] = {
            "name": requester_user.full_name,
            "phone": requester_user.phone_number,
        }
        payload["donor_status"] = "completed" if completed_at else "accepted"
        if match_status_by_donor_id.get(donor.donor_id) == "not_eligible":
            payload["donor_status"] = "not_eligible"
        payload["donor_accepted_at"] = (
            accepted_at.isoformat(timespec="seconds") + "Z" if accepted_at else None
        )

    if admin_view and matches:
        requester_user = record.requester.user
        payload["requester"] = {
            "name": requester_user.full_name,
            "phone": requester_user.phone_number,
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
        "blood_group": stock.blood_group,
        "units": stock.available_units,
        "updated": stock.last_updated.date().isoformat() if stock.last_updated else None,
    }


def donor_is_eligible(donor, today=None):
    today = today or date.today()
    if not donor_age_is_valid(donor.age):
        return False
    if donor.last_donation_date is None:
        return True
    return (today - donor.last_donation_date).days >= DONATION_INTERVAL_DAYS


def eligible_donors_for_request(record, requester_user_id):
    donors = (
        db.session.query(DonorDetails, User)
        .join(User, User.user_id == DonorDetails.user_id)
        .filter(
            DonorDetails.blood_group == record.blood_group,
            DonorDetails.availability_status == "available",
            DonorDetails.verification_status == "accepted",
            User.account_status == "active",
            db.func.lower(db.func.trim(User.city)) == record.city.strip().lower(),
            User.user_id != requester_user_id,
        )
        .all()
    )
    return [
        (donor, user)
        for donor, user in donors
        if donor_is_eligible(donor)
    ]


def notify_eligible_donors(record, requester_user_id):
    eligible_donors = eligible_donors_for_request(record, requester_user_id)
    existing_matches = (
        BloodRequestDonor.query.filter_by(request_id=record.request_id)
        .with_for_update()
        .all()
    )
    matches_by_donor_id = {match.donor_id: match for match in existing_matches}
    notified_donors = []
    now = datetime.utcnow()
    message = (
        f"A {record.blood_group} blood request in {record.city} matches your donor profile."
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

    payload = {
        "sender": {"email": sender_email},
        "to": [{"email": recipient_email}],
        "subject": message["Subject"],
        "textContent": message.get_content(),
    }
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


def email_matching_donors(record, requester_user_id, recipient_user_ids=None):
    try:
        query = (
            db.session.query(DonorDetails, User)
            .join(User, User.user_id == DonorDetails.user_id)
            .filter(
                DonorDetails.blood_group == record.blood_group,
                DonorDetails.availability_status == "available",
                DonorDetails.verification_status == "accepted",
                User.account_status == "active",
                db.func.lower(db.func.trim(User.city)) == record.city.strip().lower(),
                User.user_id != requester_user_id,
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
                                )
                            ),
                            BloodRequestDonor.completed_at.isnot(None),
                        ),
                    )
                ),
            )
        )
        if recipient_user_ids is not None:
            query = query.filter(User.user_id.in_(recipient_user_ids))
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

    brevo_api_key = os.getenv("BREVO_API_KEY", "").strip()
    if brevo_api_key:
        sender_email = os.getenv("BREVO_SENDER_EMAIL", "").strip()
        sender_name = os.getenv("BREVO_SENDER_NAME", "Blood Bridge").strip()
        sender = formataddr((sender_name, sender_email)) if sender_name else sender_email
        if not sender_email:
            app.logger.error("BREVO_SENDER_EMAIL is not configured.")
            return {
                "status": "configuration_error",
                "sent": 0,
                "failed": len(recipients),
            }
    else:
        smtp_username = os.getenv("SMTP_USERNAME", "").strip()
        smtp_password = os.getenv("SMTP_PASSWORD", "")
        if not smtp_username or not smtp_password:
            app.logger.warning(
                "Email provider credentials are not configured; skipped email "
                "for blood request %s",
                record.request_id,
            )
            return {
                "status": "not_configured",
                "sent": 0,
                "failed": len(recipients),
            }
        sender = os.getenv("SMTP_FROM", smtp_username).strip()

    try:
        smtp_timeout = float(os.getenv("SMTP_TIMEOUT_SECONDS", "10"))
    except ValueError:
        app.logger.error("SMTP_TIMEOUT_SECONDS must be numeric.")
        return {
            "status": "configuration_error",
            "sent": 0,
            "failed": len(recipients),
        }
    if not sender or smtp_timeout <= 0:
        app.logger.error("Email sender or timeout configuration is invalid.")
        return {
            "status": "configuration_error",
            "sent": 0,
            "failed": len(recipients),
        }

    dashboard_url = (
        os.getenv("PUBLIC_APP_URL", "http://127.0.0.1:5000").rstrip("/")
        + "/donor-dashboard.html"
    )
    messages = []
    failed = 0
    for user_id, recipient_email, recipient_name in recipients:
        message = EmailMessage()
        try:
            message["Subject"] = "A blood request matches your donor profile"
            message["From"] = sender
            message["To"] = recipient_email
            message.set_content(
                f"Hello {recipient_name},\n\n"
                "A new blood request matches your blood group and city.\n\n"
                f"Blood group: {record.blood_group}\n"
                f"City: {record.city}\n"
                f"Urgency: {record.urgency.title()}\n\n"
                f"Sign in to review the request: {dashboard_url}\n\n"
                "Patient details are available after you sign in to Blood Bridge."
            )
        except ValueError:
            app.logger.warning(
                "Skipping invalid email address for donor user %s (request %s)",
                user_id,
                record.request_id,
            )
            failed += 1
            continue
        messages.append((user_id, message))

    sent = 0
    if messages:
        if brevo_api_key:
            for user_id, message in messages:
                try:
                    response_status = _send_brevo_email(
                        brevo_api_key,
                        message["From"],
                        message["To"],
                        message,
                        smtp_timeout,
                    )
                    if 200 <= response_status < 300:
                        sent += 1
                    else:
                        app.logger.warning(
                            "Brevo API returned HTTP %s for donor user %s "
                            "(request %s)",
                            response_status,
                            user_id,
                            record.request_id,
                        )
                        failed += 1
                except urllib.error.HTTPError as error:
                    app.logger.error(
                        "Brevo API returned HTTP %s for donor user %s "
                        "(request %s)",
                        error.code,
                        user_id,
                        record.request_id,
                    )
                    failed += 1
                except (urllib.error.URLError, OSError):
                    app.logger.exception(
                        "Brevo email delivery failed for donor user %s "
                        "(request %s)",
                        user_id,
                        record.request_id,
                    )
                    failed += 1
                except ValueError:
                    app.logger.warning(
                        "Skipping invalid email address for donor user %s "
                        "(request %s)",
                        user_id,
                        record.request_id,
                    )
                    failed += 1
        else:
            smtp_host = os.getenv("SMTP_HOST", "smtp.gmail.com").strip()
            try:
                smtp_port = int(os.getenv("SMTP_PORT", "587"))
            except ValueError:
                app.logger.error("SMTP_PORT must be numeric.")
                return {
                    "status": "configuration_error",
                    "sent": 0,
                    "failed": len(recipients),
                }
            if not smtp_host or not 1 <= smtp_port <= 65535:
                app.logger.error("SMTP configuration is invalid.")
                return {
                    "status": "configuration_error",
                    "sent": 0,
                    "failed": len(recipients),
                }
            try:
                with smtplib.SMTP(
                    smtp_host, smtp_port, timeout=smtp_timeout
                ) as smtp:
                    smtp.ehlo()
                    smtp.starttls(context=ssl.create_default_context())
                    smtp.ehlo()
                    smtp.login(smtp_username, smtp_password)
                    for user_id, message in messages:
                        refused = smtp.send_message(message)
                        if refused:
                            app.logger.warning(
                                "SMTP refused email for donor user %s (request %s)",
                                user_id,
                                record.request_id,
                            )
                            failed += 1
                        else:
                            sent += 1
            except (OSError, smtplib.SMTPException):
                app.logger.exception(
                    "Email delivery failed for blood request %s",
                    record.request_id,
                )
                failed += len(messages) - sent

    status = "sent" if failed == 0 else "partial_failure" if sent else "failed"
    return {"status": status, "sent": sent, "failed": failed}


INELIGIBLE_MESSAGE = (
    "You must be older than 18 and younger than 65, and complete 90 days after your last donation."
)


@app.get("/api/health")
def health():
    return jsonify(status="ok", database="mysql")


@app.post("/api/auth/register")
@jwt_required(optional=True)
def register_user():
    data = json_body()
    user = current_user()
    name = str(data.get("name") or data.get("full_name") or "").strip()
    email = normalized_email(data.get("email"))
    phone = str(data.get("phone") or data.get("phone_number") or "").strip()
    password = str(data.get("password") or "")
    role = str(data.get("role") or "requester").strip().lower()

    if user is not None and email != normalized_email(user.email):
        return jsonify(message="Incorrect email address."), 400
    if role == "admin":
        return jsonify(message="Public registration for admin is not allowed."), 403
    if role not in {"requester", "blood_bank"}:
        return jsonify(message="Use the donor registration form to register as a donor."), 400
    if role == "requester":
        gender = str(data.get("gender") or "").strip().lower()
        if not valid_phone_number(phone):
            return jsonify(message="Enter a valid 10-digit phone number."), 400
        if not valid_gender(gender):
            return jsonify(message="Select a valid gender."), 400
    if user is not None:
        if role != "requester" or not user_has_role(user, "donor"):
            return jsonify(message="Only a donor can register as a requester."), 403
        if user.requester is not None:
            return jsonify(message="You are already registered as a requester."), 409
        if phone != user.phone_number:
            return jsonify(message="Use the same phone number as your existing donor account."), 400
        if user.gender and user.gender != gender:
            return jsonify(message="Use the same gender as your existing account."), 400
    else:
        if not name or not email or not phone or not password:
            return jsonify(message="Name, email, phone and password are required."), 400
        if role == "requester" and phone_number_in_use(phone):
            return jsonify(
                message="This phone number is already registered. Use your existing account or enter a different number."
            ), 409
        if len(password) < 8:
            return jsonify(message="Password must be at least 8 characters long."), 400
        if User.query.filter_by(email=email).first():
            return jsonify(
                message="An account with this email already exists. Sign in to add another role to that account."
            ), 409

        user = User(
            full_name=name,
            email=email,
            phone_number=phone,
            password_hash=generate_password_hash(password),
            role=role,
            gender=gender if role == "requester" else None,
            city=data.get("city"),
            pincode=data.get("pincode"),
        )
    if role == "requester":
        user.gender = gender
    try:
        db.session.add(user)
        if role == "requester":
            user.requester = RequesterDetails()
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Failed to save user registration to MySQL")
        return jsonify(message="Could not save registration to MySQL."), 500
    return jsonify(message="Account registered successfully.", user=serialize_user(user)), 201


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
    token = create_access_token(identity=str(user.user_id))
    return jsonify(token=token, user=serialize_user(user))


@app.get("/api/auth/me")
@jwt_required()
def auth_me():
    user = current_user()
    if user is None:
        return jsonify(message="User not found."), 401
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
    if user is None and len(password) < 8:
        return jsonify(message="Password must be at least 8 characters long."), 400
    if not donor_age_is_valid(age):
        return jsonify(message="Donors must be older than 18 and younger than 65."), 400
    if blood_group not in valid_groups:
        return jsonify(message="Select a valid blood group."), 400
    if last_donation and last_donation > date.today():
        return jsonify(message="Last donation date cannot be in the future."), 400
    if user is not None:
        if not user_has_role(user, "requester"):
            return jsonify(message="Only a requester can register as a donor."), 403
        if user.donor is not None:
            return jsonify(message="You are already registered as a donor."), 409
        if phone != user.phone_number:
            return jsonify(message="Use the same phone number as your existing requester account."), 400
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
        app.logger.exception("Failed to save donor registration to MySQL")
        return jsonify(message="Could not save donor registration to MySQL."), 500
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
    }
    donor.age = age
    donor.date_of_birth = date_of_birth
    donor.blood_group = blood_group
    donor.last_donation_date = last_donation
    donor.health_questionnaire = questionnaire
    donor.identity_document_type = identity_document_type
    donor.identity_document_path = documents["identity_document"]
    donor.medical_certificate_path = documents["medical_certificate"]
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
        os.path.join(PRIVATE_UPLOAD_DIR, previous)
        for previous in old_paths
        if previous
        and previous not in {
            donor.identity_document_path,
            donor.medical_certificate_path,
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

    records = (
        BloodRequest.query.filter_by(
            request_status="pending",
            blood_group=donor.blood_group,
        )
        .filter(BloodRequest.created_at > donor.created_at)
        .filter(db.func.lower(db.func.trim(BloodRequest.city)) == donor_city)
        .filter(
            ~BloodRequest.donor_matches.any(
                db.and_(
                    BloodRequestDonor.donor_id == donor.donor_id,
                    db.or_(
                        BloodRequestDonor.response_status.in_(
                            (
                                "accepted",
                                "declined",
                                "medically_unfit",
                                "not_eligible",
                            )
                        ),
                        BloodRequestDonor.completed_at.isnot(None),
                    ),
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


@app.post("/api/blood-requests")
@roles_required("requester")
def create_blood_request():
    user = current_user()
    data = json_body()
    try:
        patient_age = int(data.get("age") or data.get("patient_age") or 0)
        units = int(data.get("units") or data.get("required_units") or 0)
    except (TypeError, ValueError):
        return jsonify(message="Patient age and required units must be numbers."), 400

    blood_group = str(data.get("blood_group") or "").strip().upper()
    patient_name = str(data.get("patient_name") or "").strip()
    hospital = str(data.get("hospital") or data.get("hospital_name") or "").strip()
    city = str(data.get("city") or user.city or "").strip()
    urgency = str(data.get("urgency") or "medium").lower()
    valid_groups = {"A+", "A-", "B+", "B-", "O+", "O-", "AB+", "AB-"}
    if (
        not patient_name
        or patient_age < 1
        or units < 1
        or blood_group not in valid_groups
        or not hospital
        or not city
    ):
        return jsonify(
            message="Patient name, age, blood group, units, hospital and city are required."
        ), 400
    if urgency not in {"low", "medium", "high"}:
        return jsonify(message="Urgency must be low, medium or high."), 400

    requester = RequesterDetails.query.filter_by(user_id=user.user_id).first()
    if requester is None:
        return jsonify(message="Requester profile not found."), 400
    record = BloodRequest(
        requester_id=requester.requester_id,
        patient_name=patient_name,
        patient_age=patient_age,
        blood_group=blood_group,
        required_units=units,
        hospital_name=hospital,
        city=city,
        pincode=str(data.get("pincode") or "").strip() or None,
        urgency=urgency,
        request_status="pending",
    )
    try:
        db.session.add(record)
        db.session.flush()
        notified_donors = notify_eligible_donors(record, user.user_id)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Failed to save blood request to MySQL")
        return jsonify(message="Could not save blood request to MySQL."), 500
    serialized_request = serialize_request(
        record, viewer_role="requester", viewer_user_id=user.user_id
    )
    email_notifications = email_matching_donors(
        record,
        user.user_id,
        [recipient.user_id for _, recipient in notified_donors],
    )
    return jsonify(
        message="Blood request created successfully.",
        request=serialized_request,
        email_notifications=email_notifications,
    ), 201


@app.post("/api/blood-requests/<int:request_id>/raise-again")
@roles_required("requester")
def raise_request_again(request_id):
    user = current_user()
    try:
        donor_id = int(json_body().get("donor_id") or 0)
    except (TypeError, ValueError):
        return jsonify(message="Select a valid donor."), 400
    if donor_id < 1:
        return jsonify(message="Select the donor who cannot donate."), 400
    idempotency_key = request.headers.get("Idempotency-Key", "").strip()
    if not idempotency_key:
        idempotency_key = secrets.token_urlsafe(24)
    if len(idempotency_key) > 128:
        return jsonify(message="The request key is too long."), 400

    record = db.session.execute(
        db.select(BloodRequest)
        .where(BloodRequest.request_id == request_id)
        .with_for_update()
    ).scalar_one_or_none()
    if record is None:
        return jsonify(message="Blood request not found."), 404
    requester = RequesterDetails.query.filter_by(user_id=user.user_id).first()
    if requester is None or requester.requester_id != record.requester_id:
        return jsonify(message="You cannot raise this request again."), 403

    existing_operation = BloodRequestReraise.query.filter_by(
        idempotency_key=idempotency_key
    ).first()
    if existing_operation is not None:
        if existing_operation.request_id != record.request_id:
            return jsonify(message="This request key has already been used."), 409
        return jsonify(
            message="This request was already raised.",
            notification_count=existing_operation.notification_count,
            idempotent=True,
        )

    request_matches = (
        BloodRequestDonor.query.filter_by(request_id=record.request_id)
        .with_for_update()
        .all()
    )
    donor_match = next(
        (match for match in request_matches if match.donor_id == donor_id),
        None,
    )
    if (
        donor_match is None
        or donor_match.response_status != "accepted"
        or donor_match.completed_at is not None
    ):
        return jsonify(message="This donor is not awaiting donation completion."), 409
    successful_units = sum(
        match.completed_at is not None for match in request_matches
    )
    if record.request_status in {"cancelled", "completed"}:
        return jsonify(message="This request is no longer active."), 409
    if successful_units >= record.required_units:
        return jsonify(message="This request has already been fulfilled."), 409

    record.request_status = "pending"
    donor_match.response_status = "not_eligible"
    try:
        notified_donors = notify_eligible_donors(record, user.user_id)
        operation = BloodRequestReraise(
            request_id=record.request_id,
            requester_user_id=user.user_id,
            idempotency_key=idempotency_key,
            notification_count=len(notified_donors),
        )
        db.session.add(operation)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Failed to raise blood request %s again", request_id)
        return jsonify(message="Could not raise this blood request again."), 500

    email_notifications = email_matching_donors(
        record,
        user.user_id,
        [recipient.user_id for _, recipient in notified_donors],
    )
    return jsonify(
        message="Blood request notifications reopened.",
        request=serialize_request(
            record, viewer_role="requester", viewer_user_id=user.user_id
        ),
        notification_count=len(notified_donors),
        marked_donor_id=donor_id,
        email_notifications=email_notifications,
    )


@app.get("/api/blood-requests/mine")
@jwt_required()
def my_requests():
    user = current_user()
    if user is None:
        return jsonify(message="User not found."), 401
    if user.account_status != "active":
        return jsonify(message="Your account is inactive."), 403
    has_requester_role = user_has_role(user, "requester")
    has_donor_role = user_has_role(user, "donor")
    requested_role = request.args.get("role")
    if requested_role not in {None, "requester", "donor"}:
        return jsonify(message="Select a valid account role."), 400
    if requested_role == "requester" and not has_requester_role:
        return jsonify(message="You are not authorized to access this resource."), 403
    if requested_role == "donor" and not has_donor_role:
        return jsonify(message="You are not authorized to access this resource."), 403
    donor = DonorDetails.query.filter_by(user_id=user.user_id).first() if has_donor_role else None
    if (
        donor is not None
        and donor.verification_status != "accepted"
        and requested_role != "requester"
    ):
        return jsonify(message="Your donor application has not been accepted."), 403
    include_requester = has_requester_role and requested_role != "donor"
    include_donor = has_donor_role and requested_role != "requester"
    viewer_role = requested_role or (
        "both" if include_requester and include_donor else user.role
    )
    records_by_id = {}
    if include_requester:
        requester = RequesterDetails.query.filter_by(user_id=user.user_id).first()
        if requester:
            records_by_id.update(
                (record.request_id, record)
                for record in BloodRequest.query.filter_by(
                    requester_id=requester.requester_id
                ).all()
            )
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
                .filter(BloodRequestDonor.donor_id == donor.donor_id)
                .all()
            )
    if user.role == "admin":
        records_by_id.update(
            (record.request_id, record) for record in BloodRequest.query.all()
        )
        viewer_role = "admin"
    else:
        if not has_requester_role and not has_donor_role:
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
    if record.blood_group != donor.blood_group or (
        (record.city or "").strip().lower()
        != (donor.user.city or "").strip().lower()
    ):
        return jsonify(message="This request does not match your donor profile."), 403

    match = (
        BloodRequestDonor.query.filter_by(
            request_id=record.request_id, donor_id=donor.donor_id
        )
        .with_for_update()
        .first()
    )
    if match is not None and match.response_status != "pending":
        return jsonify(message="You have already responded to this request."), 409
    if match is None:
        match = BloodRequestDonor(
            request_id=record.request_id,
            donor_id=donor.donor_id,
            accepted_at=datetime.utcnow(),
            notified_at=datetime.utcnow(),
        )
        db.session.add(match)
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
    if (record.city or "").strip().lower() != (donor.user.city or "").strip().lower():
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
    if existing_match is not None and existing_match.response_status != "pending":
        return jsonify(message="You have already responded to this request."), 409

    matched_units = accepted_units_in_current_round(record, existing_matches)
    if matched_units >= record.required_units:
        return jsonify(message="This request has already been filled."), 409

    accepted_at = datetime.utcnow()
    if existing_match is None:
        existing_match = BloodRequestDonor(
            request_id=record.request_id,
            donor_id=donor.donor_id,
            accepted_at=accepted_at,
            response_status="accepted",
            donor=donor,
        )
        db.session.add(existing_match)
    else:
        existing_match.response_status = "accepted"
        existing_match.accepted_at = accepted_at
    if record.accepted_donor_id is None:
        record.accepted_donor_id = donor.donor_id
        record.accepted_at = accepted_at
    record.request_status = (
        "accepted" if matched_units + 1 >= record.required_units else "pending"
    )
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Failed to accept blood request")
        return jsonify(message="Could not accept this blood request."), 500
    return jsonify(
        message="Request accepted successfully.",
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
@jwt_required()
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
    if user.role != "admin" and not user_has_role(user, "requester"):
        return jsonify(message="You cannot cancel this request."), 403
    requester = RequesterDetails.query.filter_by(user_id=user.user_id).first()
    if user.role != "admin" and (
        requester is None or requester.requester_id != record.requester_id
    ):
        return jsonify(message="You cannot cancel this request."), 403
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
        request=serialize_request(record, viewer_role=user.role, viewer_user_id=user.user_id),
    )


@app.patch("/api/blood-requests/<int:request_id>/complete")
@jwt_required()
def complete_request(request_id):
    user = current_user()
    if user is None:
        return jsonify(message="User not found."), 401
    if user.account_status != "active":
        return jsonify(message="Your account is inactive."), 403
    if user.role != "admin" and not user_has_role(user, "requester"):
        return jsonify(message="Only the requester can confirm a donation."), 403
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

    if user.role != "admin":
        requester = RequesterDetails.query.filter_by(user_id=user.user_id).first()
        if requester is None or requester.requester_id != record.requester_id:
            return jsonify(message="You cannot confirm donations for this request."), 403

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
            record,
            viewer_role="admin" if user.role == "admin" else "requester",
            viewer_user_id=user.user_id,
        ),
    )


@app.get("/api/admin/stats")
@roles_required("admin")
def admin_stats():
    registered_banks = (
        BloodBank.query.join(
            User, db.func.lower(User.email) == db.func.lower(BloodBank.email)
        )
        .filter(
            BloodBank.status == "active",
            User.role == "blood_bank",
            User.account_status == "active",
        )
        .count()
    )
    return jsonify(
        total_donors=DonorDetails.query.count(),
        total_requesters=RequesterDetails.query.count(),
        total_requests=BloodRequest.query.count(),
        pending_requests=BloodRequest.query.filter_by(request_status="pending").count(),
        blood_banks=registered_banks,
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
        "identity": "identity_document_path",
        "medical-certificate": "medical_certificate_path",
    }
    field = field_by_type.get(document_type)
    if field is None:
        return jsonify(message="Document not found."), 404
    donor = db.session.get(DonorDetails, donor_id)
    if donor is None:
        return jsonify(message="Donor application not found."), 404
    filename = getattr(donor, field)
    if not filename or not re.fullmatch(
        r"[a-f0-9]{48}\.(?:pdf|jpg|jpeg|png)", filename
    ):
        return jsonify(message="Document not found."), 404
    path = os.path.realpath(os.path.join(PRIVATE_UPLOAD_DIR, filename))
    if os.path.commonpath((os.path.realpath(PRIVATE_UPLOAD_DIR), path)) != os.path.realpath(
        PRIVATE_UPLOAD_DIR
    ) or not os.path.isfile(path):
        return jsonify(message="Document not found."), 404
    _, mimetype = ALLOWED_DOCUMENTS[os.path.splitext(filename)[1].lower()]
    response = send_file(
        path,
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
        .join(User, db.func.lower(User.email) == db.func.lower(BloodBank.email))
        .filter(
            BloodBank.status == "active",
            User.role == "blood_bank",
            User.account_status == "active",
        )
    )
    city = request.args.get("city", "").strip()
    blood_group = request.args.get("blood_group", "").strip().upper()
    if city:
        query = query.filter(BloodBank.city.ilike(city))
    if blood_group:
        query = query.filter(BloodBankStock.blood_group == blood_group)
    return query.order_by(BloodBank.city, BloodBank.blood_bank_name, BloodBankStock.blood_group)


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
    phone = str(data.get("phone") or contact).strip()
    password = str(data.get("password") or "")

    if not all((name, address, city, contact, email, password)):
        return jsonify(message="Name, address, city, contact, login email and password are required."), 400
    if len(password) < 8:
        return jsonify(message="Password must be at least 8 characters long."), 400
    if User.query.filter_by(email=email).first() or BloodBank.query.filter_by(email=email).first():
        return jsonify(message="A blood bank with this email already exists."), 409

    user = User(
        full_name=name,
        email=email,
        phone_number=phone,
        password_hash=generate_password_hash(password),
        role="blood_bank",
        city=city,
        pincode=str(data.get("pincode") or "").strip() or None,
    )
    bank = BloodBank(
        blood_bank_name=name,
        address=address,
        city=city,
        pincode=str(data.get("pincode") or "").strip() or None,
        contact_number=contact,
        email=email,
        status="active",
    )
    for group in ("A+", "A-", "B+", "B-", "O+", "O-", "AB+", "AB-"):
        bank.stocks.append(BloodBankStock(blood_group=group, available_units=0))
    try:
        db.session.add(user)
        db.session.add(bank)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Failed to save blood bank and account to MySQL")
        return jsonify(message="Could not save blood bank and account to MySQL."), 500
    return jsonify(
        message="Blood bank created successfully.",
        bank={"id": bank.blood_bank_id, "name": bank.blood_bank_name, "email": bank.email},
    ), 201


@app.patch("/api/blood-banks/<int:stock_id>")
@jwt_required()
def update_blood_bank_stock(stock_id):
    user = current_user()
    stock = db.session.get(BloodBankStock, stock_id)
    if user is None:
        return jsonify(message="User not found."), 401
    if stock is None:
        return jsonify(message="Blood bank stock record not found."), 404
    if user.role == "blood_bank":
        if normalized_email(stock.blood_bank.email) != user.email:
            return jsonify(message="You cannot update this blood bank."), 403
    elif user.role != "admin":
        return jsonify(message="You are not authorized to update blood bank stock."), 403

    data = json_body()
    if "units" in data and user.role != "blood_bank":
        return jsonify(message="Only blood banks can update stock details."), 403
    bank = stock.blood_bank
    bank_user = None
    email = None
    if data.get("email") is not None:
        if user.role != "admin":
            return jsonify(message="Only admins can change the login email."), 403
        email = normalized_email(data["email"])
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            return jsonify(message="Enter a valid login email."), 400
        bank_user = User.query.filter(
            db.func.lower(User.email) == normalized_email(bank.email)
        ).first()
        if bank_user is None:
            return jsonify(message="Blood bank login account was not found."), 409
        if (
            User.query.filter(
                db.func.lower(User.email) == email,
                User.user_id != bank_user.user_id,
            ).first()
            or BloodBank.query.filter(
                db.func.lower(BloodBank.email) == email,
                BloodBank.blood_bank_id != bank.blood_bank_id,
            ).first()
        ):
            return jsonify(message="An account with this email already exists."), 409

    try:
        units = int(data.get("units", stock.available_units))
    except (TypeError, ValueError):
        return jsonify(message="Units must be a non-negative number."), 400
    if units < 0:
        return jsonify(message="Units must be a non-negative number."), 400
    stock.available_units = units

    for key, attribute in (
        ("name", "blood_bank_name"),
        ("address", "address"),
        ("city", "city"),
        ("contact", "contact_number"),
    ):
        if data.get(key) is not None:
            setattr(bank, attribute, str(data[key]).strip())
    if email is not None and bank_user is not None:
        bank.email = email
        bank_user.email = email
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Failed to update blood bank stock in MySQL")
        return jsonify(message="Could not update blood bank stock in MySQL."), 500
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
