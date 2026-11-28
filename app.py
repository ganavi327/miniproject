import io
import json
import os
import secrets
import sqlite3
import uuid
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote

import qrcode
import qrcode.image.svg
import click
from dotenv import load_dotenv
from flask import Flask, Response, jsonify, redirect, render_template, request, session, url_for
from flask_login import LoginManager, current_user, login_user, logout_user
from flask_wtf import CSRFProtect
from sklearn.cluster import KMeans
from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LinearRegression
from sklearn.metrics.pairwise import cosine_similarity
from sklearn.naive_bayes import MultinomialNB
from sklearn.pipeline import make_pipeline
from sklearn.tree import DecisionTreeRegressor
from werkzeug.security import check_password_hash, generate_password_hash

from modules.admin import admin_api, valid_email
from modules.analytics import build_admin_analytics
from modules.auth import User, load_user, role_required
from modules.dashboards import dashboard_pages
from modules.database import get_db as module_get_db
from modules.database import init_db as module_init_db
from modules.forms import LoginForm, RegistrationForm
from modules.notifications import record_simulated_notification
from modules.sms import (
    normalize_indian_mobile,
    send_user_sms,
    update_delivery_from_callback,
    validate_twilio_callback,
)


load_dotenv(Path(__file__).with_name(".env"), override=False)

app = Flask(__name__)
DB_PATH = Path(__file__).with_name("event_manager.db")
is_production = os.environ.get("FLASK_ENV", "").lower() == "production"
configured_secret = os.environ.get("PRERAVI_SECRET_KEY")
if is_production and not configured_secret:
    raise RuntimeError("PRERAVI_SECRET_KEY must be configured in production.")
if not configured_secret:
    dev_secret_file = Path(__file__).with_name(".preravi_dev_secret")
    if dev_secret_file.exists():
        configured_secret = dev_secret_file.read_text(encoding="utf-8").strip()
    if not configured_secret:
        configured_secret = secrets.token_hex(32)
        dev_secret_file.write_text(configured_secret, encoding="utf-8")
app.config.update(
    SECRET_KEY=configured_secret,
    WTF_CSRF_ENABLED=True,
    WTF_CSRF_TIME_LIMIT=3600,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=is_production or os.environ.get("PRERAVI_COOKIE_SECURE") == "1",
    SESSION_COOKIE_SAMESITE="Lax",
    REMEMBER_COOKIE_HTTPONLY=True,
    REMEMBER_COOKIE_SECURE=is_production or os.environ.get("PRERAVI_COOKIE_SECURE") == "1",
    REMEMBER_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(minutes=60),
    SESSION_REFRESH_EACH_REQUEST=True,
    SESSION_PROTECTION="basic",
)
app.config["DATABASE_PATH"] = str(DB_PATH)
csrf = CSRFProtect(app)
login_manager = LoginManager(app)
login_manager.session_protection = "basic"
login_manager.user_loader(load_user)


@login_manager.unauthorized_handler
def handle_unauthorized():
    if request.path.startswith("/api/"):
        return jsonify({"message": "Authentication is required."}), 401
    if request.path.startswith("/admin"):
        destination = "admin_login"
    elif request.path.startswith("/employee"):
        destination = "employee_login"
    else:
        destination = "customer_login"
    return redirect(url_for(destination))


app.register_blueprint(admin_api)
app.register_blueprint(dashboard_pages)

EVENTS = {
    "Marriage": "Complete marriage planning, from venue to guest hospitality.",
    "Baby Shower": "Decor, food, photography and guest arrangements.",
    "Haldi Ceremony": "Theme decor, rituals setup and refreshment planning.",
    "Engagement": "Stage, seating, music and celebration arrangements.",
    "Naming Ceremony": "Ceremony setup, food and family hospitality.",
}

CONCERT_SEED = [
    ("Indie Nights Live", "The Paper Kites", "Indie", "Phoenix Arena", "Pune", "2026-12-18", 600, 899),
    ("Rhythm of India", "Ritviz", "Electronic", "Skyline Grounds", "Mumbai", "2026-12-22", 900, 1299),
    ("Acoustic Stories", "Prateek Kuhad", "Indie", "Riverside Stage", "Pune", "2027-01-08", 500, 699),
    ("The Live Collective", "When Chai Met Toast", "Folk", "Phoenix Arena", "Bengaluru", "2027-01-16", 750, 999),
]

ARTIST_POPULARITY = {
    "The Paper Kites": 78,
    "Ritviz": 91,
    "Prateek Kuhad": 89,
    "When Chai Met Toast": 82,
}

VENDORS = [
    {"name": "Marigold Moments", "type": "Decorator", "rating": 4.8, "price": 45000, "tags": ["traditional", "floral", "marriage"]},
    {"name": "Bluebell Events", "type": "Decorator", "rating": 4.6, "price": 28000, "tags": ["modern", "minimal", "engagement"]},
    {"name": "Saffron Table", "type": "Caterer", "rating": 4.7, "price": 650, "tags": ["vegetarian", "traditional", "food"]},
    {"name": "Frame & Light", "type": "Photographer", "rating": 4.9, "price": 32000, "tags": ["photography", "modern", "marriage"]},
]

HISTORICAL_BUDGETS = {
    "Marriage": [(50, 180000), (100, 310000), (200, 540000), (350, 880000), (500, 1210000)],
    "Baby Shower": [(20, 35000), (40, 62000), (75, 108000), (120, 166000)],
    "Haldi Ceremony": [(30, 42000), (60, 78000), (100, 124000), (180, 214000)],
    "Engagement": [(40, 80000), (80, 146000), (150, 252000), (250, 395000)],
    "Naming Ceremony": [(20, 28000), (50, 57000), (100, 103000), (150, 149000)],
}

EVENT_RSVP_HISTORY = {
    "Marriage": [(100, 82), (250, 210), (400, 336)],
    "Baby Shower": [(35, 30), (60, 49), (100, 84)],
    "Haldi Ceremony": [(50, 42), (90, 75), (160, 130)],
    "Engagement": [(70, 58), (140, 116), (220, 180)],
    "Naming Ceremony": [(40, 35), (80, 68), (130, 106)],
}

SENTIMENT_MODEL = make_pipeline(
    TfidfVectorizer(ngram_range=(1, 2), lowercase=True),
    MultinomialNB(),
).fit(
    [
        "excellent amazing wonderful great service",
        "beautiful perfect event we loved it",
        "helpful staff and a smooth experience",
        "the best celebration, everything was great",
        "amazing food and wonderful decorations",
        "good service, we enjoyed the concert",
        "bad poor service and a disappointing event",
        "terrible experience, the staff were rude",
        "late delivery and awful decorations",
        "the worst concert, a waste of money",
        "very slow service and poor sound",
        "disappointed with the expensive package",
        "the event was okay and it happened yesterday",
        "the concert starts at seven in the evening",
        "we attended the program with our family",
        "the venue is located near the city center",
    ],
    ["Positive"] * 6 + ["Negative"] * 6 + ["Neutral"] * 4,
)

