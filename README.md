# Preravi - Smart Event and Concert Management

A Flask + SQLite data-science mini project with separate event and concert workflows.

## Run locally (Windows PowerShell)

```powershell
cd C:\Users\Asus\OneDrive\Desktop\aipowered
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

Open `http://127.0.0.1:5000`. The first screen is the role-based login; after
sign-in, customers, employees and admins are sent to their own dashboards. The
original public landing page remains available at `/home`.

## Android APK demo (USB-connected WebView)

The `android-app` project packages the existing website in an Android app
window; it does not open Chrome. For this local demo, the Flask server must
remain running on the PC and the phone must stay connected over USB.

1. Enable USB debugging on the Android phone and connect it to the PC.
2. Start Flask using the command above.
3. From PowerShell, forward the app's local port and install the APK:

   ```powershell
   $env:ANDROID_HOME = "$env:LOCALAPPDATA\Android\Sdk"
   .\android-app\gradlew.bat -p .\android-app assembleDebug
   & "$env:ANDROID_HOME\platform-tools\adb.exe" devices
   & "$env:ANDROID_HOME\platform-tools\adb.exe" reverse tcp:5000 tcp:5000
   & "$env:ANDROID_HOME\platform-tools\adb.exe" install -r .\android-app\app\build\outputs\apk\debug\app-debug.apk
   ```

4. Open **Preravi** from the phone's app launcher. Use the same `adb reverse`
   command again if the USB connection is reset.

This debug APK points to `127.0.0.1:5000` through the USB port forward. It is
not a standalone app and will not work when disconnected from the PC. For
installation away from the PC, deploy Flask behind HTTPS and change
`WEB_APP_URL` in `android-app/app/src/main/java/com/preravi/mobile/MainActivity.java`
to that deployed URL; use HTTPS for release builds.

The PC website and WebView APK send requests to the same running Flask service,
so both use its existing SQLite database. The admin dashboard includes combined
event and concert booking lists with customer/contact and reservation details;
revenue and payment figures remain clearly labeled as estimates/simulated.

## Pages

