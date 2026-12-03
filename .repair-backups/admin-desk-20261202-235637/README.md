# RequestHub

RequestHub handles company vehicle, travel and office supplies requests. Employees can submit and track requests. Staff can review requests, the fleet calendar and stock levels. Administrators can also download the Excel request report.

## Run on Windows

From the RequestHub directory, use the supplied virtual environment or provision one with Python 3.14.

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

On a new installation, copy `.env.example` to `.env`. Generate a private `SECRET_KEY` with `python -c "import secrets; print(secrets.token_hex(32))"`. Set `DATABASE_URL` to an existing PostgreSQL database using an account with schema creation privileges. Percent-encode reserved characters in the URL's username or password. The app loads the file beside `config.py`.

For a new, empty database, apply the migration and create an administrator. The command prompts for the administrator's name, email and password.

```powershell
.\venv\Scripts\python.exe -m flask --app run db upgrade
.\venv\Scripts\python.exe -m flask --app run create-admin
.\venv\Scripts\python.exe run.py
```

Open [RequestHub](http://127.0.0.1:5000/). Set `PORT` to use another port. The development server binds to loopback. For a pre-existing database, back it up and compare its tables, columns, constraints and indexes with the initial migration before adopting the migration history. An already matching schema can be registered with `flask --app run db stamp 3704fe124115`.

## Office supplies and vehicles

Administrators can open **Inventory** to add a supply, its unit and its opening quantity. Use **Receive** when more stock arrives. Open **Manage Vehicles** to add a vehicle, plate number, type and passenger seats (excluding the driver). **Make unavailable** removes an entry from new request choices.

Employees choose stocked items under **Office Supplies**. Submission reserves the quantities. A final approval issues the stock, and rejection releases it. For a **Vehicle** request, enter departure, return and passengers to see in-service vehicles with sufficient seats for that period. Submission holds the chosen vehicle for the trip. Rejection releases the hold, and the vehicle can be booked again starting at the previous trip's return time.

## Local workspace

Use **Users & departments** to create local accounts and assign a base role and operational duty. A requester sees personal requests. The manager duty adds department requests, supplies adds supplies operations, and fleet adds fleet operations. Staff retain their existing company-wide read access. Administrators manage users, rules and audit records. Deactivating an account revokes its sessions.

**My Profile** supports display name and local password changes. **Messages** supports private conversations between active colleagues. Use the request, inventory and fleet list filters to search and paginate. Select an item or vehicle name to edit its details, change availability or correct inventory with a reason. **Analytics** reports visible request status, type, monthly submissions and supplies actually collected per department. **Audit history** records operational and access changes.

**Approval rules** define sequential stages by department, request type and travel cost. New requests snapshot the matching route at submission. A general administrator stage is the fallback. Create a second eligible approver for requests submitted by the only administrator. **Approvals** lists the current user's eligible stages. Pending requests can be cancelled, and pending or locally approved vehicle trips can be rescheduled before checkout after confirming the new slot. Rescheduling restarts local review.

Approved supplies can be collected in several pickups. The final approval issues stock, and pickup records identify who collected each quantity. Fleet staff record checkout and return, driver, odometer and condition. On **Manage Vehicles**, schedule a maintenance window to block conflicting bookings. **Alerts** shows notifications, approvals waiting over 48 hours, overdue vehicle returns, low stock, and failed legacy approval deliveries according to access.

## Local backup and restore verification

Run a local PostgreSQL and uploads backup from this directory:

```powershell
.\venv\Scripts\python.exe -B -m flask --app run backup-local --verify-restore
```

The command writes a ZIP to `backups`. Use `--destination` to select a protected backup drive. Restore verification creates a disposable PostgreSQL database, restores the database archive, checks its migration revision, and removes the test database. The backup includes uploads and verifies the ZIP contents. Keep the private application configuration in a separate protected location.

To enable daily backups for the current Windows user, run `.\tools\Enable-DailyBackup.ps1`. The default time is 19:00 local time while the user is signed in. Options include `-At '20:00'` and `-Destination 'E:\RequestHubBackups'`. Manage the task named **RequestHub local backup** in Windows Task Scheduler. The scheduled command creates backups without a restore drill. Review retention and available space on the selected drive.

## Existing optional integrations

Microsoft sign-in appears when all four `MS_*` settings are present. Register the redirect URI in the tenant and use its tenant ID. A verified tenant identity can sign in to an active, pre-provisioned RequestHub account.

For automatic approvals, configure `POWER_AUTOMATE_URL`, `POWER_AUTOMATE_CALLBACK_SECRET` and active rows in `approval_rules` for each request type. Department-specific rules take precedence over general rules. With no flow URL, submissions go through local review in RequestHub. A dispatch timeout is recorded on the request, which can still receive a late approval from the flow.

The flow posts JSON to `/integrations/power-automate/callback` with `request_id`, positive integer `stage`, `decision` (`Approved` or `Rejected`) and optional boolean `final_stage`. Include the hex HMAC-SHA256 of the exact request body in `X-RequestHub-Signature`, using the callback secret. Duplicate decisions are acknowledged once. Set `final_stage` on the last approval.

## Tests

```powershell
.\venv\Scripts\python.exe -m unittest discover -s tests -v
```

The suite uses a temporary upload directory, an in-memory database and simulated external responses. It runs independently of local database credentials.