BUDGET_MODELS = {
    name: LinearRegression().fit(
        [[guests] for guests, _ in points],
        [cost for _, cost in points],
    )
    for name, points in HISTORICAL_BUDGETS.items()
}

_attendance_training = [
    ([capacity, demand], round(capacity * (0.66 + 0.28 * demand)))
    for capacity in (200, 400, 600, 900, 1200, 1600)
    for demand in (0, 0.1, 0.25, 0.4, 0.6, 0.8, 1)
]
ATTENDANCE_MODEL = RandomForestRegressor(n_estimators=80, random_state=42).fit(
    [row[0] for row in _attendance_training],
    [row[1] for row in _attendance_training],
)

_demand_samples = [index / 20 for index in range(21)]
DEMAND_MODEL = DecisionTreeRegressor(max_depth=4, random_state=42).fit(
    [[demand] for demand in _demand_samples],
    [1 + demand * 0.35 for demand in _demand_samples],
)

_success_training = [
    ([budget_ratio, attendance, readiness], int(budget_ratio >= 0.8 and attendance >= 0.65 and readiness >= 0.5))
    for budget_ratio in (0.5, 0.75, 0.9, 1.0, 1.15, 1.4)
    for attendance in (0.5, 0.65, 0.75, 0.85, 0.95)
    for readiness in (0.3, 0.6, 0.9)
]
SUCCESS_MODEL = RandomForestClassifier(n_estimators=80, random_state=42).fit(
    [row[0] for row in _success_training],
    [row[1] for row in _success_training],
)

_segment_examples = [
    [cost / 1000, guests]
    for points in HISTORICAL_BUDGETS.values()
    for guests, cost in points
]
SEGMENT_MODEL = KMeans(n_clusters=3, n_init=10, random_state=42).fit(_segment_examples)
_segment_order = sorted(
    range(3), key=lambda index: SEGMENT_MODEL.cluster_centers_[index][0]
)
SEGMENT_NAMES = {
    cluster: name
    for cluster, name in zip(_segment_order, ("Value-focused", "Balanced", "Premium"))
}


def get_db():
    return module_get_db(DB_PATH)


def init_db():
    app.config["DATABASE_PATH"] = str(DB_PATH)
    with app.app_context():
        module_init_db(EVENTS, CONCERT_SEED, ARTIST_POPULARITY, VENDORS)


def get_event_catalog():
    with get_db() as connection:
        rows = connection.execute(
            "SELECT name, description FROM event_catalog WHERE active=1 ORDER BY id"
        ).fetchall()
    return {row["name"]: row["description"] for row in rows}


def request_data():
    return request.get_json(silent=True) or request.form


def json_error(message, status=400):
    return jsonify({"success": False, "message": message}), status


def linear_estimate(event_type, guests):
    """Predict event cost with a fitted linear regression model."""
    model_event_type = event_type if event_type in BUDGET_MODELS else "Marriage"
    return max(0, round(float(BUDGET_MODELS[model_event_type].predict([[guests]])[0])))


def classify_sentiment(text):
    return str(SENTIMENT_MODEL.predict([text])[0])


def customer_segment(budget, guests):
    assigned = int(SEGMENT_MODEL.predict([[budget / 1000, guests]])[0])
    return SEGMENT_NAMES[assigned]


def seat_statuses(connection, concert):
    taken = set()
    tickets = connection.execute(
        "SELECT seat_numbers FROM concert_tickets WHERE concert_id=? AND status!='Cancelled'",
        (concert["id"],),
    ).fetchall()
    for ticket in tickets:
        taken.update(json.loads(ticket["seat_numbers"]))
    reserved = {"A1", "A2"}
    seat_count = min(concert["capacity"], 30)
    return [
        {
            "seat": f"{chr(65 + index // 6)}{index % 6 + 1}",
            "status": "booked" if f"{chr(65 + index // 6)}{index % 6 + 1}" in taken
            else "reserved" if f"{chr(65 + index // 6)}{index % 6 + 1}" in reserved
            else "available",
        }
        for index in range(seat_count)
    ]


def concert_payload(connection, concert):
    booked = connection.execute(
        "SELECT COALESCE(SUM(quantity), 0) FROM concert_tickets WHERE concert_id=? AND status!='Cancelled'",
        (concert["id"],),
    ).fetchone()[0]
    demand = booked / max(concert["capacity"], 1)
    price_multiplier = float(DEMAND_MODEL.predict([[demand]])[0])
    dynamic_price = round(concert["base_price"] * price_multiplier)
    tickets_left = max(concert["capacity"] - booked, 0)
    seats = seat_statuses(connection, concert)
    preferred = sorted(
        (seat for seat in seats if seat["status"] == "available"),
        key=lambda seat: (abs(int(seat["seat"][1:]) - 3.5), seat["seat"]),
    )[:4]
    return {
        **dict(concert),
        "booked": booked,
        "tickets_left": tickets_left,
        "demand_percent": round(demand * 100),
        "dynamic_price": dynamic_price,
        "pricing_method": "Scikit-learn DecisionTreeRegressor trained on illustrative booking-demand samples.",
        "popularity_score": min(
            99, ARTIST_POPULARITY.get(concert["artist"], 60) + round(demand * 20)
        ),
        "artist_profile": (
            dict(connection.execute(
                "SELECT id, name, genre, bio, popularity, image_path FROM artists WHERE id=? AND active=1",
                (concert["artist_id"],),
            ).fetchone())
            if concert["artist_id"] and connection.execute(
                "SELECT 1 FROM artists WHERE id=? AND active=1", (concert["artist_id"],)
            ).fetchone()
            else None
        ),
        "predicted_attendance": min(
            concert["capacity"],
            max(0, round(float(ATTENDANCE_MODEL.predict([[concert["capacity"], demand]])[0]))),
        ),
        "attendance_method": "Scikit-learn RandomForestRegressor trained on illustrative attendance samples.",
        "seats": seats,
        "recommended_seats": [seat["seat"] for seat in preferred],
    }


@app.route("/")
def home():
    if current_user.is_authenticated:
        return redirect(url_for({
            "customer": "dashboard_pages.customer_dashboard",
            "employee": "dashboard_pages.employee_dashboard",
            "admin": "admin",
        }[current_user.role]))
    return redirect(url_for("login"))