- `/` - role-based login screen (or the signed-in user's dashboard)
- `/login` - customer, employee or admin sign-in
- `/home` - public Preravi landing page
- `/customer-login`, `/employee-login`, and `/admin-login` - separate password-based sign-in pages
- `/customer-register` - self-service customer registration
- `/customer/dashboard` - booking history, SMS preferences and delivery status
- `/employee/dashboard` - employee booking overview and ticket operations
- `/features` - directory linking to individual feature pages
- `/planner` - budget, theme, vendor and event planning estimates
- `/concerts` - artists, concert details, seat selection, ticket booking and waitlist
- `/guests` - guest RSVP manager and event checklist
- `/menu` - event menu planner
- `/invitations` - downloadable invitation and share drafts
- `/feedback` - event/concert reviews and sentiment analysis
- `/admin` - catalogue management, users, ticket operations and analytics charts
- `/admin/sms-history` - recent Twilio delivery and status history

## Project features

- Event planner: budget packages, theme concepts, vendor suggestions, food menu,
  generated timeline/checklist, attendance and success estimates, and outdoor
  weather-planning reminder.
- Event operations: guest list, RSVP tracking, saved menu choices, WhatsApp/email
  invitation drafts, event checklist, reviews and feedback sentiment.
- Concerts: search by artist/genre/city, recommendations, seat sample map,
  VIP/Premium/Normal group bookings, demand-based ticket prices, waitlist,
  artist profiles, date/time and venue details, cancellation alert queue,
  QR ticket pass, customer ticket history and duplicate check-in prevention.
- Customer dashboard: event and concert booking history, customer-owned booking
  cancellation, email demo history, SMS consent and provider delivery status.
- Employee dashboard: recent event bookings, concert ticket lookup, check-in
  and cancellation operations.
- Admin tools: create, edit and archive event types, artists and concerts; manage
  customer/employee accounts; inspect bookings, SMS delivery status and analytics.
- Additive SQLite schema migration: the existing bookings and feature tables
  are preserved and extended with user, catalogue, profile, consent and
  notification data.
- Admin charts and summary metrics use Pandas and NumPy over SQLite records.

## Data-science methods

- `LinearRegression` predicts event budgets from bundled sample records.
- `RandomForestRegressor` estimates attendance; `RandomForestClassifier` provides
  a sample event-readiness score.
- `DecisionTreeRegressor` estimates demand-based ticket price multipliers.
- `KMeans` groups budget/guest-count profiles.
- TF-IDF and cosine similarity rank event/concert recommendations.
- A TF-IDF + Naive Bayes text model classifies review sentiment.
- Pandas/NumPy aggregate demo booking data for admin charts and totals.

All model training records are illustrative demo data. Replace them with real,
consented historical data and evaluate model accuracy before making real-world
decisions.

## Authentication and initial setup

The application uses password-hashed accounts, Flask-Login sessions, role-based
access control, CSRF protection, and server-side validation. Customers can
register themselves. Employee and admin accounts are provisioned by an admin;
all new passwords must be 12-128 characters. Admin management endpoints and
analytics require an authenticated admin, employee operations require an
employee or admin, and customer booking/planning records are restricted to the
owning customer where applicable.

Create the first administrator from the project directory. The command prompts
for account details and a password without echoing the password:

```powershell
.\.venv\Scripts\flask.exe --app app create-admin
```

Open `/admin-login` after creating the account. To set a password for an account
migrated from the older contact-only demo, run:

```powershell
.\.venv\Scripts\flask.exe --app app set-user-password
```

Customer mobile numbers are validated and stored in `+91` format. SMS consent is
off by default for existing accounts; customers must opt in during registration
or from the customer dashboard before transactional SMS is sent.

Set `PRERAVI_SECRET_KEY` to a long, random secret for deployments; production
startup fails if it is missing. For HTTPS deployments, set
`PRERAVI_COOKIE_SECURE=1` so session cookies are sent only over HTTPS. Local
HTTP development leaves the Secure cookie flag off.

## Twilio SMS configuration

The app sends booking confirmations and cancellation messages through Twilio
only after the booking change commits and only to customers who opted in. It
stores the recipient, purpose, provider status, Message SID, attempt count and
error details in `sms_deliveries`. The admin SMS history page displays
`Pending`, `Accepted`, `Delivered`, `Failed` and `Skipped`. Twilio's `accepted`,
`queued`, `sending` and `sent` statuses map to `Accepted`; only Twilio's
`delivered` status maps to `Delivered`.

Definitive Twilio rate-limit responses (HTTP 429) are retried up to three times
with short backoff. Other errors are not blindly retried, because a network
timeout can happen after Twilio accepted the message and retrying could send a
duplicate. Booking callbacks and repeated reminder runs reuse a unique delivery
key, so a saved booking event is not sent again.

Create the local environment file first:

```powershell
Copy-Item .env.example .env
```

1. Set your Twilio Account SID, Auth Token, Messaging Service SID and route in
   `.env`.
2. For India's domestic route, complete the DLT entity, sender ID and template
   registrations with your operators and Twilio. Configure the Messaging
   Service with the approved sender, set the DLT entity/template IDs in `.env`,
   and replace each `TWILIO_SMS_TEMPLATE_*` value with its exact approved text.
   The app checks that these values exist; Twilio's Messaging Service and
   registered sender must also be configured in Twilio Console.
3. Outbound SMS does not require a public callback. To receive asynchronous
   delivery updates, configure a publicly reachable HTTPS callback in Twilio
   and set the exact URL in `TWILIO_STATUS_CALLBACK_URL`. The callback endpoint
   accepts only requests with a valid `X-Twilio-Signature`. Without a callback,
   Twilio can still accept outbound messages, but later delivery updates will
   not reach the application.
4. To run daily reminders, schedule this command with Windows Task Scheduler:

   ```powershell
   .\.venv\Scripts\flask.exe --app app send-event-reminders --days-before 1
   ```

   The command sends reminders for event and concert bookings on the target
   date, once per booking. It only contacts active, opted-in customer accounts.

For an authorized local smoke test, add the test customer's own mobile number
to their account in `+91` format, opt in to SMS from the customer dashboard,
and make one event or concert booking. Check `/admin/sms-history` for the
provider response. `Accepted` confirms only that Twilio accepted the request;
`Delivered` requires a subsequent signed delivery callback. Do not test against
any number without its owner's consent.

Never commit `.env` or put credentials in frontend code. Real SMS delivery
requires valid Twilio credentials and approved routing. Twilio acceptance is
not proof of handset delivery; a `delivered` status is recorded only when
confirmed by Twilio. Twilio's
[India SMS guidance](https://www.twilio.com/en-us/guidelines/in/sms)
describes current domestic DLT and international-route requirements.

## Clearly labeled demo integrations

Passwords are hashed with Werkzeug and authorization is enforced by the
application, but this college demo is not a substitute for a production security
review, account verification, rate limiting, or operational monitoring. SQLite
migrations preserve existing records; pre-existing users have no password hash
until an admin sets one with the CLI command above.

AI and analytics output is labeled **Demo Predictions** and uses illustrative
sample data. **Estimated Revenue** is calculated from demo ticket records;
**Simulated Payment** does not collect money. Email, waitlist alerts and other
non-SMS notices remain simulated. Payment confirmation and refund SMS are not
sent because this project has no real payment or refund provider. Live weather,
vendor inventory, and concert inventory are not connected. Invitation sharing
opens user-configured apps. Bootstrap and Chart.js are included from public CDNs
in dashboard pages.
