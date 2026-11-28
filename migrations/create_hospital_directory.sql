-- Additive, rerunnable schema update. No existing hospital or request rows are deleted.
-- No request foreign key is added, so legacy request rows remain compatible.
USE blood_bridge;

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
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    last_synced_at DATETIME NULL,
    PRIMARY KEY (hospital_id),
    UNIQUE KEY uq_hospitals_osm_element (osm_type, osm_id),
    KEY idx_hospitals_district (district),
    KEY idx_hospitals_name (hospital_name),
    KEY idx_hospitals_locality (locality),
    KEY idx_hospitals_osm_id (osm_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

ALTER TABLE hospitals
    ADD COLUMN IF NOT EXISTS hospital_name VARCHAR(255) NULL;
ALTER TABLE hospitals
    ADD COLUMN IF NOT EXISTS district VARCHAR(100) NULL;
ALTER TABLE hospitals
    ADD COLUMN IF NOT EXISTS state VARCHAR(100) NULL;
ALTER TABLE hospitals
    ADD COLUMN IF NOT EXISTS city VARCHAR(100) NULL;
ALTER TABLE hospitals
    ADD COLUMN IF NOT EXISTS locality VARCHAR(150) NULL;
ALTER TABLE hospitals
    ADD COLUMN IF NOT EXISTS street VARCHAR(255) NULL;
ALTER TABLE hospitals
    ADD COLUMN IF NOT EXISTS address TEXT NULL;
ALTER TABLE hospitals
    ADD COLUMN IF NOT EXISTS phone VARCHAR(30) NULL;
ALTER TABLE hospitals
    ADD COLUMN IF NOT EXISTS pincode VARCHAR(10) NULL;
ALTER TABLE hospitals
    ADD COLUMN IF NOT EXISTS website VARCHAR(255) NULL;
ALTER TABLE hospitals
    ADD COLUMN IF NOT EXISTS latitude DECIMAL(10,7) NULL;
ALTER TABLE hospitals
    ADD COLUMN IF NOT EXISTS longitude DECIMAL(10,7) NULL;
ALTER TABLE hospitals
    ADD COLUMN IF NOT EXISTS osm_id BIGINT NULL;
ALTER TABLE hospitals
    ADD COLUMN IF NOT EXISTS osm_type VARCHAR(20) NULL;
ALTER TABLE hospitals
    ADD COLUMN IF NOT EXISTS source VARCHAR(50) NULL;
ALTER TABLE hospitals
    ADD COLUMN IF NOT EXISTS verified BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE hospitals
    ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE hospitals
    ADD COLUMN IF NOT EXISTS review_status VARCHAR(20) NOT NULL DEFAULT 'pending';
ALTER TABLE hospitals
    ADD COLUMN IF NOT EXISTS created_at DATETIME NULL;
ALTER TABLE hospitals
    ADD COLUMN IF NOT EXISTS updated_at DATETIME NULL;
ALTER TABLE hospitals
    ADD COLUMN IF NOT EXISTS last_synced_at DATETIME NULL;

SET @hospital_index_exists = (
    SELECT COUNT(1) FROM information_schema.statistics
    WHERE table_schema = DATABASE()
      AND table_name = 'hospitals'
      AND index_name = 'uq_hospitals_osm_element'
);
SET @hospital_index_sql = IF(
    @hospital_index_exists = 0,
    'CREATE UNIQUE INDEX uq_hospitals_osm_element ON hospitals (osm_type, osm_id)',
    'SELECT 1'
);
PREPARE hospital_index_statement FROM @hospital_index_sql;
EXECUTE hospital_index_statement;
DEALLOCATE PREPARE hospital_index_statement;

SET @hospital_index_exists = (
    SELECT COUNT(1) FROM information_schema.statistics
    WHERE table_schema = DATABASE()
      AND table_name = 'hospitals'
      AND index_name = 'idx_hospitals_city_name'
);
SET @hospital_index_sql = IF(
    @hospital_index_exists = 0,
    'CREATE INDEX idx_hospitals_city_name ON hospitals (city, hospital_name)',
    'SELECT 1'
);
PREPARE hospital_index_statement FROM @hospital_index_sql;
EXECUTE hospital_index_statement;
DEALLOCATE PREPARE hospital_index_statement;

SET @hospital_index_exists = (
    SELECT COUNT(1) FROM information_schema.statistics
    WHERE table_schema = DATABASE()
      AND table_name = 'hospitals'
      AND index_name = 'idx_hospitals_district'
);
SET @hospital_index_sql = IF(
    @hospital_index_exists = 0,
    'CREATE INDEX idx_hospitals_district ON hospitals (district)',
    'SELECT 1'
);
PREPARE hospital_index_statement FROM @hospital_index_sql;
EXECUTE hospital_index_statement;
DEALLOCATE PREPARE hospital_index_statement;

SET @hospital_index_exists = (
    SELECT COUNT(1) FROM information_schema.statistics
    WHERE table_schema = DATABASE()
      AND table_name = 'hospitals'
      AND index_name = 'idx_hospitals_name'
);
SET @hospital_index_sql = IF(
    @hospital_index_exists = 0,
    'CREATE INDEX idx_hospitals_name ON hospitals (hospital_name)',
    'SELECT 1'
);
PREPARE hospital_index_statement FROM @hospital_index_sql;
EXECUTE hospital_index_statement;
DEALLOCATE PREPARE hospital_index_statement;

SET @hospital_index_exists = (
    SELECT COUNT(1) FROM information_schema.statistics
    WHERE table_schema = DATABASE()
      AND table_name = 'hospitals'
      AND index_name = 'idx_hospitals_locality'
);
SET @hospital_index_sql = IF(
    @hospital_index_exists = 0,
    'CREATE INDEX idx_hospitals_locality ON hospitals (locality)',
    'SELECT 1'
);
PREPARE hospital_index_statement FROM @hospital_index_sql;
EXECUTE hospital_index_statement;
DEALLOCATE PREPARE hospital_index_statement;

SET @hospital_index_exists = (
    SELECT COUNT(1) FROM information_schema.statistics
    WHERE table_schema = DATABASE()
      AND table_name = 'hospitals'
      AND index_name = 'idx_hospitals_osm_id'
);
SET @hospital_index_sql = IF(
    @hospital_index_exists = 0,
    'CREATE INDEX idx_hospitals_osm_id ON hospitals (osm_id)',
    'SELECT 1'
);
PREPARE hospital_index_statement FROM @hospital_index_sql;
EXECUTE hospital_index_statement;
DEALLOCATE PREPARE hospital_index_statement;

ALTER TABLE blood_requests
    ADD COLUMN IF NOT EXISTS hospital_id BIGINT NULL;

SET @hospital_id_index_exists = (
    SELECT COUNT(1)
    FROM information_schema.statistics
    WHERE table_schema = DATABASE()
      AND table_name = 'blood_requests'
      AND index_name = 'ix_blood_requests_hospital_id'
);
SET @hospital_id_index_sql = IF(
    @hospital_id_index_exists = 0,
    'CREATE INDEX ix_blood_requests_hospital_id ON blood_requests (hospital_id)',
    'SELECT 1'
);
PREPARE hospital_id_index_statement FROM @hospital_id_index_sql;
EXECUTE hospital_id_index_statement;
DEALLOCATE PREPARE hospital_id_index_statement;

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