@app.route("/home")
def public_home():
    return render_template(
        "index.html",
        events=get_event_catalog(),
        customer_email=current_user.email if current_user.is_authenticated else "",
    )


@app.route("/features")
def features():
    return render_template("features.html")


@app.route("/planner")
def planner_page():
    return render_template("planner.html", events=get_event_catalog())


@app.route("/concerts")
def concerts_page():
    return render_template("concerts.html")


@app.route("/guests")
@role_required("customer")
def guests_page():
    return render_template("guests.html")


@app.route("/menu")
@role_required("customer")
def menu_page():
    return render_template("menu.html")


@app.route("/invitations")
@role_required("customer")
def invitations_page():
    return render_template("invitations.html")


@app.route("/feedback")
@role_required("customer")
def feedback_page():
    return render_template("feedback.html")


@app.route("/admin")
@role_required("admin")
def admin():
    return render_template("admin_dashboard.html")


@app.route("/admin/sms-history")
@role_required("admin")
def admin_sms_history():
    return render_template("admin_sms_history.html")


ROLE_DASHBOARD_ENDPOINTS = {
    "customer": "dashboard_pages.customer_dashboard",
    "employee": "dashboard_pages.employee_dashboard",
    "admin": "admin",
}


def sign_in(email, password, role):
    with get_db() as connection:
        row = connection.execute(
            "SELECT * FROM users WHERE lower(email)=lower(?) AND status='Active'",
            (email.strip().lower(),),
        ).fetchone()
    if (
        not row
        or row["role"] != role
        or not row["password_hash"]
        or not check_password_hash(row["password_hash"], password)
    ):
        return False
    session.clear()
    login_user(User(row), fresh=True)
    session.permanent = True
    return True


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for(ROLE_DASHBOARD_ENDPOINTS[current_user.role]))
    form = LoginForm()
    role = (
        request.form.get("role")
        or request.args.get("role")
        or "customer"
    ).strip().lower()
    role_error = None
    if request.method == "POST":
        if role not in ROLE_DASHBOARD_ENDPOINTS:
            role_error = "Choose Admin, Employee, or Customer."
        elif form.validate_on_submit():
            if sign_in(form.email.data, form.password.data, role):
                return redirect(url_for(ROLE_DASHBOARD_ENDPOINTS[role]))
            form.password.errors.append("Invalid email or password.")
    if role not in ROLE_DASHBOARD_ENDPOINTS:
        role = "customer"
    return render_template(
        "login.html",
        form=form,
        selected_role=role,
        role_error=role_error,
    )


@app.route("/forgot-password")
def forgot_password():
    return render_template("forgot_password.html")


def authenticate_form(form, role, template, destination):
    if form.validate_on_submit():
        if not sign_in(form.email.data, form.password.data, role):
            form.password.errors.append("Invalid email or password.")
        else:
            return redirect(url_for(destination))
    return render_template(template, form=form)


@app.route("/customer-login", methods=["GET", "POST"])
def customer_login():
    return authenticate_form(
        LoginForm(),
        "customer",
        "customer_login.html",
        "dashboard_pages.customer_dashboard",
    )


@app.route("/customer-register", methods=["GET", "POST"])
def customer_register():
    form = RegistrationForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        phone = normalize_indian_mobile(form.phone.data)
        try:
            with get_db() as connection:
                cursor = connection.execute(
                    """
                    INSERT INTO users
                        (full_name, email, phone, password_hash, role, sms_consent)
                    VALUES (?, ?, ?, ?, 'customer', ?)
                    """,
                    (
                        form.full_name.data.strip(),
                        email,
                        phone,
                        generate_password_hash(form.password.data),
                        int(form.sms_consent.data),
                    ),
                )
                row = connection.execute(
                    "SELECT * FROM users WHERE id=?", (cursor.lastrowid,)
                ).fetchone()
        except sqlite3.IntegrityError:
            form.email.errors.append("An account already exists for that email.")
        else:
            session.clear()
            login_user(User(row), fresh=True)
            session.permanent = True
            return redirect(url_for("dashboard_pages.customer_dashboard"))
    return render_template("customer_register.html", form=form)


@app.route("/employee-login", methods=["GET", "POST"])
def employee_login():
    return authenticate_form(
        LoginForm(),
        "employee",
        "employee_login.html",
        "dashboard_pages.employee_dashboard",
    )


@app.route("/admin-login", methods=["GET", "POST"])
def admin_login():
    return authenticate_form(
        LoginForm(),
        "admin",
        "admin_login.html",
        "admin",
    )


@app.route("/logout", methods=["POST"])
@role_required("customer", "employee", "admin")
def logout():
    logout_user()
    session.clear()
    return redirect("/")


@app.cli.command("create-admin")
@click.option("--name", prompt=True, help="Name for the initial admin account.")
@click.option("--email", prompt=True, help="Email for the initial admin account.")
@click.option("--phone", prompt=True, help="Phone number for the initial admin account.")
@click.option(
    "--password",
    prompt=True,
    hide_input=True,
    confirmation_prompt=True,
    help="Use at least 12 characters.",
)
def create_admin(name, email, phone, password):
    """Create the first administrator using a securely hashed password."""
    email = email.strip().lower()
    name = name.strip()
    try:
        phone = normalize_indian_mobile(phone)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    if (
        not name
        or len(name) > 120
        or len(email) > 254
        or not valid_email(email)
        or len(password) < 12
        or len(password) > 128
    ):
        raise click.ClickException(
            "Enter a valid name, email, phone, and a 12-128 character password."
        )
    with get_db() as connection:
        exists = connection.execute(
            "SELECT 1 FROM users WHERE role='admin' AND status='Active' LIMIT 1"
        ).fetchone()
        if exists:
            raise click.ClickException("An active admin already exists.")
        try:
            connection.execute(
                """
                INSERT INTO users (full_name, email, phone, password_hash, role)
                VALUES (?, ?, ?, ?, 'admin')
                """,
                (name, email, phone, generate_password_hash(password)),
            )
        except sqlite3.IntegrityError as exc:
            raise click.ClickException("An account already uses that email.") from exc
    click.echo("Admin account created. Keep the password private.")


