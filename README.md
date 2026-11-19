# Blood Bridge

Blood Bridge serves the existing HTML/CSS/JavaScript frontend from a Flask API and stores application data in MySQL. The backend does not fall back to SQLite: if MySQL is not configured or cannot be reached, it stops with an error instead of accepting registrations into a different database.

## Requirements

- Python 3.10 or later
- MySQL Community Server running locally
- MySQL Workbench (for creating the schema)

## Windows PowerShell setup

Run these commands from the project root (`D:\Hackthon\Hackstorm`):

```powershell
cd "D:\Hackthon\Hackstorm"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

If PowerShell blocks virtual-environment activation, run this once in that terminal, then activate again:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

## Create the MySQL schema

1. Start MySQL Server.
2. Open `database\blood_bridge_schema.sql` from MySQL Workbench.
3. Execute the full script. It creates the empty `blood_bridge` database and its tables. Re-running the script is safe because each table uses `IF NOT EXISTS`.

The schema does not insert sample dashboard records. Register real accounts and blood banks through the app.

The schema file is located at:

```text
D:\Hackthon\Hackstorm\database\blood_bridge_schema.sql
```

## Configure and run

In the same PowerShell window where you will run Flask, set your MySQL connection details. Replace the password with the one configured for your MySQL account:

```powershell
Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
$env:MYSQL_HOST = "127.0.0.1"
$env:MYSQL_PORT = "3306"
$env:MYSQL_USER = "root"
$env:MYSQL_PASSWORD = "YOUR_MYSQL_PASSWORD"
$env:MYSQL_DATABASE = "blood_bridge"
python app.py
```

Keep that PowerShell window open while using the app. The environment settings apply to that window only. Do not put database credentials in frontend files or commit them to source control.

On startup, Flask checks the MySQL connection and verifies the database schema. If the check succeeds, open:

```text
http://127.0.0.1:5000/
```

## Configure blood-request email notifications

When a requester posts a blood request, Blood Bridge emails active, eligible donors whose blood group and city match. Patient details are not included in the email; recipients must sign in to view the request.

For Gmail, enable 2-Step Verification and create an App Password. Use the App Password here, not your regular Google account password. Set these values in the same PowerShell window used to run Flask:

```powershell
$env:SMTP_HOST = "smtp.gmail.com"
$env:SMTP_PORT = "587"
$env:SMTP_USERNAME = "bloodbridge.notification@gmail.com"
$env:SMTP_FROM = $env:SMTP_USERNAME
$env:PUBLIC_APP_URL = "http://127.0.0.1:5000"
$secure = Read-Host "Gmail App Password" -AsSecureString
$env:SMTP_PASSWORD = (New-Object System.Net.NetworkCredential("", $secure)).Password -replace '\s', ''
```

`SMTP_FROM` defaults to `SMTP_USERNAME`, and `SMTP_TIMEOUT_SECONDS` defaults to `10`. If SMTP is not configured or delivery fails, the blood request is still saved and the requester sees a warning; the server logs the delivery status. Keep SMTP credentials in environment variables and never commit them.

## Create the first admin account

Admin registration is not available on the public signup page. In a second PowerShell window, configure the same MySQL environment variables from above, activate the virtual environment, then run:

```powershell
cd "D:\Hackthon\Hackstorm"
.\.venv\Scripts\Activate.ps1
$env:MYSQL_HOST = "127.0.0.1"
$env:MYSQL_PORT = "3306"
$env:MYSQL_USER = "root"
$env:MYSQL_PASSWORD = "YOUR_MYSQL_PASSWORD"
$env:MYSQL_DATABASE = "blood_bridge"
python -m flask --app app create-admin
```

Follow the prompts. The password is requested securely and stored only as a Werkzeug password hash. Use those credentials at `http://127.0.0.1:5000/admin-login.html`.

The health endpoint is `http://127.0.0.1:5000/api/health`; it reports `{"status":"ok","database":"mysql"}` when the app is running.

## Confirm registrations are saved in MySQL

After registering through the website, run this in MySQL Workbench:

```sql
USE blood_bridge;
SELECT user_id, full_name, email, role, created_at
FROM users
ORDER BY user_id DESC;
```

Donor-specific data is in `donor_details`; requester-specific data is in `requester_details`.

When an administrator registers a blood bank, only its identity, location, contact, and login details are collected. The backend creates empty (0-unit) entries for all eight blood groups; the bank staff can enter actual units later from the stock dashboard.

## Notes

- Login sessions are scoped to the current browser tab and are cleared when the tab closes. The app also verifies the saved session with the backend when a page loads; if the server is unavailable or the session is no longer valid, it clears the session and returns to the home page.
- The existing `blood_bridge.db` SQLite file is not used by this backend and is left untouched. Existing data in that file is not automatically copied to MySQL.
- If startup reports a connection error, check the MySQL service, username/password, port, and database name. If it reports missing tables, execute the SQL schema script in Workbench.
- For a MySQL password containing special characters, the individual `MYSQL_*` settings above avoid URL-encoding issues.
- The donor interval defaults to 90 days. To override it for a run, set `$env:DONATION_INTERVAL_DAYS = "90"` before starting Flask.
- If you created the database using an older schema version, run `database\remove_demo_seed_data.sql` once in MySQL Workbench to remove only the four original sample blood banks and their stock.

```TIB
Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
$env:MYSQL_HOST = "gateway01.ap-southeast-1.prod.aws.tidbcloud.com"           
$env:MYSQL_PORT = "4000"                
$env:MYSQL_USER = "3yyatq8UucrdhaV.root"   
$env:MYSQL_PASSWORD = "tpDgAFnMyn56Tjk5"
$env:MYSQL_DATABASE = "blood_bridge"
