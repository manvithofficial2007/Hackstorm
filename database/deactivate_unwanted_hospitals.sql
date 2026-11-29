-- Deactivate all OSM-synced Mangaluru hospitals that are NOT in the
-- curated list of 20 well-known hospitals.
-- Run this in the Supabase SQL Editor.

BEGIN;

-- Step 1: Deactivate ALL OSM-sourced Mangaluru / Mangalore hospitals.
UPDATE hospitals
SET is_active = FALSE
WHERE city IN ('Mangaluru', 'Mangalore')
  AND source = 'OpenStreetMap';

-- Step 2: Activate only the 20 curated hospitals (matched by name).
UPDATE hospitals
SET is_active = TRUE,
    verified   = TRUE,
    review_status = 'verified'
WHERE city IN ('Mangaluru', 'Mangalore')
  AND source = 'OpenStreetMap'
  AND hospital_name IN (
    'K. M. C. Hospital',
    'University Medical Center (KMC)',
    'Government Wenlock Hospital , Mangalore',
    'Father Muller Hospital',
    'Indiana Hospital and Heart Institute Ltd. - Mangalore',
    'A. J. Hospital and Research Centre',
    'A.J.Hospital',
    'Yenepoya Hospital',
    'Yenopaya Medical College Hospital',
    'K S Hegde Hospital',
    'K S Hegde Medical College',
    'Highland Hospital',
    'City Hospital Research and Diagnostic Center',
    'Colaco Hospital',
    'Unity Hospital',
    'ESI Hospital',
    'Tejaswini Hospital',
    'MIO Hospital',
    'Indira Hospital',
    'SCS Hospital'
);

-- Step 3: Ensure KMC Hospital (manually added, source != 'OpenStreetMap') stays active.
UPDATE hospitals
SET is_active = TRUE,
    verified   = TRUE,
    review_status = 'verified'
WHERE hospital_name = 'KMC Hospital'
  AND city IN ('Mangaluru', 'Mangalore');

-- Verify the result — should return ~20 rows.
SELECT hospital_id, hospital_name, city, source, is_active, review_status
FROM hospitals
WHERE city IN ('Mangaluru', 'Mangalore')
  AND is_active = TRUE
ORDER BY hospital_name;

COMMIT;