@app.cli.command("set-user-password")
@click.option("--email", prompt=True, help="Email for the existing account.")
@click.option(
    "--password",
    prompt=True,
    hide_input=True,
    confirmation_prompt=True,
    help="Use at least 12 characters.",
)
def set_user_password(email, password):
    """Set or reset a password for a migrated account."""
    if len(password) < 12 or len(password) > 128:
        raise click.ClickException("Password must be between 12 and 128 characters.")
    with get_db() as connection:
        cursor = connection.execute(
            "UPDATE users SET password_hash=? WHERE lower(email)=lower(?)",
            (generate_password_hash(password), email.strip()),
        )
        if not cursor.rowcount:
            raise click.ClickException("No account exists for that email.")
    click.echo("Password updated.")


@app.cli.command("send-event-reminders")
@click.option(
    "--days-before",
    type=click.IntRange(0, 30),
    default=1,
    show_default=True,
    help="Send reminders for events this many days away.",
)
def send_event_reminders(days_before):
    """Send opted-in customers reminders for event and concert bookings."""
    reminder_date = (date.today() + timedelta(days=days_before)).isoformat()
    with get_db() as connection:
        event_bookings = connection.execute(
            """
            SELECT bookings.id, bookings.event_type, bookings.date, bookings.status,
                users.id AS user_id, users.email, users.full_name
            FROM bookings JOIN users
                ON users.id=bookings.user_id
                OR (bookings.user_id IS NULL AND lower(users.email)=lower(bookings.email))
            WHERE bookings.date=? AND bookings.status!='Cancelled'
            """,
            (reminder_date,),
        ).fetchall()
        concert_tickets = connection.execute(
            """
            SELECT concert_tickets.id, concert_tickets.status, concerts.title,
                concerts.event_date, users.id AS user_id, users.email,
                users.full_name
            FROM concert_tickets
            JOIN concerts ON concerts.id=concert_tickets.concert_id
            JOIN users ON users.id=concert_tickets.user_id
                OR (concert_tickets.user_id IS NULL
                    AND lower(users.email)=lower(concert_tickets.email))
            WHERE concerts.event_date=? AND concert_tickets.status!='Cancelled'
            """,
            (reminder_date,),
        ).fetchall()

    totals = {"sent": 0, "pending": 0, "failed": 0, "skipped": 0}
    for booking in event_bookings:
        delivery = send_user_sms(
            user_id=booking["user_id"],
            email=booking["email"],
            purpose="event_reminder",
            values={
                "customer_name": booking["full_name"],
                "item_type": "event",
                "booking_id": str(booking["id"]),
                "item_name": booking["event_type"],
                "booking_date": booking["date"],
                "status": booking["status"],
            },
            related_type="event_booking",
            related_id=booking["id"],
        )
        if delivery and delivery["status"] in totals:
            totals[delivery["status"]] += 1
    for ticket in concert_tickets:
        delivery = send_user_sms(
            user_id=ticket["user_id"],
            email=ticket["email"],
            purpose="concert_reminder",
            values={
                "customer_name": ticket["full_name"],
                "item_type": "concert",
                "booking_id": str(ticket["id"]),
                "item_name": ticket["title"],
                "booking_date": ticket["event_date"],
                "status": ticket["status"],
            },
            related_type="concert_ticket",
            related_id=ticket["id"],
        )
        if delivery and delivery["status"] in totals:
            totals[delivery["status"]] += 1
    click.echo(
        "Reminder attempts for {}: sent={}, pending={}, failed={}, skipped={}.".format(
            reminder_date,
            totals["sent"],
            totals["pending"],
            totals["failed"],
            totals["skipped"],
        )
    )


@app.route("/api/login", methods=["POST"])
def api_login():
    data = request_data()
    role = (data.get("role") or "customer").strip().lower()
    if role not in ("customer", "employee", "admin"):
        return json_error("Choose a valid account role.")
    form = LoginForm(
        data={"email": (data.get("email") or "").strip(), "password": data.get("password", "")},
        meta={"csrf": False},
    )
    if not form.validate():
        return json_error("Enter a valid email address and password.")
    email = form.email.data.strip().lower()
    if not sign_in(email, form.password.data, role):
        return json_error("Invalid email or password.", 401)
    return jsonify({
        "success": True,
        "message": "Signed in successfully.",
        "redirect": url_for(ROLE_DASHBOARD_ENDPOINTS[role]),
    })


@app.route("/api/webhooks/twilio/sms-status", methods=["POST"])
@csrf.exempt
def twilio_sms_status():
    signature = request.headers.get("X-Twilio-Signature", "")
    if not validate_twilio_callback(signature, request.form):
        return jsonify({"message": "Invalid Twilio signature."}), 403
    if not update_delivery_from_callback(request.form):
        return jsonify({"message": "SMS delivery record not found."}), 404
    return "", 204


