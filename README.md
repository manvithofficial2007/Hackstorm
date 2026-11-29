# Blood Bridge

Blood Bridge serves the existing HTML/CSS/JavaScript frontend from a Flask API and stores application data in MySQL or PostgreSQL (including Supabase). The backend does not fall back to SQLite: if the selected database is not configured or cannot be reached, it stops with an error instead of accepting registrations into a different database.

## Requirements

- Python 3.10 or later
- MySQL Community Server and MySQL Workbench for MySQL, or a Supabase project for PostgreSQL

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

The schema does not insert sample dashboard records. Register donor/admin accounts and add blood-bank contact records through the admin app. Blood banks do not have login accounts or dashboards.

## Use Supabase PostgreSQL instead

1. In Supabase, open **SQL Editor**, create a query, paste the complete contents of `database\blood_bridge_schema_supabase_postgres.sql`, and run it.
2. In **Project Settings → Database**, copy the PostgreSQL connection string. Use the database password and the `postgres` database.
3. In PowerShell, set `DATABASE_URL` to that connection string. Replace the placeholders with your project details; URL-encode special characters in the password:

```powershell
$env:DATABASE_URL = "postgresql://postgres:[PASSWORD]@db.[PROJECT-REF].supabase.co:5432/postgres"
python app.py
```

`DATABASE_URL` selects PostgreSQL and takes precedence over the MySQL environment variables. The app enables SSL for remote PostgreSQL connections and reports `postgresql` at `/api/health`. To switch back to MySQL in the same PowerShell window, remove `DATABASE_URL` and set the `MYSQL_*` variables shown below. Never commit database credentials.

## Google Maps road distances

The backend exposes `POST /api/road-distance` and uses the same server-side calculation in the existing `POST /api/blood-requests` flow. It calls Google Routes `computeRoutes` with `travelMode: DRIVE` and the field mask `routes.distanceMeters`; the API key is never sent to the browser. Results contain road distance only, displayed in kilometres to one decimal place. Route failures, missing coordinates, or a missing key display **Distance unavailable**.

