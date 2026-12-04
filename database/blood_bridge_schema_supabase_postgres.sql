-- PostgreSQL/Supabase schema for Blood Bridge
-- Run this in the Supabase SQL Editor (the public schema).

BEGIN;

DO $$ BEGIN
    CREATE TYPE user_role AS ENUM ('donor', 'requester', 'admin', 'blood_bank', 'medical_officer');
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    CREATE TYPE account_status AS ENUM ('active', 'inactive', 'suspended');
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    CREATE TYPE availability_status AS ENUM ('available', 'unavailable');
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    CREATE TYPE eligible_status AS ENUM ('eligible', 'ineligible');
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    CREATE TYPE urgency_level AS ENUM ('low', 'medium', 'high');
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    CREATE TYPE request_status AS ENUM ('pending', 'accepted', 'completed', 'cancelled', 'satisfied');
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    CREATE TYPE bank_status AS ENUM ('active', 'inactive');
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

CREATE TABLE IF NOT EXISTS users (
    user_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    full_name VARCHAR(150) NOT NULL,
    email VARCHAR(150) NOT NULL,
    phone_number VARCHAR(20) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    role user_role NOT NULL,
    gender VARCHAR(32),
    address VARCHAR(255),
    city VARCHAR(100),
    pincode VARCHAR(20),
    account_status account_status NOT NULL DEFAULT 'active',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_users_email UNIQUE (email),
    CONSTRAINT uq_users_phone UNIQUE (phone_number)
);

CREATE TABLE IF NOT EXISTS donor_details (
    donor_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL,
    age INTEGER NOT NULL,
    date_of_birth DATE,
    blood_group VARCHAR(10) NOT NULL,
    last_donation_date DATE,
    verification_status VARCHAR(20) NOT NULL DEFAULT 'pending',
    verification_remarks TEXT,
    health_questionnaire JSONB,
    identity_document_type VARCHAR(32),
    identity_document_path VARCHAR(255),
    medical_certificate_path VARCHAR(255),
    donor_consent_version VARCHAR(32),
    donor_consent_at TIMESTAMP,
    availability_status availability_status NOT NULL DEFAULT 'available',
    eligible_status eligible_status NOT NULL DEFAULT 'eligible',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    application_submitted_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_donor_user UNIQUE (user_id),
    CONSTRAINT fk_donor_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
    CONSTRAINT chk_donor_age_range CHECK (age > 18 AND age < 65)
);