@app.route("/api/bookings", methods=["POST"])
@role_required("customer")
def create_booking():
    data = request_data()
    required = ("name", "phone", "event_type", "venue_option")
    if any(not str(data.get(field, "")).strip() for field in required):
        return json_error("Please complete all required fields.")
    email = current_user.email
    with get_db() as connection:
        cursor = connection.execute(
            """
            INSERT INTO bookings
                (name, phone, email, event_type, venue_option, location, guests, date, user_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["name"].strip(), data["phone"].strip(),
                email, data["event_type"].strip(),
                data["venue_option"].strip(), data.get("location", "").strip(),
                int(data["guests"]) if str(data.get("guests", "")).isdigit() else None,
                data.get("date", "").strip(), int(current_user.get_id()),
            ),
        )
        booking_id = cursor.lastrowid
        record_simulated_notification(
            connection,
            email,
            None,
            f"Demo email confirmation for event booking #{booking_id}.",
        )
    send_user_sms(
        user_id=int(current_user.get_id()),
        email=current_user.email,
        purpose="event_booking_confirmation",
        values={
            "customer_name": current_user.full_name,
            "item_type": "event",
            "booking_id": str(booking_id),
            "item_name": data["event_type"].strip(),
            "booking_date": data.get("date", "").strip() or "to be scheduled",
            "status": "Pending",
        },
        related_type="event_booking",
        related_id=booking_id,
    )
    return jsonify({"success": True, "message": f"Booking request #{booking_id} submitted.", "booking_id": booking_id}), 201


@app.route("/api/contact", methods=["POST"])
def contact():
    data = request_data()
    if any(not str(data.get(field, "")).strip() for field in ("name", "email", "message")):
        return json_error("Name, email and message are required.")
    with get_db() as connection:
        connection.execute(
            "INSERT INTO contact_messages (name, email, phone, message) VALUES (?, ?, ?, ?)",
            (data["name"].strip(), data["email"].strip(), data.get("phone", "").strip(), data["message"].strip()),
        )
    return jsonify({"success": True, "message": "Enquiry saved. This demo does not send email or SMS."})


@app.route("/api/features/planner", methods=["POST"])
def event_planner():
    data = request_data()
    event_type = str(data.get("event_type") or "Marriage").strip()
    event_catalog = get_event_catalog()
    if event_type not in event_catalog:
        return json_error("Choose a supported event type.")
    theme = str(data.get("theme") or "traditional").strip().lower()
    if theme not in ("traditional", "modern", "floral", "minimal"):
        return json_error("Choose a supported decoration style.")
    venue_option = str(data.get("venue_option") or "With Place").strip()
    if venue_option not in ("With Place", "Without Place"):
        return json_error("Choose a supported venue option.")
    try:
        guests = max(1, min(int(data.get("guests", 100)), 10000))
        budget = max(0, int(data.get("budget", 250000)))
    except (TypeError, ValueError):
        return json_error("Guest count and budget must be numbers.")
    outdoor = data.get("outdoor") == "true"
    predicted_budget = linear_estimate(event_type, guests)
    if venue_option == "Without Place":
        predicted_budget = round(predicted_budget * 0.78)
    model_event_type = event_type if event_type in EVENT_RSVP_HISTORY else "Marriage"
    sample_invited, sample_attending = zip(*EVENT_RSVP_HISTORY[model_event_type])
    attendance_rate = sum(sample_attending) / sum(sample_invited)
    guest_estimate = round(guests * attendance_rate)
    options = [
        {"name": "Essential", "price": round(predicted_budget * 0.78), "includes": "Venue setup, basic decor, menu and event checklist"},
        {"name": "Signature", "price": predicted_budget, "includes": "Enhanced decor, catering, photography and event timeline"},
        {"name": "Premium", "price": round(predicted_budget * 1.28), "includes": "Premium venue, full decor, photography and guest support"},
    ]
    within_budget = [option for option in options if option["price"] <= budget]
    with get_db() as connection:
        vendor_rows = connection.execute(
            """
            SELECT name, category, service_area, rating, estimated_price
            FROM vendors WHERE active=1 ORDER BY rating DESC, name
            """
        ).fetchall()
    relevant_vendors = [
        {
            "name": row["name"],
            "type": row["category"],
            "rating": row["rating"],
            "price": row["estimated_price"],
            "tags": [tag.strip().lower() for tag in row["service_area"].split(",") if tag.strip()],
        }
        for row in vendor_rows
    ]
    relevant_vendors.sort(
        key=lambda vendor: (theme.lower() in vendor["tags"], vendor["rating"]),
        reverse=True,
    )
    seasonal_note = (
        "Outdoor events need a rain and heat contingency. Forecast is not connected to a live weather service."
        if outdoor else "Indoor event selected; a live weather forecast is not connected."
    )
    timeline = [
        {"time": "09:00", "task": "Vendor access and venue setup"},
        {"time": "11:00", "task": "Decor and sound check"},
        {"time": "13:00", "task": "Guest arrival and welcome"},
        {"time": "14:00", "task": f"{event_type} ceremony"},
        {"time": "16:00", "task": "Food service and photography"},
    ]
    event_names = list(event_catalog)
    event_documents = [f"{name} {description}" for name, description in event_catalog.items()]
    event_vectorizer = TfidfVectorizer().fit(event_documents + [f"{event_type} {theme} {event_type}"])
    event_vectors = event_vectorizer.transform(event_documents)
    preference_vector = event_vectorizer.transform([f"{event_type} {theme}"])
    event_scores = cosine_similarity(preference_vector, event_vectors)[0]
    related_events = [
        event_names[index]
        for index in event_scores.argsort()[::-1]
        if event_names[index] != event_type
    ][:3]
    success_probability = float(SUCCESS_MODEL.predict_proba([[
        budget / max(predicted_budget, 1), 0.84, 0.6
    ]])[0][1])
    success_score = round(success_probability * 100)
    return jsonify({
        "success": True,
        "event_type": event_type,
        "venue_option": venue_option,
        "theme_ideas": [
            f"{theme.title()} palette: ivory, sage and warm gold",
            f"{theme.title()} florals with a photo-friendly entrance",
            "Preview concept only: final decor depends on venue and vendor.",
        ],
        "predicted_budget": predicted_budget,
        "budget_method": (
            f"Scikit-learn LinearRegression fitted to bundled {model_event_type} sample costs; "
            "planning estimate only."
        ),
        "predicted_attendance": guest_estimate,
        "attendance_method": (
            f"Estimated from the {model_event_type} sample RSVP history "
            f"({attendance_rate:.0%} average attendance); replace with real historical data."
        ),
        "package_recommendations": options,
        "within_budget": within_budget,
        "vendors": relevant_vendors,
        "menu_ideas": ["Welcome drinks", "Seasonal starters", "Regional main course", "Dessert counter"],
        "weather_note": seasonal_note,
        "timeline": timeline,
        "checklist": ["Confirm venue", "Choose decor theme", "Finalize menu", "Send invitations", "Confirm vendors"],
        "customer_cluster": customer_segment(budget, guests),
        "success_prediction": success_score,
        "success_method": "Scikit-learn RandomForestClassifier trained on illustrative project data; not a validated satisfaction model.",
        "event_recommendations": related_events or [name for name in event_catalog if name != event_type][:3],
        "venue_adjustment_note": "Without Place package estimate excludes a venue; confirm vendor quotes before booking.",
    })


@app.route("/api/features/guests", methods=["GET", "POST"])
@role_required("customer")
def guest_list():
    with get_db() as connection:
        if request.method == "GET":
            event_name = request.args.get("event", "My Event")
            rows = connection.execute(
                "SELECT * FROM guests WHERE user_id=? AND event_name=? ORDER BY id DESC",
                (int(current_user.get_id()), event_name),
            ).fetchall()
            return jsonify([dict(row) for row in rows])
        data = request_data()
        name = (data.get("name") or "").strip()
        event_name = (data.get("event_name") or "My Event").strip()
        if not name:
            return json_error("Guest name is required.")
        cursor = connection.execute(
            """
            INSERT INTO guests (event_name, name, email, phone, user_id)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                event_name,
                name,
                data.get("email", "").strip(),
                data.get("phone", "").strip(),
                int(current_user.get_id()),
            ),
        )
        return jsonify({"success": True, "id": cursor.lastrowid, "message": "Guest added."}), 201