Obtain a [Google Maps Demo Key](https://developers.google.com/maps/demo-key), then set it in the same PowerShell window as the app:

```powershell
$env:GOOGLE_MAPS_API_KEY = "YOUR_MAPS_DEMO_KEY"
python app.py
```

Google documents that the Maps Demo Key supports `computeRoutes` but not `computeRouteMatrix`; BloodBridge therefore requests each eligible bank's route individually. The demo key has daily quota limits. Road distances are cached by hospital, bank, and both coordinate pairs for 29 days, within Google's 30-day route-content caching limit. Coordinates missing from OSM-synchronized records can be looked up through OpenStreetMap Nominatim and saved; set `OSM_GEOCODER_USER_AGENT` to a descriptive contact-bearing user agent when deploying.

Blood-bank coordinates and hospital associations can be set in the Admin dashboard. Mark a bank as physically inside only when that location is verified; association alone does not trigger the inside-hospital label. The app adds the needed blood-bank fields and cache tables at startup. The MySQL and Supabase schema scripts also include those fields and tables for new installations.

## Configure and run

In the same PowerShell window where you will run Flask, set your MySQL connection details. Replace the password with the one configured for your MySQL account:

```powershell
Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
$env:MYSQL_HOST = "127.0.0.1"
$env:MYSQL_PORT = "3306"
$env:MYSQL_USER = "root"
$env:MYSQL_PASSWORD = "YOUR_MYSQL_PASSWORD"
$env:MYSQL_DATABASE = "blood_bridge"
# Optional public LifeLink inventory API (use the LifeLink computer's LAN IP)
$env:LIFELINK_BASE_URL = "http://192.168.1.25:5001"
python app.py
```

Keep that PowerShell window open while using the app. The environment settings apply to that window only. Do not put database credentials in frontend files or commit them to source control.

LifeLink integration is optional. Set `LIFELINK_BASE_URL` for one service, or set `LIFELINK_BASE_URLS` to a non-empty, semicolon-separated list of service base URLs to query multiple banks (for example, `http://127.0.0.1:5001;http://127.0.0.1:5002`). A non-empty `LIFELINK_BASE_URLS` takes precedence; when it is empty, the app falls back to `LIFELINK_BASE_URL`. When a requester submits a blood request, Blood Bridge calls each configured service's public `GET /api/v1/inventory/availability` endpoint with the request's blood group and city. Banks with enough reported stock are shown in the request result and donors are not notified; if no bank has enough stock, eligible donors are notified by email. The public `GET /api/v1/blood-bank/profile` endpoint is used for each bank's contact details when available; a missing profile does not block a verified availability match. No API secret is sent. The availability response should include `success` and `total_available_units`. Keep every configured service running and reachable; a failed inventory lookup prevents request submission rather than silently omitting that bank.

For two computers on the same LAN, replace `192.168.1.25` with the LifeLink computer's LAN IP, configure LifeLink to listen on `0.0.0.0:5001`, and allow port 5001 through that computer's firewall. `127.0.0.1` only works when both apps run on the same computer. Use HTTPS or a trusted VPN when accessing contact details across a network; do not expose the development server directly to the public internet. Restart Flask after changing these environment variables.

For the hosted Blood Bridge service, set `LIFELINK_BASE_URL=https://lifelink-blood-bank.onrender.com` in the Blood Bridge service's Render environment. No `LIFELINK_API_SECRET` is required for these read-only endpoints. Save the environment change and redeploy/restart Blood Bridge.

For LifeLink services running on the same computer, set `$env:LIFELINK_BASE_URLS = "http://127.0.0.1:5001;http://127.0.0.1:5002"` in the same PowerShell window before starting Blood Bridge. Restart Flask after changing this setting. The integration setting is optional; the selected database connection settings are still required.

On startup, Flask checks the selected database connection and verifies the database schema. If the check succeeds, open:

```text
http://127.0.0.1:5000/
```

## Guest blood requests

Anyone, including a registered donor, can submit a blood request from **Request Blood** without an account. Donors can open the request form from their dashboard. A requester who also wants to donate can register through **Become a Donor**; guest requests do not create requester accounts or reserve the phone number for an account. The form collects patient, hospital, attender, and request details. Before submission, the attender must verify their email with a six-digit code sent to that address. Codes expire after 10 minutes, allow up to five verification attempts, and can be resent after 60 seconds. Requests are stored directly in `blood_requests`; no request ID is shown to the requester.

Requesters can choose **Track Request** and enter the same mobile number used on their request. A six-digit code is sent to the email address on the latest request for that number. After verification, the portal shows matching request status and accepted donor contact details for 15 minutes. Requesters can confirm that an accepted donor completed the donation, raise an active request again to notify eligible donors, or cancel a pending request that has no accepted donor. The tracking OTP is stored as a hash, expires after 10 minutes, and allows up to five verification attempts.

The app applies separate database-backed limits of five blood-request submissions and five OTP sends per IP-derived key in each 15-minute window, and rejects request-form submissions that fill the hidden honeypot field. Use a stable, private `SECRET_KEY` in production so the rate-limit keys remain consistent across restarts and app instances.

The app checks the existing MySQL `blood_bank_stock` data for same-city matches with enough reported units and a report updated within the last 24 hours. If LifeLink is configured, it also checks its live availability API and gets the bank's contact details from its public profile endpoint. These results are not confirmed reservations; requesters must call the bank to confirm. When a matching bank has enough reported units, the details are displayed and donors are not notified. Otherwise, eligible same-city donors are notified; if one accepts, their name, blood group, and contact number are emailed to the attender. If LifeLink is configured but unreachable or returns invalid data, the request is not submitted and an error is shown instead of silently ignoring the API failure.

When a donor accepts a guest request, the app emails the attender the donor's number in the request sequence, name, blood group, and contact number. For multiple units, the messages identify donors as Donor 1, Donor 2, and so on. Request IDs are not included in requester or donor notification emails. Donor contact details are not included in other donors' request feeds. The accepting donor can see the attender's name and phone number for coordination.

## Hospital directory

The requester form offers Mangalore, Bangalore, Shimoga, and Mysore as directory cities. Mangalore uses the internal city name **Mangaluru** and is enabled initially; the other cities show “Coming Soon.” On the first Mangaluru directory request, the app returns TiDB-cached records immediately and starts an overdue OpenStreetMap synchronization in a background worker. It does not call Overpass for every dropdown interaction. The OSM query searches within 15 km of the mapped Mangaluru city point because OSM does not provide a matching administrative boundary for this lookup. Synchronization is shared across app workers, runs at most once per configured interval (seven days by default; configure with `HOSPITAL_SYNC_INTERVAL_SECONDS`), and retains existing database records if Overpass is unavailable.

New Mangaluru records become available automatically. Repeated OSM records are deduplicated; synchronization fills only missing fields and preserves populated or manually corrected values. Request submission validates `hospital_id` and city on the server and saves hospital details from TiDB rather than trusting submitted details. Manual hospital creation is not part of the admin workflow; admins can still edit or deactivate existing records.

The admin dashboard’s **Hospitals** tab shows discovery totals, sync status, and result counts. **Sync Hospitals from OpenStreetMap** starts an authenticated background refresh, and the dashboard polls for its result. A failed refresh is visible to admins while the last cached directory remains available. OSM hospital locations are © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) and available under the Open Database License (ODbL).

For an existing database, back it up and review `migrations\create_hospital_directory.sql` before applying it. The additive, rerunnable migration adds `last_synced_at`, a synchronization-state table, a city/name index, and the nullable `hospital_id` request field/index. It does not delete hospital or request records or add a request foreign key. The app’s startup schema check creates the synchronization-state table and adds missing hospital columns/indexes. If an existing `hospitals` table does not use `hospital_id` as its primary key, startup stops for manual schema review rather than rewriting the key. The main `database\blood_bridge_schema.sql` includes the same schema for new databases.

The automatic app workflow is preferred. To preview source data manually for troubleshooting, configure the existing `MYSQL_*` connection variables and run:

```powershell
python import_mangalore_hospitals.py --dry-run
```

