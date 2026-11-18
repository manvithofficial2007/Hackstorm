import os
import re
import smtplib
import ssl
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from functools import wraps

import click
from flask import Flask, jsonify, request, send_from_directory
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
)

db = SQLAlchemy(app)
JWTManager(app)
CORS(app, resources={r"/api/*": {"origins": "*"}})


@app.after_request
def disable_frontend_asset_caching(response):
    if not request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


class User(db.Model):
    __tablename__ = "users"

    user_id = db.Column(BigInteger, primary_key=True, autoincrement=True)
    full_name = db.Column(db.String(150), nullable=False)
    email = db.Column(db.String(150), nullable=False, unique=True)
    phone_number = db.Column(db.String(20), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(32), nullable=False)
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
    blood_group = db.Column(db.String(10), nullable=False)
    last_donation_date = db.Column(db.Date)
    availability_status = db.Column(
        db.String(32), nullable=False, default="available"
    )
    eligible_status = db.Column(db.String(32), nullable=False, default="eligible")
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    user = db.relationship("User", back_populates="donor")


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


def current_user():
    identity = get_jwt_identity()
    return db.session.get(User, int(identity)) if identity is not None else None


def roles_required(*roles):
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
        "role": user.role,
        "roles": roles,
        "city": user.city,
        "pincode": user.pincode,
    }


def serialize_request(record, viewer_role=None, viewer_user_id=None):
    payload = {
        "id": record.request_id,
        "blood_group": record.blood_group,
        "units": record.required_units,
        "hospital": record.hospital_name,
        "city": record.city,
        "urgency": record.urgency,
        "status": record.request_status,
        "date": record.created_at.date().isoformat() if record.created_at else None,
        "accepted_at": record.accepted_at.isoformat(timespec="seconds") + "Z"
        if record.accepted_at
        else None,
    }
    accepted_donor = record.accepted_donor
    assigned_donor_view = (
        viewer_role in {"donor", "both"}
        and viewer_user_id is not None
        and accepted_donor is not None
        and accepted_donor.user_id == viewer_user_id
    )
    requester_view = (
        viewer_role in {"requester", "both"}
        and viewer_user_id is not None
        and record.requester.user_id == viewer_user_id
    )
    admin_view = viewer_role == "admin"

    if requester_view or admin_view:
        payload.update(patient=record.patient_name, age=record.patient_age)

    if accepted_donor and record.request_status in {"accepted", "completed"}:
        if requester_view or admin_view:
            donor_user = accepted_donor.user
            payload["accepted_donor"] = {
                "name": donor_user.full_name,
                "blood_group": accepted_donor.blood_group,
                "age": accepted_donor.age,
                "city": donor_user.city or "",
                "phone": donor_user.phone_number,
            }
        if assigned_donor_view:
            requester_user = record.requester.user
            payload["attender"] = {
                "name": requester_user.full_name,
                "phone": requester_user.phone_number,
            }
        if admin_view:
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
    if donor.age < 18:
        return False
    if donor.last_donation_date is None:
        return True
    return (today - donor.last_donation_date).days >= DONATION_INTERVAL_DAYS