@app.route("/api/features/guests/<int:guest_id>", methods=["PATCH", "DELETE"])
@role_required("customer")
def update_guest(guest_id):
    with get_db() as connection:
        if request.method == "DELETE":
            cursor = connection.execute(
                "DELETE FROM guests WHERE id=? AND user_id=?",
                (guest_id, int(current_user.get_id())),
            )
            if not cursor.rowcount:
                return json_error("Guest not found.", 404)
            return jsonify({"success": True, "message": "Guest removed."})
        data = request_data()
        rsvp = data.get("rsvp")
        if rsvp not in ("Pending", "Accepted", "Declined"):
            return json_error("RSVP must be Pending, Accepted, or Declined.")
        cursor = connection.execute(
            "UPDATE guests SET rsvp=? WHERE id=? AND user_id=?",
            (rsvp, guest_id, int(current_user.get_id())),
        )
        if not cursor.rowcount:
            return json_error("Guest not found.", 404)
        return jsonify({"success": True, "message": "RSVP updated."})


@app.route("/api/features/invitation", methods=["POST"])
@role_required("customer")
def invitation():
    data = request_data()
    title = (data.get("title") or "You're invited").strip()
    event_name = (data.get("event_name") or "our celebration").strip()
    event_date = (data.get("date") or "Date to be announced").strip()
    message = f"{title}! Join us for {event_name} on {event_date}. Reply to let us know if you can attend."
    return jsonify({
        "success": True,
        "message": message,
        "whatsapp_url": "https://wa.me/?text=" + quote(message),
        "sms_url": "sms:?body=" + quote(message),
        "email_subject": title,
        "email_body": message,
    })


@app.route("/api/features/menu", methods=["GET", "POST"])
@role_required("customer")
def event_menu():
    with get_db() as connection:
        if request.method == "GET":
            event_name = request.args.get("event", "My Event")
            row = connection.execute(
                "SELECT items FROM user_event_menus WHERE user_id=? AND event_name=?",
                (int(current_user.get_id()), event_name),
            ).fetchone()
            return jsonify({"event_name": event_name, "items": json.loads(row["items"]) if row else []})
        data = request_data()
        event_name = (data.get("event_name") or "My Event").strip()
        items = data.get("items", [])
        if isinstance(items, str):
            items = [items]
        if not isinstance(items, list):
            return json_error("Menu items must be a list.")
        clean_items = [str(item).strip() for item in items if str(item).strip()]
        connection.execute(
            """
            INSERT INTO user_event_menus (user_id, event_name, items) VALUES (?, ?, ?)
            ON CONFLICT(user_id, event_name) DO UPDATE SET items=excluded.items
            """,
            (int(current_user.get_id()), event_name, json.dumps(clean_items)),
        )
    return jsonify({"success": True, "message": "Menu saved.", "items": clean_items})


@app.route("/api/features/checklist", methods=["GET", "POST"])
@role_required("customer")
def checklist():
    with get_db() as connection:
        if request.method == "GET":
            user_id = int(current_user.get_id())
            for task in (
                "Confirm venue and event date",
                "Finalize decoration and theme",
                "Confirm catering and menu",
                "Send invitations and track RSVPs",
                "Confirm vendors and event timeline",
            ):
                connection.execute(
                    """
                    INSERT INTO checklists (event_name, task, user_id)
                    SELECT 'My Event', ?, ?
                    WHERE NOT EXISTS (
                        SELECT 1 FROM checklists
                        WHERE user_id=? AND event_name='My Event' AND task=?
                    )
                    """,
                    (task, user_id, user_id, task),
                )
            rows = connection.execute(
                "SELECT * FROM checklists WHERE user_id=? ORDER BY id", (user_id,)
            ).fetchall()
            return jsonify([dict(row) for row in rows])
        data = request_data()
        task = (data.get("task") or "").strip()
        if not task:
            return json_error("Task description is required.")
        cursor = connection.execute(
            "INSERT INTO checklists (event_name, task, user_id) VALUES (?, ?, ?)",
            (data.get("event_name", "My Event").strip(), task, int(current_user.get_id())),
        )
        return jsonify({"success": True, "id": cursor.lastrowid, "message": "Checklist item added."}), 201


@app.route("/api/features/checklist/<int:task_id>", methods=["PATCH", "DELETE"])
@role_required("customer")
def update_checklist(task_id):
    with get_db() as connection:
        if request.method == "DELETE":
            cursor = connection.execute(
                "DELETE FROM checklists WHERE id=? AND user_id=?",
                (task_id, int(current_user.get_id())),
            )
            if not cursor.rowcount:
                return json_error("Checklist item not found.", 404)
            return jsonify({"success": True})
        data = request_data()
        done = 1 if data.get("done") in (True, 1, "1", "true", "on") else 0
        cursor = connection.execute(
            "UPDATE checklists SET done=? WHERE id=? AND user_id=?",
            (done, task_id, int(current_user.get_id())),
        )
        if not cursor.rowcount:
            return json_error("Checklist item not found.", 404)
        return jsonify({"success": True})


@app.route("/api/concerts")
def concerts():
    query = request.args.get("q", "").strip().lower()
    genre = request.args.get("genre", "").strip().lower()
    city = request.args.get("city", "").strip().lower()
    with get_db() as connection:
        rows = connection.execute(
            "SELECT * FROM concerts WHERE active=1 ORDER BY event_date, event_time"
        ).fetchall()
        result = []
        for row in rows:
            if query and query not in " ".join((row["title"], row["artist"], row["genre"], row["city"])).lower():
                continue
            if genre and genre not in row["genre"].lower():
                continue
            if city and city not in row["city"].lower():
                continue
            result.append(concert_payload(connection, row))
    return jsonify(result)


@app.route("/api/concert-recommendations")
def concert_recommendations():
    genre = request.args.get("genre", "").strip().lower()
    city = request.args.get("city", "").strip().lower()
    with get_db() as connection:
        rows = connection.execute(
            "SELECT * FROM concerts WHERE active=1 ORDER BY event_date, event_time"
        ).fetchall()
        concerts_list = [concert_payload(connection, row) for row in rows]
    documents = [
        f"{concert['title']} {concert['artist']} {concert['genre']} {concert['city']} {concert['venue']}"
        for concert in concerts_list
    ]
    query = f"{genre} {city}".strip()
    if not concerts_list:
        return jsonify({"method": "TF-IDF content similarity.", "recommendations": []})
    vectorizer = TfidfVectorizer().fit(documents + [query or "live music concert"])
    similarities = cosine_similarity(
        vectorizer.transform([query or "live music concert"]),
        vectorizer.transform(documents),
    )[0]
    ranked = sorted(
        zip(concerts_list, similarities),
        key=lambda item: (float(item[1]), item[0]["popularity_score"]),
        reverse=True,
    )
    return jsonify({
        "method": "Scikit-learn TF-IDF and cosine similarity over artist, genre, city and venue; demo popularity breaks ties.",
        "recommendations": [concert for concert, _ in ranked[:3]],
    })


