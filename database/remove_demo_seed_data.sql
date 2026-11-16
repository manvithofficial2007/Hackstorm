USE blood_bridge;

START TRANSACTION;

DELETE stock
FROM blood_bank_stock AS stock
JOIN blood_banks AS bank ON bank.blood_bank_id = stock.blood_bank_id
WHERE bank.email IN (
    'ahmedabad@bloodbridge.local',
    'aiims@bloodbridge.local',
    'kem@bloodbridge.local',
    'jeevan@bloodbridge.local'
);

DELETE FROM blood_banks
WHERE email IN (
    'ahmedabad@bloodbridge.local',
    'aiims@bloodbridge.local',
    'kem@bloodbridge.local',
    'jeevan@bloodbridge.local'
);

COMMIT;
