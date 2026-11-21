# Blood Bridge

Blood Bridge serves the existing HTML/CSS/JavaScript frontend from a Flask API and stores application data in MySQL. The backend does not fall back to SQLite: if MySQL is not configured or cannot be reached, it stops with an error instead of accepting registrations into a different database.

## Requirements

- Python 3.10 or later
- MySQL Community Server running locally
- MySQL Workbench (for creating the schema)

## Windows PowerShell setup

Run these commands from the cloned project root in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

If PowerShell blocks virtual-environment activation, run this once in that terminal, then activate again:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

## Create or update the TiDB schema

1. Open `database\blood_bridge_schema.sql` in the TiDB SQL editor.
2. Execute the full script. It creates the `blood_bridge` database and tables, and adds the donor-verification fields and `medical_officer` role. It can also update an existing BloodBridge database; existing donors without a verification status remain accepted, while new applications default to pending. The script can be rerun safely.

The schema does not insert sample dashboard records. Register real accounts and blood banks through the app.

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

### Brevo on Render

Render may block outbound SMTP connections. Use Brevo's transactional email API instead; the app sends API requests over HTTPS. In Brevo, verify the sender email address and create an API key (not an SMTP key).

Add these environment variables in the Render service's **Environment** settings:

```text
BREVO_API_KEY=<your Brevo API key>
BREVO_SENDER_EMAIL=<your verified sender email>
BREVO_SENDER_NAME=Blood Bridge
PUBLIC_APP_URL=https://<your Render service>.onrender.com
```

Save the changes and redeploy. When `BREVO_API_KEY` is set, the app uses Brevo's API instead of SMTP. Keep the API key private.

### SMTP for local development

For local development, the existing SMTP option remains available. For Gmail, enable 2-Step Verification and create an App Password. Set these values in the same PowerShell window used to run Flask:

```powershell
$env:SMTP_HOST = "smtp.gmail.com"
$env:SMTP_PORT = "587"
$env:SMTP_USERNAME = "bloodbridge.notification@gmail.com"
$env:SMTP_FROM = $env:SMTP_USERNAME
$env:PUBLIC_APP_URL = "http://127.0.0.1:5000"
$secure = Read-Host "Gmail App Password" -AsSecureString
$env:SMTP_PASSWORD = (New-Object System.Net.NetworkCredential("", $secure)).Password -replace '\s', ''
```

`SMTP_FROM` defaults to `SMTP_USERNAME`, and `SMTP_TIMEOUT_SECONDS` defaults to `10`. If email is not configured or delivery fails, the blood request is still saved and the requester sees a warning; the server logs the delivery status. Keep email credentials in environment variables and never commit them.

## Create the first admin account

Admin registration is not available on the public signup page. In a second PowerShell window, change to the project root, configure the same MySQL environment variables from above, activate the virtual environment, then run:

```powershell
.\.venv\Scripts\Activate.ps1
$env:MYSQL_HOST = "127.0.0.1"
$env:MYSQL_PORT = "3306"
$env:MYSQL_USER = "root"
$env:MYSQL_PASSWORD = "YOUR_MYSQL_PASSWORD"
$env:MYSQL_DATABASE = "blood_bridge"
python -m flask --app app create-admin
```

Follow the prompts. The password is requested securely and stored only as a Werkzeug password hash. Use those credentials at `http://127.0.0.1:5000/admin-login.html`.

## Create a medical officer account

Medical officers use a separate login and verification dashboard. Public signup cannot create a medical officer account. With the MySQL environment variables configured, create an account from the project root:

```powershell
python -m flask --app app create-medical-officer
```

Follow the prompts, then sign in at `http://127.0.0.1:5000/medical-officer-login.html`. Medical officers can review donor applications but do not get access to the main admin dashboard.

## Donor application verification

Donor registrations include a health questionnaire and identity and medical documents. Medical officers review applications in the separate Medical Officer dashboard. Rejecting an application or marking it defective requires remarks. Defective donors can sign in, correct their application, replace either document, and resubmit without creating another donor account. Only accepted donors can access donor features.

Uploads are stored outside the static frontend at `instance\private_uploads` by default. Set `PRIVATE_UPLOAD_DIR` to a protected persistent directory in production; do not point it inside `frontend` or serve it through a public web server. The application stores only generated filenames in MySQL and streams documents through medical-officer-authorized endpoints. Access to these documents and health information requires an active Medical Officer JWT.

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