def email_matching_donors(record, requester_user_id):
    try:
        donors = (
            db.session.query(DonorDetails, User)
            .join(User, User.user_id == DonorDetails.user_id)
            .filter(
                DonorDetails.blood_group == record.blood_group,
                DonorDetails.availability_status == "available",
                User.account_status == "active",
                db.func.lower(User.city) == record.city.strip().lower(),
                User.user_id != requester_user_id,
            )
            .all()
        )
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

    smtp_username = os.getenv("SMTP_USERNAME", "").strip()
    smtp_password = os.getenv("SMTP_PASSWORD", "")
    if not smtp_username or not smtp_password:
        app.logger.warning(
            "SMTP credentials are not configured; skipped email for blood request %s",
            record.request_id,
        )
        return {
            "status": "not_configured",
            "sent": 0,
            "failed": len(recipients),
        }

    smtp_host = os.getenv("SMTP_HOST", "smtp.gmail.com").strip()
    sender = os.getenv("SMTP_FROM", smtp_username).strip()
    try:
        smtp_port = int(os.getenv("SMTP_PORT", "587"))
        smtp_timeout = float(os.getenv("SMTP_TIMEOUT_SECONDS", "10"))
    except ValueError:
        app.logger.error("SMTP_PORT and SMTP_TIMEOUT_SECONDS must be numeric.")
        return {
            "status": "configuration_error",
            "sent": 0,
            "failed": len(recipients),
        }
    if not smtp_host or not sender or not 1 <= smtp_port <= 65535 or smtp_timeout <= 0:
        app.logger.error("SMTP configuration is invalid.")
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
                f"Units requested: {record.required_units}\n"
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
    "You are not eligible to donate yet. You must complete 90 days after your last donation."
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
    if user is not None:
        if role != "requester" or not user_has_role(user, "donor"):
            return jsonify(message="Only a donor can register as a requester."), 403
        if user.requester is not None:
            return jsonify(message="You are already registered as a requester."), 409
    else:
        if not name or not email or not phone or not password:
            return jsonify(message="Name, email, phone and password are required."), 400
        if len(password) < 8:
            return jsonify(message="Password must be at least 8 characters long."), 400
        if User.query.filter_by(email=email).first():
            return jsonify(message="An account with this email already exists."), 409

        user = User(
            full_name=name,
            email=email,
            phone_number=phone,
            password_hash=generate_password_hash(password),
            role=role,
            city=data.get("city"),
            pincode=data.get("pincode"),
        )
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
    data = json_body()
    user = current_user()
    name = str(data.get("name") or "").strip()
    email = normalized_email(data.get("email"))
    phone = str(data.get("phone") or "").strip()
    password = str(data.get("password") or "")
    if user is not None and email != normalized_email(user.email):
        return jsonify(message="Incorrect email address."), 400
    blood_group = str(data.get("blood_group") or "").strip().upper()
    valid_groups = {"A+", "A-", "B+", "B-", "O+", "O-", "AB+", "AB-"}
    try:
        age = int(data.get("age") or 0)
        last_donation = parse_date(data.get("last_donation"), "Last donation date")
    except (TypeError, ValueError) as error:
        return jsonify(message=str(error)), 400

    if not data.get("city") or (
        user is None and (not name or not email or not phone or not password)
    ):
        return jsonify(message="Name, email, phone, password and city are required."), 400
    if user is None and len(password) < 8:
        return jsonify(message="Password must be at least 8 characters long."), 400
    if age < 18:
        return jsonify(message="You must be at least 18 years old to register as a donor."), 400
    if blood_group not in valid_groups:
        return jsonify(message="Select a valid blood group."), 400
    if last_donation and last_donation > date.today():
        return jsonify(message="Last donation date cannot be in the future."), 400
    if user is not None:
        if not user_has_role(user, "requester"):
            return jsonify(message="Only a requester can register as a donor."), 403
        if user.donor is not None:
            return jsonify(message="You are already registered as a donor."), 409
        user.city = str(data["city"]).strip()
    else:
        if User.query.filter_by(email=email).first():
            return jsonify(message="An account with this email already exists."), 409
        user = User(
            full_name=name,
            email=email,
            phone_number=phone,
            password_hash=generate_password_hash(password),
            role="donor",
            city=str(data["city"]).strip(),
            pincode=data.get("pincode"),
        )
    donor = DonorDetails(
        age=age,
        blood_group=blood_group,
        last_donation_date=last_donation,
        availability_status="available" if data.get("available") else "unavailable",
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
        app.logger.exception("Failed to save donor registration to MySQL")
        return jsonify(message="Could not save donor registration to MySQL."), 500
    return jsonify(message="Donor registered successfully.", user=serialize_user(user)), 201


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
        .filter(db.func.lower(db.func.trim(BloodRequest.city)) == donor_city)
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
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Failed to save blood request to MySQL")
        return jsonify(message="Could not save blood request to MySQL."), 500
    serialized_request = serialize_request(
        record, viewer_role="requester", viewer_user_id=user.user_id
    )
    email_notifications = email_matching_donors(record, user.user_id)
    return jsonify(
        message="Blood request created successfully.",
        request=serialized_request,
        email_notifications=email_notifications,
    ), 201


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
        donor = DonorDetails.query.filter_by(user_id=user.user_id).first()
        if donor:
            records_by_id.update(
                (record.request_id, record)
                for record in BloodRequest.query.filter_by(
                    accepted_donor_id=donor.donor_id
                ).all()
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


@app.post("/api/blood-requests/<int:request_id>/accept")
@roles_required("donor")
def accept_request(request_id):
    user = current_user()
    donor = DonorDetails.query.filter_by(user_id=user.user_id).first()
    if donor is None:
        return jsonify(message="Donor profile not found."), 404
    if donor.availability_status != "available":
        return jsonify(message="Mark yourself available before accepting a request."), 400
    if donor.age < 18 or not donor_is_eligible(donor):
        return jsonify(message=INELIGIBLE_MESSAGE), 400

    record = db.session.execute(
        db.select(BloodRequest)
        .where(BloodRequest.request_id == request_id)
        .with_for_update()
    ).scalar_one_or_none()
    if record is None:
        return jsonify(message="Blood request not found."), 404
    if record.request_status != "pending":
        return jsonify(message="This request has already been accepted or is unavailable."), 409
    if record.blood_group != donor.blood_group:
        return jsonify(message="This request does not match your blood group."), 403
    if (record.city or "").strip().lower() != (donor.user.city or "").strip().lower():
        return jsonify(message="This request is only available to donors in the same city."), 403

    record.request_status = "accepted"
    record.accepted_donor_id = donor.donor_id
    record.accepted_at = datetime.utcnow()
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
    if record.request_status != "pending":
        return jsonify(message="Only pending requests can be cancelled."), 409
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
    if user.role != "admin" and not user_has_role(user, "donor"):
        return jsonify(message="You are not authorized to complete this request."), 403
    record = db.session.execute(
        db.select(BloodRequest)
        .where(BloodRequest.request_id == request_id)
        .with_for_update()
    ).scalar_one_or_none()
    if record is None:
        return jsonify(message="Blood request not found."), 404
    donor = db.session.get(DonorDetails, record.accepted_donor_id) if record.accepted_donor_id else None
    if donor is None or record.request_status != "accepted":
        return jsonify(message="Only an accepted request can be marked completed."), 409
    if user.role != "admin" and donor.user_id != user.user_id:
        return jsonify(message="You cannot complete this request."), 403

    completed_date = date.today()
    record.request_status = "completed"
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
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Failed to complete blood request")
        return jsonify(message="Could not complete this blood request."), 500
    return jsonify(
        message="Donation completed.",
        request=serialize_request(record, viewer_role=user.role, viewer_user_id=user.user_id),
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


@app.get("/api/admin/donors")
@roles_required("admin")
def admin_donors():
    donors = DonorDetails.query.order_by(DonorDetails.created_at.desc()).all()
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
