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

## Integrations

Microsoft sign-in appears when all four `MS_*` settings are present. Register the redirect URI in the tenant and use its tenant ID. A verified tenant identity can sign in to an active, pre-provisioned RequestHub account.

For automatic approvals, configure `POWER_AUTOMATE_URL`, `POWER_AUTOMATE_CALLBACK_SECRET` and active rows in `approval_rules` for each request type. Department-specific rules take precedence over general rules. With no flow URL, submissions are saved with the status **Submitted**. A dispatch timeout is recorded on the request, which can still receive a late approval from the flow.

The flow posts JSON to `/integrations/power-automate/callback` with `request_id`, positive integer `stage`, `decision` (`Approved` or `Rejected`) and optional boolean `final_stage`. Include the hex HMAC-SHA256 of the exact request body in `X-RequestHub-Signature`, using the callback secret. Duplicate decisions are acknowledged once. Set `final_stage` on the last approval.

## Tests

```powershell
.\venv\Scripts\python.exe -m unittest discover -s tests -v
```

The suite uses a temporary upload directory, an in-memory database and simulated external responses. It runs independently of local database credentials.
