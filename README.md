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

Employees choose stocked items under **Office Supplies**. Submission reserves the quantities. Staff issue stock at pickup. Rejections release the hold, and authorized stock staff can release unclaimed balances or accept physical returns. For a **Vehicle** request, enter departure, return and passengers to see in-service vehicles with sufficient seats for that period. Submission holds the chosen vehicle for the trip. Rejection releases the hold, and the vehicle can be booked again starting at the previous trip's return time.

## Local workspace

Use **Users & departments** to create local accounts and assign a base role and operational duty. A requester sees personal requests. The manager duty adds department requests, supplies adds supplies operations, and fleet adds fleet operations. Staff retain their existing company-wide read access. Administrators manage users, rules and audit records. Deactivating an account revokes its sessions.

**My Profile** supports display name and local password changes. **Messages** supports private conversations between active colleagues. Use the request, inventory and fleet list filters to search and paginate. Select an item or vehicle name to edit its details, change availability or correct inventory with a reason. **Analytics** reports visible request status, type, monthly submissions and supplies actually collected per department. **Audit history** records operational and access changes.

**Approval rules** define sequential stages by department, request type and travel cost. New requests snapshot the matching route at submission. A general administrator stage is the fallback. Create a second eligible approver for requests submitted by the only administrator. **Approvals** lists the current user's eligible stages. Pending requests can be cancelled, and pending or locally approved vehicle trips can be rescheduled before checkout after confirming the new slot. Rescheduling restarts local review.

Approved supplies can be collected in several pickups. Pickup deducts stock and records who collected each quantity. Fleet staff record checkout and return, driver, odometer and condition. On **Manage Vehicles**, schedule a maintenance window to block conflicting bookings. **Alerts** shows notifications, approvals waiting over 48 hours, overdue vehicle returns, low stock, and failed legacy approval deliveries according to access.

## Employee Directory

Open **Administration → Employee Directory** for the read-only employee list. Search by employee ID, name, work email or job title, and filter by department and employment status.

The local `employees` table is separate from RequestHub sign-in accounts and approval roles. It starts empty. Use the central system's stable `employee_id` as the primary key for future one-way sync, preserving leading zeroes. Each row requires `employee_id`, `full_name`, and `employment_status`. Optional fields are `work_email`, `department`, `job_title`, `supervisor_employee_id`, `supervisor_name`, and `source_updated_at` (a timestamp with timezone supplied by the source). The supervisor ID can arrive before the matching employee row. RequestHub resolves the supervisor name when that row is present. Configure and authenticate the data connection when the central source is ready.

## Admin Service Catalog and Work Queue

The **Service Catalog** is the entry point for office supplies, company vehicles, and business travel. The **Admin Work Queue** links to open requests and filters by service, owner, priority, and overdue status. Authorized administrators and operational staff can assign an eligible owner and set a priority from the request page. **Service Targets** sets the default calendar hours from submission for future requests. Requests keep their due date when the target changes.

**Approval Coverage** supports temporary backups, audited reassignment, and escalation of stages waiting over 48 hours. Run escalation from the page or with `flask --app run review-support escalate`. Reviewers can follow the stage in the approval inbox. Request-level comments and attachments follow the same visibility rules as the request.

**Stock and Purchasing** shows unclaimed supplies, low stock, order lines that are still outstanding, and movement history. Use purchase orders to record partial receipts and physical counts to reconcile stock. **Fleet Dispatch** manages the driver roster and assignments, service records by date or mileage, and incidents. Trips marked as requiring a driver need a roster assignment at checkout.

**Travel Settlements** lets the traveler enter actual expenses after return and attach receipts on the request. Finance reviews the claim and records its payment reference. **Cost Centers and Budgets** shows committed and actual amounts by cost center and department. Once configured, department-eligible cost centers are required for supply and travel requests. Annual budget exceptions add a local finance approval step. Supply spend uses the unit cost captured on submission. Travel actuals use finance-approved expenses. Carry out the transfer or payment outside RequestHub and record the reference in the app.

**CSV Import** previews and validates up to 500 new inventory, vehicle, or user rows. Imported accounts start inactive. Set an initial password from **Users and Departments** before activation. Inventory, vehicle, and user lists export matching CSV rows, and **All Requests** exports the current filters to Excel. **Analytics** adds approval time, overdue stages, pickup delay, actual fleet usage, and travel variance with links to the records.

## Admin Analytics

Open **Reports → Admin Analytics** or use the shortcut on the Dashboard. The **Purchasing** view separates placed orders from actual receipt entries, compares yearly quantities by item and recorded unit, and shows outstanding orders. Filter by year or item. The **Fleet** view charts trips, actual vehicle hours, maintenance, and incidents, with a per-vehicle breakdown of distance from matched odometer readings. Filter by year or vehicle. Reports use Manila calendar boundaries. Each chart includes a **View data** table.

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