@app.route("/api/concert-bookings", methods=["POST"])
@role_required("customer")
def book_concert():
    data = request_data()
    try:
        concert_id = int(data.get("concert_id", 0))
        seats = data.get("seats", [])
        if isinstance(seats, str):
            seats = json.loads(seats)
        if not isinstance(seats, list) or not 1 <= len(seats) <= 6:
            return json_error("Select between 1 and 6 seats.")
        seats = list(dict.fromkeys(str(seat) for seat in seats))
        if len(seats) > 6:
            return json_error("A group booking can include up to 6 seats.")
    except (TypeError, ValueError, json.JSONDecodeError):
        return json_error("Invalid concert or seat selection.")

    name = (data.get("name") or "").strip()
    email = current_user.email
    name = current_user.full_name
    category = (data.get("category") or "Normal").strip()
    if not name or not email:
        return json_error("Name and email are required.")
    if category not in ("Normal", "Premium", "VIP"):
        return json_error("Choose Normal, Premium, or VIP tickets.")

    with get_db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        concert = connection.execute("SELECT * FROM concerts WHERE id=?", (concert_id,)).fetchone()
        if not concert:
            return json_error("Concert not found.", 404)
        category_multiplier = {"Normal": 1, "Premium": 1.5, "VIP": 2.2}[category]
        current = concert_payload(connection, concert)
        eligible = {seat["seat"] for seat in current["seats"] if seat["status"] == "available"}
        if category == "VIP":
            eligible.update(seat["seat"] for seat in current["seats"] if seat["status"] == "reserved")
        elif any(
            seat["seat"] in seats and seat["status"] == "reserved"
            for seat in current["seats"]
        ):
            return json_error("Reserved front-row seats are available only with VIP tickets.")
        if any(seat not in eligible for seat in seats):
            return json_error("One or more selected seats are no longer available. Refresh the seat map.")
        total = round(current["dynamic_price"] * category_multiplier * len(seats), 2)
        ticket_code = uuid.uuid4().hex[:12].upper()
        cursor = connection.execute(
            """
            INSERT INTO concert_tickets
                (concert_id, customer_name, email, category, seat_numbers, quantity, total, ticket_code, user_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                concert_id, name, email, category, json.dumps(seats), len(seats),
                total, ticket_code, int(current_user.get_id()),
            ),
        )
        ticket_id = cursor.lastrowid
        record_simulated_notification(
            connection,
            email,
            None,
            f"Demo email ticket confirmation for {concert['title']}; ticket code {ticket_code}.",
        )
    send_user_sms(
        user_id=int(current_user.get_id()),
        email=current_user.email,
        purpose="concert_booking_confirmation",
        values={
            "customer_name": current_user.full_name,
            "item_type": "concert",
            "booking_id": str(ticket_id),
            "item_name": concert["title"],
            "booking_date": concert["event_date"],
            "status": "Confirmed (demo)",
        },
        related_type="concert_ticket",
        related_id=ticket_id,
    )
    return jsonify({
        "success": True,
        "ticket_id": ticket_id,
        "ticket_code": ticket_code,
        "total": total,
        "payment_note": "Simulated Payment: no payment has been collected.",
        "qr_url": f"/api/tickets/{ticket_code}/qr",
        "message": "Ticket reservation recorded. Simulated Payment was not collected.",
    }), 201


@app.route("/api/tickets/<ticket_code>/qr")
def ticket_qr(ticket_code):
    with get_db() as connection:
        ticket = connection.execute(
            "SELECT ticket_code FROM concert_tickets WHERE ticket_code=? AND status!='Cancelled'",
            (ticket_code,),
        ).fetchone()
    if not ticket:
        return json_error("Ticket not found.", 404)
    image = qrcode.make(ticket["ticket_code"], image_factory=qrcode.image.svg.SvgPathImage)
    output = io.BytesIO()
    image.save(output)
    return Response(output.getvalue(), mimetype="image/svg+xml")


@app.route("/api/tickets/<ticket_code>/check-in", methods=["POST"])
@role_required("employee", "admin")
def check_in(ticket_code):
    with get_db() as connection:
        ticket = connection.execute(
            "SELECT id, checked_in, status FROM concert_tickets WHERE ticket_code=?",
            (ticket_code,),
        ).fetchone()
        if not ticket or ticket["status"] == "Cancelled":
            return json_error("Ticket is invalid or cancelled.", 404)
        if ticket["checked_in"]:
            return json_error("Duplicate ticket detected: this pass has already been scanned.", 409)
        connection.execute(
            """
            UPDATE concert_tickets SET checked_in=1, checked_in_by=?,
                checked_in_at=CURRENT_TIMESTAMP WHERE id=?
            """,
            (int(current_user.get_id()), ticket["id"]),
        )
    return jsonify({"success": True, "message": "Ticket checked in."})


@app.route("/api/concerts/<int:concert_id>/waitlist", methods=["POST"])
@role_required("customer")
def join_waitlist(concert_id):
    data = request_data()
    name = current_user.full_name
    email = current_user.email
    with get_db() as connection:
        if not connection.execute(
            "SELECT 1 FROM concerts WHERE id=? AND active=1", (concert_id,)
        ).fetchone():
            return json_error("Concert not found.", 404)
        cursor = connection.execute(
            """
            INSERT INTO waitlist (concert_id, customer_name, email, phone, user_id)
            VALUES (?, ?, ?, ?, ?)
            """,
            (concert_id, name, email, current_user.phone, int(current_user.get_id())),
        )
    return jsonify({
        "success": True,
        "id": cursor.lastrowid,
        "message": "Added to the waitlist. Simulated Notifications are recorded but not sent.",
    }), 201


@app.route("/api/concert-tickets/<int:ticket_id>/cancel", methods=["POST"])
@role_required("employee", "admin")
def cancel_concert_ticket(ticket_id):
    with get_db() as connection:
        ticket = connection.execute(
            """
            SELECT concert_tickets.*, concerts.title AS concert_title,
                concerts.event_date
            FROM concert_tickets JOIN concerts ON concerts.id=concert_tickets.concert_id
            WHERE concert_tickets.id=? AND concert_tickets.status!='Cancelled'
            """,
            (ticket_id,),
        ).fetchone()
        if not ticket:
            return json_error("Active ticket not found.", 404)
        connection.execute("UPDATE concert_tickets SET status='Cancelled' WHERE id=?", (ticket_id,))
        record_simulated_notification(
            connection,
            ticket["email"],
            None,
            f"Demo email cancellation confirmation for ticket {ticket['ticket_code']}.",
        )
        waiting = connection.execute(
            "SELECT id, customer_name, email FROM waitlist "
            "WHERE concert_id=? AND notified=0 ORDER BY id LIMIT 1",
            (ticket["concert_id"],),
        ).fetchone()
        alert = None
        if waiting:
            connection.execute("UPDATE waitlist SET notified=1 WHERE id=?", (waiting["id"],))
            alert = {
                "name": waiting["customer_name"],
                "email": waiting["email"],
                "message": "A seat opened. Simulated Notifications were recorded but not sent.",
            }
    send_user_sms(
        user_id=ticket["user_id"],
        email=ticket["email"],
        purpose="booking_cancellation",
        values={
            "customer_name": ticket["customer_name"],
            "item_type": "concert",
            "booking_id": str(ticket_id),
            "item_name": ticket["concert_title"],
            "booking_date": ticket["event_date"],
            "status": "Cancelled",
            "refund_status": "No payment or refund was recorded.",
        },
        related_type="concert_ticket",
        related_id=ticket_id,
    )
    return jsonify({"success": True, "waitlist_alert": alert, "message": "Ticket cancelled."})


@app.route("/api/features/reviews", methods=["GET", "POST"])
@role_required("customer")
def reviews():
    with get_db() as connection:
        if request.method == "GET":
            rows = connection.execute("SELECT * FROM reviews ORDER BY id DESC").fetchall()
            return jsonify([dict(row) for row in rows])
        data = request_data()
        comment = (data.get("comment") or "").strip()
        if not comment:
            return json_error("Review text is required.")
        try:
            rating = max(1, min(5, int(data.get("rating", 5))))
        except (TypeError, ValueError):
            return json_error("Rating must be from 1 to 5.")
        sentiment = classify_sentiment(comment)
        cursor = connection.execute(
            """
            INSERT INTO reviews (module, subject, rating, comment, sentiment, user_id)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                data.get("module", "Event"), data.get("subject", "Preravi"),
                rating, comment, sentiment, int(current_user.get_id()),
            ),
        )
    return jsonify({"success": True, "sentiment": sentiment, "id": cursor.lastrowid}), 201


