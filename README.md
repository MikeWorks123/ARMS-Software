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

## Vehicle return and closeout

A confirmed trip with an assigned vehicle and any required roster driver appears as **Dispatched** on the schedule. The fleet and driver lists show that status during the booked interval. Checkout moves the trip to **In Progress**.

An administrator records the actual return date and time in Asia/Manila, odometer, condition, optional notes, and any number of trip expense lines within the form limit. Expense amounts and estimated repair costs have separate totals. When **Maintenance required** is checked, add the damage or service lines and any available estimates. Saving completes the trip and releases the driver. An open maintenance hold blocks new bookings and checkout until an administrator clears it with a reason. Existing affected reservations remain visible and are flagged for follow-up.

## Inventory units and extra details

Choose a unit from the Inventory dropdown. **Manage units** lets supply staff add, rename, or deactivate choices. The migration seeds 14 units and retains legacy choices, and each purchase and request keeps its recorded unit. **Additional details** is available in the add and edit forms and in inventory exports. Use it for specifications, pack contents, or handling instructions.

## Custom columns

Select **Columns** on a record list to set up shared custom fields. Types include text, number, currency, date, date and time, choice, yes/no, and link. Authorized staff manage definitions and can archive a field while keeping its prior values. **My custom columns** saves each user's visibility and order. Use the **Custom column** and **Custom value** filters to find matching records. Text uses a contains match. Other types use exact values.

Configurable lists include Inventory, Vehicles, User Directory, Employee Directory, Requests, Purchase Orders, Driver Roster, Approval Rules, Travel Settlements, and Cost Centers. Request fields also appear in work queues, approval lists and fleet schedules. Local Employee Directory custom fields are stored separately from the central-source fields. Existing CSV exports for inventory, vehicles, and users and the filtered request Excel export include the viewer's visible custom columns.

Apply the included migration with `flask --app run db upgrade` when updating a database. Revision `2a93ea27ed51` adds the closeout, unit, and custom-column tables.

## Workspace appearance

The **Theme** control is available on the sign-in page and in the signed-in workspace header. **System** follows the device appearance setting. Choose **Light** or **Dark** to override it. RequestHub saves the choice in the current browser. The mobile **Menu** opens the same sidebar links available to your role.

## Event Management

The Event Calendar shows approved upcoming events in month, week, and agenda views. A company event shows its schedule and venue on the company calendar. Private events and event request details follow record permissions. Submission and rescheduling require a start date from tomorrow onward in Manila time. Setup and teardown count toward venue conflict checks.

In **Administration → Users and Departments**, assign an active user in each department the **Manager** duty. Event requesters need a department and another active Manager in that department. The selected Manager or an eligible coverage delegate reviews first. An Admin or Super Admin who did not request or give the first approval reviews second. Event administration includes filters, CSV export, year and department analytics, reusable templates, checklists, and in-app alerts.

Requesters can add stocked items and quantities or enter a separate wishlist for an uncatalogued item. Shortages are linked to the event automatically. After approval, **Allocate available stock** reserves the quantity currently available, using the same stock ledger as office supply requests. Manage open lines from **Event Inventory Wishlist**. An Admin reviews each shortage before Inventory can mark sourcing and link a relevant purchase order. Essential items affect readiness even when the event itself is approved. An exception needs a reason and a contingency plan. Cancelled events release unused reservations. Staff record reusable returns or write-offs before closing a completed event with actual spending.

Database revision `89a2cf37f013` provides the Event Management, inventory, wishlist, checklist, alert, and audit storage.

## Event registration, attendance and expenses

Use **Registration & Attendance** on an event to open registration, set the capacity and deadline, invite guests, track RSVPs, and check attendees in. Employees can register for open company events through the calendar. External guests use a private, event-specific RSVP link with no account. They receive a QR code and a numeric check-in code. Event staff can scan or enter a code, find someone on the roster, and record walk-ins. Capacity and waitlists include employees and external invitees. A guest link requires a RequestHub address the guest can reach. For loopback-only installations, staff can enter their RSVPs on the roster.

**Budget & Expenses** records preparation, event-day, and post-event lines. Approved budget versions retain the baseline for variance reporting. Verified invoices and related amounts determine actual cost, while verified check-ins determine cost per attendee. Use **Event Finance** to find financial records awaiting action. The **Closeout report** combines attendance and spending, and it supports a filtered, event-scoped CSV export.

## Venue Directory

In **Event Management → Venue Directory**, users can browse active venues and suggest a missing location. Admins register, edit and activate venues, and they can register, match or decline a suggestion. Register each venue before accepting event requests for it. Add rooms or halls where applicable, with capacity, layout, opening hours, setup and teardown requirements and blackout periods. Add venue-provided items with quantities, units, applicable room, inclusion or extra fees and confirmation requirements.

Map a venue-provided item to the matching Admin Inventory item to use quantity offsets. The requester enters the total quantity needed. After event approval, Admin records confirmed venue quantities under **Confirm venue and supplies**. Confirmed quantities reduce the Admin Inventory request, and any remaining shortage follows the event wishlist workflow. External venues need confirmation before stock allocation. Previously saved events retain their venue details.

Payment account names and numbers are optional. They are stored encrypted and revealed only through the authorized payment page. Provide a protected, stable `VENUE_PAYMENT_KEY` for deployments that manage account data separately from the application secret. Keep the associated key with the deployment's private configuration for backups and restores.

The [RequestHub User Manual](docs/RequestHub%20User%20Manual.docx) covers the current app. Signed-in users can download it from **User Manual** beneath **My Profile**.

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
