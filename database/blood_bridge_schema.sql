CREATE DATABASE IF NOT EXISTS blood_bridge CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE blood_bridge;

CREATE TABLE IF NOT EXISTS users (
    user_id BIGINT NOT NULL AUTO_INCREMENT,
    full_name VARCHAR(150) NOT NULL,
    email VARCHAR(150) NOT NULL,
    phone_number VARCHAR(20) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    role ENUM('donor', 'requester', 'admin', 'blood_bank', 'medical_officer') NOT NULL,
    gender VARCHAR(32) DEFAULT NULL,
    address VARCHAR(255) DEFAULT NULL,
    city VARCHAR(100) DEFAULT NULL,
    pincode VARCHAR(20) DEFAULT NULL,
    account_status ENUM('active', 'inactive', 'suspended') NOT NULL DEFAULT 'active',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id),
    UNIQUE KEY uq_users_email (email),
    UNIQUE KEY uq_users_phone (phone_number),
    KEY idx_users_role (role),
    KEY idx_users_city (city),
    KEY idx_users_pincode (pincode)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS donor_details (
    donor_id BIGINT NOT NULL AUTO_INCREMENT,
    user_id BIGINT NOT NULL,
    age INT NOT NULL,
    date_of_birth DATE NULL,
    blood_group VARCHAR(10) NOT NULL,
    last_donation_date DATE NULL,
    verification_status VARCHAR(20) NOT NULL DEFAULT 'pending',
    verification_remarks TEXT NULL,
    health_questionnaire JSON NULL,
    identity_document_type VARCHAR(32) NULL,
    identity_document_path VARCHAR(255) NULL,
    medical_certificate_path VARCHAR(255) NULL,
    donor_consent_version VARCHAR(32) NULL,
    donor_consent_at DATETIME NULL,
    availability_status ENUM('available', 'unavailable') NOT NULL DEFAULT 'available',
    eligible_status ENUM('eligible', 'ineligible') NOT NULL DEFAULT 'eligible',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    application_submitted_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (donor_id),
    UNIQUE KEY uq_donor_user (user_id),
    KEY idx_donor_blood_group (blood_group),
    KEY idx_donor_available (availability_status),
    CONSTRAINT fk_donor_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
    CONSTRAINT chk_donor_age_range CHECK (age > 18 AND age < 65)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS requester_details (
    requester_id BIGINT NOT NULL AUTO_INCREMENT,
    user_id BIGINT NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (requester_id),
    UNIQUE KEY uq_requester_user (user_id),
    CONSTRAINT fk_requester_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS hospitals (
    hospital_id BIGINT NOT NULL AUTO_INCREMENT,
    hospital_name VARCHAR(255) NOT NULL,
    district VARCHAR(100) NOT NULL,
    state VARCHAR(100) NULL,
    city VARCHAR(100) NULL,
    locality VARCHAR(150) NULL,
    street VARCHAR(255) NULL,
    address TEXT NULL,
    phone VARCHAR(30) NULL,
    pincode VARCHAR(10) NULL,
    website VARCHAR(255) NULL,
    latitude DECIMAL(10,7) NULL,
    longitude DECIMAL(10,7) NULL,
    osm_id BIGINT NULL,
    osm_type VARCHAR(20) NULL,
    source VARCHAR(50) NOT NULL DEFAULT 'manual',
    verified BOOLEAN NOT NULL DEFAULT FALSE,
    is_active BOOLEAN NOT NULL DEFAULT FALSE,
    review_status VARCHAR(20) NOT NULL DEFAULT 'pending',
    last_synced_at DATETIME NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (hospital_id),
    UNIQUE KEY uq_hospitals_osm_element (osm_type, osm_id),
    KEY idx_hospitals_district (district),
    KEY idx_hospitals_city_name (city, hospital_name),
    KEY idx_hospitals_name (hospital_name),
    KEY idx_hospitals_locality (locality),
    KEY idx_hospitals_osm_id (osm_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS hospital_sync_state (
    city VARCHAR(100) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'never',
    last_attempt_at DATETIME NULL,
    last_synced_at DATETIME NULL,
    last_error TEXT NULL,
    total_discovered INT NOT NULL DEFAULT 0,
    new_hospitals INT NOT NULL DEFAULT 0,
    updated_records INT NOT NULL DEFAULT 0,
    duplicates_skipped INT NOT NULL DEFAULT 0,
    PRIMARY KEY (city)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

INSERT IGNORE INTO hospital_sync_state (city, status)
VALUES ('Mangaluru', 'never');

CREATE TABLE IF NOT EXISTS blood_requests (
    request_id BIGINT NOT NULL AUTO_INCREMENT,
    requester_id BIGINT NULL,
    public_id VARCHAR(43) NULL,
    patient_name VARCHAR(150) NOT NULL,
    patient_age INT NOT NULL,
    patient_gender VARCHAR(32) DEFAULT NULL,
    blood_group VARCHAR(10) NOT NULL,
    required_units INT NOT NULL,
    required_by DATE DEFAULT NULL,
    hospital_id BIGINT NULL,
    hospital_name VARCHAR(200) NOT NULL,
    hospital_address VARCHAR(255) DEFAULT NULL,
    city VARCHAR(100) NOT NULL,
    pincode VARCHAR(20) DEFAULT NULL,
    attender_name VARCHAR(150) DEFAULT NULL,
    attender_phone VARCHAR(20) DEFAULT NULL,
    attender_email VARCHAR(254) DEFAULT NULL,
    purpose VARCHAR(64) DEFAULT NULL,
    notes TEXT DEFAULT NULL,
    urgency ENUM('low', 'medium', 'high') NOT NULL DEFAULT 'medium',
    request_status ENUM('pending', 'accepted', 'completed', 'cancelled') NOT NULL DEFAULT 'pending',
    accepted_donor_id BIGINT NULL,
    accepted_at DATETIME NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (request_id),
    UNIQUE KEY uq_blood_requests_public_id (public_id),
    KEY idx_blood_requests_status (request_status),
    KEY idx_blood_requests_city (city),
    KEY idx_blood_requests_group (blood_group),
    KEY idx_blood_requests_pincode (pincode),
    KEY ix_blood_requests_hospital_id (hospital_id),
    KEY idx_blood_requests_requester (requester_id),
    KEY idx_blood_requests_donor (accepted_donor_id),
    CONSTRAINT fk_request_requester FOREIGN KEY (requester_id) REFERENCES requester_details(requester_id) ON DELETE CASCADE,
    CONSTRAINT fk_request_donor FOREIGN KEY (accepted_donor_id) REFERENCES donor_details(donor_id) ON DELETE SET NULL,
    CONSTRAINT chk_req_units CHECK (required_units > 0),
    CONSTRAINT chk_req_age CHECK (patient_age > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS blood_request_donors (
    request_id BIGINT NOT NULL,
    donor_id BIGINT NOT NULL,
    accepted_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at DATETIME NULL,
    response_status VARCHAR(24) NOT NULL DEFAULT 'accepted',
    notified_at DATETIME NULL,
    acceptance_email_sent_at DATETIME NULL,
    PRIMARY KEY (request_id, donor_id),
    KEY idx_blood_request_donors_donor (donor_id),
    CONSTRAINT fk_request_donor_match_request FOREIGN KEY (request_id) REFERENCES blood_requests(request_id) ON DELETE CASCADE,
    CONSTRAINT fk_request_donor_match_donor FOREIGN KEY (donor_id) REFERENCES donor_details(donor_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS public_request_rate_limits (
    client_key VARCHAR(64) NOT NULL,
    window_start DATETIME NOT NULL,
    request_count INT NOT NULL DEFAULT 0,
    PRIMARY KEY (client_key, window_start),
    KEY idx_public_request_rate_limits_window (window_start)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS blood_request_email_otps (
    email VARCHAR(254) NOT NULL,
    challenge_id VARCHAR(43) NOT NULL,
    code_hash CHAR(64) NOT NULL,
    expires_at DATETIME NOT NULL,
    attempt_count INT NOT NULL DEFAULT 0,
    last_sent_at DATETIME NOT NULL,
    verified_at DATETIME NULL,
    consumed_at DATETIME NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (email),
    UNIQUE KEY uq_blood_request_email_otps_challenge (challenge_id),
    KEY idx_blood_request_email_otps_expiry (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS blood_request_tracking_otps (
    tracking_otp_id BIGINT NOT NULL AUTO_INCREMENT,
    phone VARCHAR(20) NOT NULL,
    email VARCHAR(254) NULL,
    challenge_id VARCHAR(43) NOT NULL,
    code_hash CHAR(64) NOT NULL,
    expires_at DATETIME NOT NULL,
    attempt_count INT NOT NULL DEFAULT 0,
    last_sent_at DATETIME NOT NULL,
    verified_at DATETIME NULL,
    consumed_at DATETIME NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (tracking_otp_id),
    UNIQUE KEY uq_blood_request_tracking_otps_challenge (challenge_id),
    KEY idx_blood_request_tracking_otps_phone (phone),
    KEY idx_blood_request_tracking_otps_expiry (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS blood_request_reraises (
    reraise_id BIGINT NOT NULL AUTO_INCREMENT,
    request_id BIGINT NOT NULL,
    requester_user_id BIGINT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    notification_count INT NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (reraise_id),
    UNIQUE KEY uq_blood_request_reraise_key (idempotency_key),
    KEY idx_blood_request_reraises_request (request_id),
    CONSTRAINT fk_blood_request_reraise_request FOREIGN KEY (request_id) REFERENCES blood_requests(request_id) ON DELETE CASCADE,
    CONSTRAINT fk_blood_request_reraise_user FOREIGN KEY (requester_user_id) REFERENCES users(user_id) ON DELETE CASCADE,
    CONSTRAINT chk_blood_request_reraise_count CHECK (notification_count >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

ALTER TABLE blood_request_reraises
    MODIFY COLUMN requester_user_id BIGINT NULL;

ALTER TABLE blood_request_donors
    ADD COLUMN IF NOT EXISTS response_status VARCHAR(24) NOT NULL DEFAULT 'accepted';

ALTER TABLE blood_request_donors
    ADD COLUMN IF NOT EXISTS notified_at DATETIME NULL;

ALTER TABLE blood_request_donors
    ADD COLUMN IF NOT EXISTS acceptance_email_sent_at DATETIME NULL;

ALTER TABLE blood_requests
    ADD COLUMN IF NOT EXISTS public_id VARCHAR(43) NULL;

ALTER TABLE blood_requests
    ADD COLUMN IF NOT EXISTS patient_gender VARCHAR(32) NULL;

ALTER TABLE blood_requests
    ADD COLUMN IF NOT EXISTS required_by DATE NULL;

ALTER TABLE blood_requests
    ADD COLUMN IF NOT EXISTS hospital_id BIGINT NULL;

ALTER TABLE blood_requests
    ADD COLUMN IF NOT EXISTS hospital_address VARCHAR(255) NULL;

ALTER TABLE blood_requests
    ADD COLUMN IF NOT EXISTS attender_name VARCHAR(150) NULL;

ALTER TABLE blood_requests
    ADD COLUMN IF NOT EXISTS attender_phone VARCHAR(20) NULL;

ALTER TABLE blood_requests
    ADD COLUMN IF NOT EXISTS attender_email VARCHAR(254) NULL;

ALTER TABLE blood_requests
    ADD COLUMN IF NOT EXISTS purpose VARCHAR(64) NULL;

ALTER TABLE blood_requests
    ADD COLUMN IF NOT EXISTS notes TEXT NULL;

ALTER TABLE blood_requests
    MODIFY COLUMN requester_id BIGINT NULL;

SET @public_id_index_exists = (
    SELECT COUNT(1)
    FROM information_schema.statistics
    WHERE table_schema = DATABASE()
      AND table_name = 'blood_requests'
      AND index_name = 'uq_blood_requests_public_id'
);
SET @public_id_index_sql = IF(
    @public_id_index_exists = 0,
    'CREATE UNIQUE INDEX uq_blood_requests_public_id ON blood_requests (public_id)',
    'SELECT 1'
);
PREPARE public_id_index_stmt FROM @public_id_index_sql;
EXECUTE public_id_index_stmt;
DEALLOCATE PREPARE public_id_index_stmt;

CREATE TABLE IF NOT EXISTS blood_banks (
    blood_bank_id BIGINT NOT NULL AUTO_INCREMENT,
    blood_bank_name VARCHAR(150) NOT NULL,
    address VARCHAR(255) NOT NULL,
    city VARCHAR(100) NOT NULL,
    pincode VARCHAR(20) DEFAULT NULL,
    contact_number VARCHAR(20) NOT NULL,
    email VARCHAR(150) NOT NULL,
    latitude DECIMAL(10,7) NULL,
    longitude DECIMAL(10,7) NULL,
    associated_hospital_id BIGINT NULL,
    inside_hospital_premises BOOLEAN NOT NULL DEFAULT FALSE,
    status ENUM('active', 'inactive') NOT NULL DEFAULT 'active',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (blood_bank_id),
    UNIQUE KEY uq_blood_bank_email (email),
    KEY idx_blood_bank_city (city),
    KEY idx_blood_bank_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

ALTER TABLE blood_banks
    ADD COLUMN IF NOT EXISTS latitude DECIMAL(10,7) NULL;
ALTER TABLE blood_banks
    ADD COLUMN IF NOT EXISTS longitude DECIMAL(10,7) NULL;
ALTER TABLE blood_banks
    ADD COLUMN IF NOT EXISTS associated_hospital_id BIGINT NULL;
ALTER TABLE blood_banks
    ADD COLUMN IF NOT EXISTS inside_hospital_premises BOOLEAN NOT NULL DEFAULT FALSE;

CREATE TABLE IF NOT EXISTS blood_bank_stock (
    stock_id BIGINT NOT NULL AUTO_INCREMENT,
    blood_bank_id BIGINT NOT NULL,
    blood_group VARCHAR(10) NOT NULL,
    available_units INT NOT NULL DEFAULT 0,
    last_updated DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (stock_id),
    UNIQUE KEY uq_bank_group_stock (blood_bank_id, blood_group),
    KEY idx_stock_group (blood_group),
    CONSTRAINT fk_stock_bank FOREIGN KEY (blood_bank_id) REFERENCES blood_banks(blood_bank_id) ON DELETE CASCADE,
    CONSTRAINT chk_stock_units CHECK (available_units >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS road_distance_cache (
    cache_id BIGINT NOT NULL AUTO_INCREMENT,
    hospital_id BIGINT NOT NULL,
    bank_key VARCHAR(255) NOT NULL,
    origin_latitude DECIMAL(10,7) NOT NULL,
    origin_longitude DECIMAL(10,7) NOT NULL,
    destination_latitude DECIMAL(10,7) NOT NULL,
    destination_longitude DECIMAL(10,7) NOT NULL,
    distance_meters INT NOT NULL,
    cached_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at DATETIME NOT NULL,
    PRIMARY KEY (cache_id),
    UNIQUE KEY uq_road_distance_hospital_bank (hospital_id, bank_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS osm_geocode_cache (
    query_hash VARCHAR(64) NOT NULL,
    latitude DECIMAL(10,7) NULL,
    longitude DECIMAL(10,7) NULL,
    checked_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at DATETIME NOT NULL,
    PRIMARY KEY (query_hash)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS donation_history (
    donation_id BIGINT NOT NULL AUTO_INCREMENT,
    donor_id BIGINT NOT NULL,
    blood_group VARCHAR(10) NOT NULL,
    donation_date DATE NOT NULL,
    hospital_name VARCHAR(200) NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (donation_id),
    KEY idx_donation_date (donation_date),
    KEY idx_donation_donor (donor_id),
    CONSTRAINT fk_donation_donor FOREIGN KEY (donor_id) REFERENCES donor_details(donor_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS notifications (
    notification_id BIGINT NOT NULL AUTO_INCREMENT,
    user_id BIGINT NOT NULL,
    request_id BIGINT NULL,
    message TEXT NOT NULL,
    notification_type VARCHAR(50) NOT NULL,
    is_read TINYINT(1) NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (notification_id),
    KEY idx_notifications_user (user_id),
    KEY idx_notifications_request (request_id),
    KEY idx_notifications_read (is_read),
    CONSTRAINT fk_notification_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
    CONSTRAINT fk_notification_request FOREIGN KEY (request_id) REFERENCES blood_requests(request_id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS device_tokens (
    token_id BIGINT NOT NULL AUTO_INCREMENT,
    user_id BIGINT NOT NULL,
    fcm_token VARCHAR(255) NOT NULL,
    device_type VARCHAR(50) NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (token_id),
    UNIQUE KEY uq_device_tokens_user_token (user_id, fcm_token),
    CONSTRAINT fk_device_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

ALTER TABLE donor_details
    ADD COLUMN IF NOT EXISTS date_of_birth DATE NULL AFTER age;

ALTER TABLE donor_details
    ADD COLUMN IF NOT EXISTS verification_status VARCHAR(20) NOT NULL DEFAULT 'accepted'
        AFTER last_donation_date;

ALTER TABLE donor_details
    ADD COLUMN IF NOT EXISTS verification_remarks TEXT NULL AFTER verification_status;

ALTER TABLE donor_details
    ADD COLUMN IF NOT EXISTS health_questionnaire JSON NULL AFTER verification_remarks;

ALTER TABLE donor_details
    ADD COLUMN IF NOT EXISTS identity_document_type VARCHAR(32) NULL
        AFTER health_questionnaire;

ALTER TABLE donor_details
    ADD COLUMN IF NOT EXISTS identity_document_path VARCHAR(255) NULL
        AFTER identity_document_type;

ALTER TABLE donor_details
    ADD COLUMN IF NOT EXISTS medical_certificate_path VARCHAR(255) NULL
        AFTER identity_document_path;

ALTER TABLE donor_details
    ADD COLUMN IF NOT EXISTS application_submitted_at DATETIME NOT NULL
        DEFAULT CURRENT_TIMESTAMP;

ALTER TABLE donor_details
    ADD COLUMN IF NOT EXISTS donor_consent_version VARCHAR(32) NULL
        AFTER medical_certificate_path;

ALTER TABLE donor_details
    ADD COLUMN IF NOT EXISTS donor_consent_at DATETIME NULL
        AFTER donor_consent_version;

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS gender VARCHAR(32) NULL AFTER phone_number;

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS address VARCHAR(255) NULL AFTER gender;

ALTER TABLE donor_details
    MODIFY COLUMN verification_status VARCHAR(20) NOT NULL DEFAULT 'pending';

ALTER TABLE users
    MODIFY COLUMN role ENUM(
        'donor',
        'requester',
        'admin',
        'blood_bank',
        'medical_officer'
    ) NOT NULL;

SET @phone_index_exists = (
    SELECT COUNT(1)
    FROM information_schema.statistics
    WHERE table_schema = DATABASE()
      AND table_name = 'users'
      AND index_name = 'uq_users_phone'
);
SET @phone_index_sql = IF(
    @phone_index_exists = 0,
    'ALTER TABLE users ADD UNIQUE KEY uq_users_phone (phone_number)',
    'SELECT 1'
);
PREPARE phone_index_stmt FROM @phone_index_sql;
EXECUTE phone_index_stmt;
DEALLOCATE PREPARE phone_index_stmt;

SET @donor_age_check_exists = (
    SELECT COUNT(1)
    FROM information_schema.table_constraints
    WHERE constraint_schema = DATABASE()
      AND table_name = 'donor_details'
      AND constraint_name = 'chk_donor_age_range'
      AND constraint_type = 'CHECK'
);
SET @donor_age_check_sql = IF(
    @donor_age_check_exists = 0,
    'ALTER TABLE donor_details ADD CONSTRAINT chk_donor_age_range CHECK (age > 18 AND age < 65)',
    'SELECT 1'
);
PREPARE donor_age_check_stmt FROM @donor_age_check_sql;
EXECUTE donor_age_check_stmt;
DEALLOCATE PREPARE donor_age_check_stmt;