@app.route("/api/admin/summary")
@role_required("admin")
def admin_summary():
    with get_db() as connection:
        analytics = build_admin_analytics(connection)
        concert_rows = connection.execute(
            "SELECT * FROM concerts WHERE active=1 ORDER BY event_date, event_time"
        ).fetchall()
        concerts_summary = [concert_payload(connection, row) for row in concert_rows]
        pending_requests = connection.execute(
            "SELECT COUNT(*) FROM bookings WHERE lower(status)='pending'"
        ).fetchone()[0]
        estimated_expenses = connection.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM event_expenses"
        ).fetchone()[0]
        checked_in_tickets = connection.execute(
            "SELECT COUNT(*) FROM concert_tickets WHERE checked_in=1"
        ).fetchone()[0]
    return jsonify({
        **analytics,
        "concerts": concerts_summary,
        "pending_requests": int(pending_requests),
        "estimated_expenses": float(estimated_expenses),
        "checked_in_tickets": int(checked_in_tickets),
        "note": "Estimated Revenue uses sample ticket records; no payment provider is connected.",
    })


@app.route("/api/bookings")
@role_required("employee", "admin")
def list_bookings():
    with get_db() as connection:
        rows = connection.execute("SELECT * FROM bookings ORDER BY id DESC").fetchall()
    return jsonify([dict(row) for row in rows])


@app.route("/api/events")
def list_public_events():
    with get_db() as connection:
        rows = connection.execute(
            "SELECT id, name, description, image_path FROM event_catalog WHERE active=1 ORDER BY id"
        ).fetchall()
    return jsonify([dict(row) for row in rows])


@app.route("/api/notifications")
@role_required("customer", "employee", "admin")
def list_notifications():
    with get_db() as connection:
        if current_user.role == "admin":
            bookings = connection.execute(
                "SELECT id, name, event_type, status, created_at FROM bookings ORDER BY id DESC LIMIT 10"
            ).fetchall()
            sms = connection.execute(
                "SELECT id, purpose, status, created_at FROM sms_deliveries ORDER BY id DESC LIMIT 10"
            ).fetchall()
            items = [
                {
                    "title": f"Booking #{b['id']} · {b['event_type']}",
                    "detail": f"{b['name']} · Status: {b['status']}",
                    "status": b["status"],
                    "time": b["created_at"],
                }
                for b in bookings
            ] + [
                {
                    "title": f"SMS · {s['purpose']}",
                    "detail": f"Delivery status: {s['status']}",
                    "status": s["status"],
                    "time": s["created_at"],
                }
                for s in sms
            ]
        elif current_user.role == "employee":
            tasks = connection.execute(
                "SELECT id, title, status, due_date, created_at FROM employee_tasks WHERE employee_id=? ORDER BY id DESC LIMIT 10",
                (int(current_user.get_id()),),
            ).fetchall()
            bookings = connection.execute(
                "SELECT id, name, event_type, status, created_at FROM bookings WHERE status='Pending' ORDER BY id DESC LIMIT 10"
            ).fetchall()
            items = [
                {
                    "title": f"Assigned task · {t['title']}",
                    "detail": f"Status: {t['status']}" + (f" · Due {t['due_date']}" if t["due_date"] else ""),
                    "status": t["status"],
                    "time": t["created_at"],
                }
                for t in tasks
            ] + [
                {
                    "title": f"Pending booking #{b['id']} · {b['event_type']}",
                    "detail": f"Customer: {b['name']}",
                    "status": b["status"],
                    "time": b["created_at"],
                }
                for b in bookings
            ]
        else:
            notices = connection.execute(
                "SELECT channel, message, status, created_at FROM demo_notifications WHERE lower(email)=lower(?) ORDER BY id DESC LIMIT 15",
                (current_user.email,),
            ).fetchall()
            sms = connection.execute(
                "SELECT purpose, status, created_at FROM sms_deliveries WHERE user_id=? ORDER BY id DESC LIMIT 10",
                (int(current_user.get_id()),),
            ).fetchall()
            items = [
                {
                    "title": n["channel"],
                    "detail": n["message"],
                    "status": n["status"],
                    "time": n["created_at"],
                }
                for n in notices
            ] + [
                {
                    "title": f"SMS · {s['purpose']}",
                    "detail": f"Delivery: {s['status']}",
                    "status": s["status"],
                    "time": s["created_at"],
                }
                for s in sms
            ]
    return jsonify(items[:20])


init_db()


if __name__ == "__main__":
    app.run(debug=True)