CREATE TABLE IF NOT EXISTS requester_details (
    requester_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_requester_user UNIQUE (user_id),
    CONSTRAINT fk_requester_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS hospitals (
    hospital_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    hospital_name VARCHAR(255) NOT NULL,
    district VARCHAR(100) NOT NULL,
    state VARCHAR(100),
    city VARCHAR(100),
    locality VARCHAR(150),
    street VARCHAR(255),
    address TEXT,
    phone VARCHAR(30),
    pincode VARCHAR(10),
    website VARCHAR(255),
    latitude DECIMAL(10,7),
    longitude DECIMAL(10,7),
    osm_id BIGINT,
    osm_type VARCHAR(20),
    source VARCHAR(50) NOT NULL DEFAULT 'manual',
    verified BOOLEAN NOT NULL DEFAULT FALSE,
    is_active BOOLEAN NOT NULL DEFAULT FALSE,
    review_status VARCHAR(20) NOT NULL DEFAULT 'pending',
    last_synced_at TIMESTAMP,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_hospitals_osm_element UNIQUE (osm_type, osm_id)
);

CREATE TABLE IF NOT EXISTS hospital_sync_state (
    city VARCHAR(100) PRIMARY KEY,
    status VARCHAR(20) NOT NULL DEFAULT 'never',
    last_attempt_at TIMESTAMP,
    last_synced_at TIMESTAMP,
    last_error TEXT,
    total_discovered INTEGER NOT NULL DEFAULT 0,
    new_hospitals INTEGER NOT NULL DEFAULT 0,
    updated_records INTEGER NOT NULL DEFAULT 0,
    duplicates_skipped INTEGER NOT NULL DEFAULT 0
);

INSERT INTO hospital_sync_state (city, status)
VALUES ('Mangaluru', 'never')
ON CONFLICT (city) DO NOTHING;

CREATE TABLE IF NOT EXISTS blood_requests (
    request_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    requester_id BIGINT,
    public_id VARCHAR(43),
    patient_name VARCHAR(150) NOT NULL,
    patient_age INTEGER NOT NULL,
    patient_gender VARCHAR(32),
    blood_group VARCHAR(10) NOT NULL,
    required_units INTEGER NOT NULL,
    required_by DATE,
    hospital_id BIGINT,
    hospital_name VARCHAR(200) NOT NULL,
    hospital_address VARCHAR(255),
    city VARCHAR(100) NOT NULL,
    pincode VARCHAR(20),
    attender_name VARCHAR(150),
    attender_phone VARCHAR(20),
    attender_email VARCHAR(254),
    purpose VARCHAR(64),
    notes TEXT,
    urgency urgency_level NOT NULL DEFAULT 'medium',
    request_status request_status NOT NULL DEFAULT 'pending',
    accepted_donor_id BIGINT,
    accepted_at TIMESTAMP,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_blood_requests_public_id UNIQUE (public_id),
    CONSTRAINT fk_request_requester FOREIGN KEY (requester_id) REFERENCES requester_details(requester_id) ON DELETE CASCADE,
    CONSTRAINT fk_request_donor FOREIGN KEY (accepted_donor_id) REFERENCES donor_details(donor_id) ON DELETE SET NULL,
    CONSTRAINT fk_request_hospital FOREIGN KEY (hospital_id) REFERENCES hospitals(hospital_id) ON DELETE SET NULL,
    CONSTRAINT chk_req_units CHECK (required_units > 0),
    CONSTRAINT chk_req_age CHECK (patient_age > 0)
);

ALTER TABLE blood_requests
ADD COLUMN IF NOT EXISTS hospital_id BIGINT;

ALTER TABLE blood_requests
ADD COLUMN IF NOT EXISTS fulfillment_path VARCHAR(20);

DO $$ BEGIN
    ALTER TABLE blood_requests
    ADD CONSTRAINT fk_request_hospital
    FOREIGN KEY (hospital_id) REFERENCES hospitals(hospital_id) ON DELETE SET NULL;
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

CREATE TABLE IF NOT EXISTS blood_request_donors (
    request_id BIGINT NOT NULL,
    donor_id BIGINT NOT NULL,
    accepted_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TIMESTAMP,
    response_status VARCHAR(24) NOT NULL DEFAULT 'accepted',
    notified_at TIMESTAMP,
    acceptance_email_sent_at TIMESTAMP,
    PRIMARY KEY (request_id, donor_id),
    CONSTRAINT fk_request_donor_match_request FOREIGN KEY (request_id) REFERENCES blood_requests(request_id) ON DELETE CASCADE,
    CONSTRAINT fk_request_donor_match_donor FOREIGN KEY (donor_id) REFERENCES donor_details(donor_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS public_request_rate_limits (
    client_key VARCHAR(64) NOT NULL,
    window_start TIMESTAMP NOT NULL,
    request_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (client_key, window_start)
);

CREATE TABLE IF NOT EXISTS blood_request_email_otps (
    email VARCHAR(254) NOT NULL PRIMARY KEY,
    challenge_id VARCHAR(43) NOT NULL,
    code_hash CHAR(64) NOT NULL,
    expires_at TIMESTAMP NOT NULL,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    last_sent_at TIMESTAMP NOT NULL,
    verified_at TIMESTAMP,
    consumed_at TIMESTAMP,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_blood_request_email_otps_challenge UNIQUE (challenge_id)
);

CREATE TABLE IF NOT EXISTS blood_request_tracking_otps (
    tracking_otp_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    phone VARCHAR(20) NOT NULL,
    email VARCHAR(254),
    challenge_id VARCHAR(43) NOT NULL,
    code_hash CHAR(64) NOT NULL,
    expires_at TIMESTAMP NOT NULL,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    last_sent_at TIMESTAMP NOT NULL,
    verified_at TIMESTAMP,
    consumed_at TIMESTAMP,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_blood_request_tracking_otps_challenge UNIQUE (challenge_id)
);

CREATE TABLE IF NOT EXISTS blood_request_reraises (
    reraise_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    request_id BIGINT NOT NULL,
    requester_user_id BIGINT,
    idempotency_key VARCHAR(128) NOT NULL,
    notification_count INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_blood_request_reraise_key UNIQUE (idempotency_key),
    CONSTRAINT fk_blood_request_reraise_request FOREIGN KEY (request_id) REFERENCES blood_requests(request_id) ON DELETE CASCADE,
    CONSTRAINT fk_blood_request_reraise_user FOREIGN KEY (requester_user_id) REFERENCES users(user_id) ON DELETE CASCADE,
    CONSTRAINT chk_blood_request_reraise_count CHECK (notification_count >= 0)
);

CREATE TABLE IF NOT EXISTS blood_banks (
    blood_bank_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    blood_bank_name VARCHAR(150) NOT NULL,
    address VARCHAR(255) NOT NULL,
    city VARCHAR(100) NOT NULL,
    pincode VARCHAR(20),
    contact_number VARCHAR(20) NOT NULL,
    email VARCHAR(150) NOT NULL,
    latitude DECIMAL(10,7),
    longitude DECIMAL(10,7),
    associated_hospital_id BIGINT,
    inside_hospital_premises BOOLEAN NOT NULL DEFAULT FALSE,
    status bank_status NOT NULL DEFAULT 'active',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_blood_bank_email UNIQUE (email)
);

ALTER TABLE blood_banks
ADD COLUMN IF NOT EXISTS latitude DECIMAL(10,7);

ALTER TABLE blood_banks
ADD COLUMN IF NOT EXISTS longitude DECIMAL(10,7);

ALTER TABLE blood_banks
ADD COLUMN IF NOT EXISTS associated_hospital_id BIGINT;

ALTER TABLE blood_banks
ADD COLUMN IF NOT EXISTS inside_hospital_premises BOOLEAN NOT NULL DEFAULT FALSE;

CREATE TABLE IF NOT EXISTS blood_bank_stock (
    stock_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    blood_bank_id BIGINT NOT NULL,
    blood_group VARCHAR(10) NOT NULL,
    available_units INTEGER NOT NULL DEFAULT 0,
    last_updated TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_bank_group_stock UNIQUE (blood_bank_id, blood_group),
    CONSTRAINT fk_stock_bank FOREIGN KEY (blood_bank_id) REFERENCES blood_banks(blood_bank_id) ON DELETE CASCADE,
    CONSTRAINT chk_stock_units CHECK (available_units >= 0)
);

CREATE TABLE IF NOT EXISTS road_distance_cache (
    cache_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    hospital_id BIGINT NOT NULL,
    bank_key VARCHAR(255) NOT NULL,
    origin_latitude DECIMAL(10,7) NOT NULL,
    origin_longitude DECIMAL(10,7) NOT NULL,
    destination_latitude DECIMAL(10,7) NOT NULL,
    destination_longitude DECIMAL(10,7) NOT NULL,
    distance_meters INTEGER NOT NULL,
    cached_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMP NOT NULL,
    CONSTRAINT uq_road_distance_hospital_bank UNIQUE (hospital_id, bank_key)
);

CREATE TABLE IF NOT EXISTS osm_geocode_cache (
    query_hash VARCHAR(64) PRIMARY KEY,
    latitude DECIMAL(10,7),
    longitude DECIMAL(10,7),
    checked_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMP NOT NULL
);

CREATE TABLE IF NOT EXISTS donation_history (
    donation_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    donor_id BIGINT NOT NULL,
    blood_group VARCHAR(10) NOT NULL,
    donation_date DATE NOT NULL,
    hospital_name VARCHAR(200) NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_donation_donor FOREIGN KEY (donor_id) REFERENCES donor_details(donor_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS notifications (
    notification_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL,
    request_id BIGINT,
    message TEXT NOT NULL,
    notification_type VARCHAR(50) NOT NULL,
    is_read BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_notification_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
    CONSTRAINT fk_notification_request FOREIGN KEY (request_id) REFERENCES blood_requests(request_id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS device_tokens (
    token_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL,
    fcm_token VARCHAR(255) NOT NULL,
    device_type VARCHAR(50) NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_device_tokens_user_token UNIQUE (user_id, fcm_token),
    CONSTRAINT fk_device_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_users_role ON users(role);
CREATE INDEX IF NOT EXISTS idx_users_city ON users(city);
CREATE INDEX IF NOT EXISTS idx_users_pincode ON users(pincode);
CREATE INDEX IF NOT EXISTS idx_hospitals_district ON hospitals(district);
CREATE INDEX IF NOT EXISTS idx_hospitals_city_name ON hospitals(city, hospital_name);
CREATE INDEX IF NOT EXISTS idx_hospitals_name ON hospitals(hospital_name);
CREATE INDEX IF NOT EXISTS idx_hospitals_locality ON hospitals(locality);
CREATE INDEX IF NOT EXISTS idx_hospitals_osm_id ON hospitals(osm_id);
CREATE INDEX IF NOT EXISTS idx_donor_blood_group ON donor_details(blood_group);
CREATE INDEX IF NOT EXISTS idx_donor_available ON donor_details(availability_status);
CREATE INDEX IF NOT EXISTS idx_blood_requests_status ON blood_requests(request_status);
CREATE INDEX IF NOT EXISTS idx_blood_requests_city ON blood_requests(city);
CREATE INDEX IF NOT EXISTS idx_blood_requests_group ON blood_requests(blood_group);
CREATE INDEX IF NOT EXISTS idx_blood_requests_pincode ON blood_requests(pincode);
CREATE INDEX IF NOT EXISTS idx_blood_requests_hospital ON blood_requests(hospital_id);
CREATE INDEX IF NOT EXISTS idx_blood_requests_requester ON blood_requests(requester_id);
CREATE INDEX IF NOT EXISTS idx_blood_requests_donor ON blood_requests(accepted_donor_id);
CREATE INDEX IF NOT EXISTS idx_blood_request_donors_donor ON blood_request_donors(donor_id);
CREATE INDEX IF NOT EXISTS idx_public_request_rate_limits_window ON public_request_rate_limits(window_start);
CREATE INDEX IF NOT EXISTS idx_blood_request_email_otps_expiry ON blood_request_email_otps(expires_at);
CREATE INDEX IF NOT EXISTS idx_blood_request_tracking_otps_phone ON blood_request_tracking_otps(phone);
CREATE INDEX IF NOT EXISTS idx_blood_request_tracking_otps_expiry ON blood_request_tracking_otps(expires_at);
CREATE INDEX IF NOT EXISTS idx_blood_request_reraises_request ON blood_request_reraises(request_id);
CREATE INDEX IF NOT EXISTS idx_blood_bank_city ON blood_banks(city);
CREATE INDEX IF NOT EXISTS idx_blood_bank_status ON blood_banks(status);
CREATE INDEX IF NOT EXISTS idx_stock_group ON blood_bank_stock(blood_group);
CREATE INDEX IF NOT EXISTS idx_donation_date ON donation_history(donation_date);
CREATE INDEX IF NOT EXISTS idx_donation_donor ON donation_history(donor_id);
CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id);
CREATE INDEX IF NOT EXISTS idx_notifications_request ON notifications(request_id);
CREATE INDEX IF NOT EXISTS idx_notifications_read ON notifications(is_read);

CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = CURRENT_TIMESTAMP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS set_users_updated_at ON users;
CREATE TRIGGER set_users_updated_at
BEFORE UPDATE ON users
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS set_donor_details_updated_at ON donor_details;
CREATE TRIGGER set_donor_details_updated_at
BEFORE UPDATE ON donor_details
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS set_hospitals_updated_at ON hospitals;
CREATE TRIGGER set_hospitals_updated_at
BEFORE UPDATE ON hospitals
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS set_blood_requests_updated_at ON blood_requests;
CREATE TRIGGER set_blood_requests_updated_at
BEFORE UPDATE ON blood_requests
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE OR REPLACE FUNCTION set_last_updated()
RETURNS TRIGGER AS $$
BEGIN
    NEW.last_updated = CURRENT_TIMESTAMP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS set_blood_bank_stock_updated_at ON blood_bank_stock;
CREATE TRIGGER set_blood_bank_stock_updated_at
BEFORE UPDATE ON blood_bank_stock
FOR EACH ROW EXECUTE FUNCTION set_last_updated();

COMMIT;