The optional CLI uses a seven-day local Overpass response cache; pass `--refresh` to bypass it. Dry-run is the default and does not write database records. Review the printed preview before explicitly importing with:

```powershell
python import_mangalore_hospitals.py --import
```

The importer updates only missing fields on existing OSM records, skips duplicates, and does not overwrite manually sourced information.

## Configure request and acceptance email notifications

Blood Bridge emails active, eligible donors whose blood group and city match. The email and donor dashboard request card show the blood group, hospital, city, and required date first. Patient identity and attender contact details are not included in donor notification emails. After acceptance, the attender receives a separate email with the accepting donor's contact details.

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

`SMTP_FROM` defaults to `SMTP_USERNAME`, and `SMTP_TIMEOUT_SECONDS` defaults to `10`. If email is not configured or delivery fails, the blood request or donor acceptance is still saved; the app reports/logs the email failure. A successful provider response only means the provider accepted the message, not that it arrived in the inbox. Keep email credentials in environment variables and never commit them.

## Update an existing database

Before deploying the guest-request changes, back up TiDB and execute `database\blood_bridge_schema.sql` in the `blood_bridge` database. The script adds nullable guest-request fields, makes the legacy `requester_id` relationship optional, adds an unpredictable public reference, rate-limit, email-OTP, and tracking-OTP tables, and records acceptance-email status. Existing requests and requester records are retained. The app also checks/adds these schema changes at startup.

## Create the first admin account

Admin registration is not available on the public signup page. In a second PowerShell window, change to the project root, configure the selected database connection settings (the same `DATABASE_URL` for Supabase, or the `MYSQL_*` settings for MySQL), activate the virtual environment, then run:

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

Medical officers use a separate login and verification dashboard. Public signup cannot create a medical officer account. With the selected database connection settings configured, create an account from the project root:

```powershell
python -m flask --app app create-medical-officer
```

Follow the prompts, then sign in at `http://127.0.0.1:5000/medical-officer-login.html`. Medical officers can review donor applications but do not get access to the main admin dashboard.

## Donor application verification

Donor registrations include a health questionnaire and identity and medical documents. Medical officers review applications in the separate Medical Officer dashboard. Rejecting an application or marking it defective requires remarks. Defective donors can sign in, correct their application, replace either document, and resubmit without creating another donor account. Only accepted donors can access donor features.

## Private Supabase document storage

The donor upload backend accepts PDF, JPG/JPEG, and PNG files up to 2 MB each. To store uploads in Supabase, create the private `identity-proofs` and `medical-certificates` buckets with those MIME types and a 2 MB bucket limit. In Render, set `SUPABASE_URL` to the Supabase project URL and `SUPABASE_SERVICE_ROLE_KEY` to the service-role key. Keep the key server-side only; the backend uses it to upload, retrieve, and remove objects from the private buckets. Medical-officer-authorized endpoints continue to control document downloads.

If these Supabase storage variables are not set, local development continues to store files under `instance\private_uploads` by default. Set `PRIVATE_UPLOAD_DIR` to a protected persistent directory if using local storage in production; do not point it inside `frontend` or serve it through a public web server. Existing local uploads are not moved to Supabase automatically.

The health endpoint is `http://127.0.0.1:5000/api/health`; its `database` value reports the active backend (`mysql` or `postgresql`).

## Confirm registrations are saved in MySQL

After registering through the website, run this in MySQL Workbench:

```sql
USE blood_bridge;
SELECT user_id, full_name, email, role, created_at
FROM users
ORDER BY user_id DESC;
```

Donor-specific data is in `donor_details`. Legacy requester accounts and request rows remain in `requester_details` for data preservation; new guest requests store the attender's contact details directly in `blood_requests`.

When an administrator adds a blood bank, only its identity, location, and contact details are collected. The backend creates empty (0-unit) entries for all eight blood groups. No blood-bank login or dashboard is created. Existing blood-bank user rows are retained, but blood-bank accounts can no longer sign in. Stock lookup reads local TiDB records and, when configured, the LifeLink API described above.

## Notes

- Login sessions are scoped to the current browser tab and are cleared when the tab closes. The app also verifies the saved session with the backend when a page loads; if the server is unavailable or the session is no longer valid, it clears the session and returns to the home page.
- The existing `blood_bridge.db` SQLite file is not used by this backend and is left untouched. Existing data in that file is not automatically copied to the selected database.
- If startup reports a connection error, check your selected database service and connection settings. If it reports missing tables, execute the matching MySQL or Supabase PostgreSQL schema script.
- For a MySQL password containing special characters, the individual `MYSQL_*` settings above avoid URL-encoding issues.
- The donor interval defaults to 90 days. To override it for a run, set `$env:DONATION_INTERVAL_DAYS = "90"` before starting Flask.
- If you created the database using an older schema version, run `database\remove_demo_seed_data.sql` once in MySQL Workbench to remove only the four original sample blood banks and their stock.

For TiDB, configure the connection variables above with your own endpoint and credentials. Do not commit credentials to the repository.
$env:LIFELINK_BASE_URLS = "http://127.0.0.1:5001;http://127.0.0.1:5002"
python app.py