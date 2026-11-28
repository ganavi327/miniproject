from datetime import datetime
import re
import sqlite3

from flask import Blueprint, jsonify, request
from flask_login import current_user
from werkzeug.security import generate_password_hash

from .auth import role_required
from .database import get_db
from .sms import normalize_indian_mobile


admin_api = Blueprint("admin_api", __name__)


def error(message, status=400):
    return jsonify({"success": False, "message": message}), status


def data_from_request():
    return request.get_json(silent=True) or request.form


def valid_email(value):
    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value))


def text_value(value):
    return value.strip() if isinstance(value, str) else ""


@admin_api.route("/api/admin/sms-deliveries")
@role_required("admin")
def list_sms_deliveries():
    with get_db() as connection:
        rows = connection.execute(
            """
            SELECT sms_deliveries.id, sms_deliveries.recipient,
                sms_deliveries.purpose, sms_deliveries.related_type,
                sms_deliveries.related_id, sms_deliveries.status,
                sms_deliveries.provider_status, sms_deliveries.message_sid,
                sms_deliveries.error_code, sms_deliveries.error_message,
                sms_deliveries.attempt_count,
                sms_deliveries.created_at, sms_deliveries.sent_at,
                users.full_name AS customer_name
            FROM sms_deliveries
            LEFT JOIN users ON users.id=sms_deliveries.user_id
            ORDER BY sms_deliveries.id DESC LIMIT 100
            """
        ).fetchall()
    deliveries = []
    for row in rows:
        delivery = dict(row)
        digits = "".join(character for character in delivery["recipient"] if character.isdigit())
        delivery["recipient"] = ("+" + "*" * max(0, len(digits) - 4) + digits[-4:]) if digits else "Unavailable"
        deliveries.append(delivery)
    return jsonify(deliveries)


@admin_api.route("/api/admin/bookings")
@role_required("admin")
def list_admin_bookings():
    with get_db() as connection:
        event_rows = connection.execute(
            """
            SELECT id, name AS customer_name, email, phone, event_type,
                date AS event_date, guests, venue_option, location, status,
                created_at
            FROM bookings
            ORDER BY created_at DESC, id DESC
            """
        ).fetchall()
        concert_rows = connection.execute(
            """
            SELECT tickets.id, tickets.customer_name, tickets.email,
                COALESCE(users.phone, '') AS phone,
                concerts.title AS concert_title, concerts.event_date,
                concerts.event_time, concerts.venue, concerts.city,
                tickets.category, tickets.seat_numbers, tickets.quantity,
                tickets.total, tickets.payment_status, tickets.status,
                tickets.ticket_code, tickets.created_at
            FROM concert_tickets AS tickets
            JOIN concerts ON concerts.id=tickets.concert_id
            LEFT JOIN users ON users.id=tickets.user_id
            ORDER BY tickets.created_at DESC, tickets.id DESC
            """
        ).fetchall()
    return jsonify({
        "event_bookings": [dict(row) for row in event_rows],
        "concert_bookings": [dict(row) for row in concert_rows],
    })


@admin_api.route("/api/admin/reviews")
@role_required("admin")
def list_admin_reviews():
    with get_db() as connection:
        rows = connection.execute(
            """
            SELECT reviews.id, reviews.module, reviews.subject, reviews.rating,
                reviews.comment, reviews.sentiment, reviews.status,
                reviews.staff_note, reviews.created_at,
                COALESCE(users.full_name, 'Customer') AS customer_name
            FROM reviews LEFT JOIN users ON users.id=reviews.user_id
            ORDER BY reviews.id DESC LIMIT 50
            """
        ).fetchall()
    return jsonify([dict(row) for row in rows])


@admin_api.route("/api/admin/activity")
@role_required("admin")
def list_admin_activity():
    with get_db() as connection:
        active_employees = connection.execute(
            "SELECT COUNT(*) FROM users WHERE role='employee' AND status='Active'"
        ).fetchone()[0]
        checkins = connection.execute(
            """
            SELECT concert_tickets.ticket_code, concert_tickets.checked_in_at,
                concert_tickets.customer_name, concerts.title AS concert_title,
                users.full_name AS employee_name
            FROM concert_tickets
            JOIN concerts ON concerts.id=concert_tickets.concert_id
            JOIN users ON users.id=concert_tickets.checked_in_by
            WHERE concert_tickets.checked_in=1
            ORDER BY concert_tickets.checked_in_at DESC LIMIT 20
            """
        ).fetchall()
    return jsonify({
        "active_employees": int(active_employees),
        "checkins": [dict(row) for row in checkins],
    })


@admin_api.route("/api/admin/tasks", methods=["GET", "POST"])
@role_required("admin")
def manage_employee_tasks():
    if request.method == "GET":
        with get_db() as connection:
            rows = connection.execute(
                """
                SELECT employee_tasks.*, users.full_name AS employee_name,
                    bookings.event_type, bookings.date AS event_date
                FROM employee_tasks
                JOIN users ON users.id=employee_tasks.employee_id
                LEFT JOIN bookings ON bookings.id=employee_tasks.booking_id
                ORDER BY CASE employee_tasks.status
                    WHEN 'Pending' THEN 0 WHEN 'In Progress' THEN 1 ELSE 2 END,
                    employee_tasks.id DESC
                """
            ).fetchall()
        return jsonify([dict(row) for row in rows])
    data = data_from_request()
    title = text_value(data.get("title"))
    description = text_value(data.get("description"))
    due_date = text_value(data.get("due_date"))
    try:
        employee_id = int(data.get("employee_id", 0))
        booking_id = int(data["booking_id"]) if data.get("booking_id") else None
        if due_date:
            datetime.strptime(due_date, "%Y-%m-%d")
    except (TypeError, ValueError):
        return error("Choose a valid employee, event booking and due date.")
    if not title or len(title) > 160 or len(description) > 1000:
        return error("Enter a task title up to 160 characters and description up to 1,000 characters.")
    with get_db() as connection:
        if not connection.execute(
            "SELECT 1 FROM users WHERE id=? AND role='employee' AND status='Active'",
            (employee_id,),
        ).fetchone():
            return error("Choose an active employee.")
        if booking_id and not connection.execute(
            "SELECT 1 FROM bookings WHERE id=?", (booking_id,)
        ).fetchone():
            return error("Choose an existing event booking.")
        cursor = connection.execute(
            """
            INSERT INTO employee_tasks
                (employee_id, booking_id, title, description, due_date, assigned_by)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                employee_id, booking_id, title, description, due_date or None,
                int(current_user.get_id()),
            ),
        )
    return jsonify({"success": True, "id": cursor.lastrowid}), 201


@admin_api.route("/api/admin/tasks/<int:task_id>", methods=["PATCH", "DELETE"])
@role_required("admin")
def update_employee_task(task_id):
    with get_db() as connection:
        task = connection.execute(
            "SELECT * FROM employee_tasks WHERE id=?", (task_id,)
        ).fetchone()
        if not task:
            return error("Task not found.", 404)
        if request.method == "DELETE":
            connection.execute("DELETE FROM employee_tasks WHERE id=?", (task_id,))
            return jsonify({"success": True, "message": "Task removed."})
        data = data_from_request()
        status = text_value(data.get("status", task["status"]))
        if status not in ("Pending", "In Progress", "Completed"):
            return error("Choose Pending, In Progress or Completed.")
        connection.execute(
            "UPDATE employee_tasks SET status=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (status, task_id),
        )
    return jsonify({"success": True})


@admin_api.route("/api/admin/vendors", methods=["GET", "POST"])
@role_required("employee", "admin")
def manage_vendors():
    if request.method == "GET":
        with get_db() as connection:
            rows = connection.execute(
                "SELECT * FROM vendors WHERE active=1 ORDER BY rating DESC, name"
            ).fetchall()
        return jsonify([dict(row) for row in rows])
    if current_user.role != "admin":
        return error("Only an administrator can add vendors.", 403)
    data = data_from_request()
    name = text_value(data.get("name"))
    category = text_value(data.get("category"))
    if not name or not category:
        return error("Vendor name and category are required.")
    try:
        rating = float(data.get("rating") or 0)
        estimated_price = float(data.get("estimated_price") or 0)
    except (TypeError, ValueError):
        return error("Vendor rating and estimated price must be valid numbers.")
    if not 0 <= rating <= 5 or estimated_price < 0:
        return error("Rating must be 0–5 and price cannot be negative.")
    with get_db() as connection:
        try:
            cursor = connection.execute(
                """
                INSERT INTO vendors
                    (name, category, phone, email, service_area, notes, rating, estimated_price)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    name, category, text_value(data.get("phone")),
                    text_value(data.get("email")), text_value(data.get("service_area")),
                    text_value(data.get("notes")), rating, estimated_price,
                ),
            )
        except sqlite3.IntegrityError:
            return error("A vendor with that name and category already exists.", 409)
    return jsonify({"success": True, "id": cursor.lastrowid}), 201


@admin_api.route("/api/admin/vendors/<int:vendor_id>", methods=["PATCH", "DELETE"])
@role_required("admin")
def update_vendor(vendor_id):
    with get_db() as connection:
        vendor = connection.execute(
            "SELECT * FROM vendors WHERE id=? AND active=1", (vendor_id,)
        ).fetchone()
        if not vendor:
            return error("Vendor not found.", 404)
        if request.method == "DELETE":
            connection.execute("UPDATE vendors SET active=0 WHERE id=?", (vendor_id,))
            return jsonify({"success": True, "message": "Vendor archived."})
        data = data_from_request()
        try:
            rating = float(data.get("rating", vendor["rating"]))
            estimated_price = float(data.get("estimated_price", vendor["estimated_price"]))
        except (TypeError, ValueError):
            return error("Vendor rating and estimated price must be valid numbers.")
        if not 0 <= rating <= 5 or estimated_price < 0:
            return error("Rating must be 0–5 and price cannot be negative.")
        try:
            connection.execute(
                """
                UPDATE vendors SET name=?, category=?, phone=?, email=?, service_area=?,
                    notes=?, rating=?, estimated_price=? WHERE id=?
                """,
                (
                    text_value(data.get("name")) or vendor["name"],
                    text_value(data.get("category")) or vendor["category"],
                    text_value(data.get("phone", vendor["phone"])),
                    text_value(data.get("email", vendor["email"])),
                    text_value(data.get("service_area", vendor["service_area"])),
                    text_value(data.get("notes", vendor["notes"])),
                    rating, estimated_price, vendor_id,
                ),
            )
        except sqlite3.IntegrityError:
            return error("A vendor with that name and category already exists.", 409)
    return jsonify({"success": True})


@admin_api.route("/api/admin/expenses", methods=["GET", "POST"])
@role_required("employee", "admin")
def manage_expenses():
    if request.method == "GET":
        with get_db() as connection:
            rows = connection.execute(
                """
                SELECT event_expenses.*, vendors.name AS vendor_name,
                    users.full_name AS created_by_name
                FROM event_expenses
                LEFT JOIN vendors ON vendors.id=event_expenses.vendor_id
                LEFT JOIN users ON users.id=event_expenses.created_by
                ORDER BY event_expenses.spent_on DESC, event_expenses.id DESC LIMIT 200
                """
            ).fetchall()
        return jsonify([dict(row) for row in rows])
    data = data_from_request()
    event_name = text_value(data.get("event_name"))
    category = text_value(data.get("category"))
    description = text_value(data.get("description"))
    spent_on = text_value(data.get("spent_on"))
    if not event_name or not category or not spent_on:
        return error("Event, expense category and date are required.")
    try:
        amount = float(data.get("amount"))
        vendor_id = int(data["vendor_id"]) if data.get("vendor_id") else None
        datetime.strptime(spent_on, "%Y-%m-%d")
    except (TypeError, ValueError):
        return error("Enter a valid amount, vendor and date.")
    if amount < 0 or amount > 1_000_000_000:
        return error("Expense amount must be between 0 and 1,000,000,000.")
    with get_db() as connection:
        if vendor_id and not connection.execute(
            "SELECT 1 FROM vendors WHERE id=? AND active=1", (vendor_id,)
        ).fetchone():
            return error("Choose an active vendor.")
        cursor = connection.execute(
            """
            INSERT INTO event_expenses
                (event_name, category, description, amount, spent_on, vendor_id, created_by)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_name, category, description, amount, spent_on, vendor_id,
                int(current_user.get_id()),
            ),
        )
    return jsonify({"success": True, "id": cursor.lastrowid}), 201


@admin_api.route("/api/admin/expenses/<int:expense_id>", methods=["DELETE"])
@role_required("admin")
def delete_expense(expense_id):
    with get_db() as connection:
        cursor = connection.execute("DELETE FROM event_expenses WHERE id=?", (expense_id,))
    if not cursor.rowcount:
        return error("Expense not found.", 404)
    return jsonify({"success": True, "message": "Expense removed."})


@admin_api.route("/api/admin/events", methods=["GET", "POST"])
@role_required("admin")
def manage_events():
    with get_db() as connection:
        if request.method == "GET":
            rows = connection.execute("SELECT * FROM event_catalog ORDER BY id").fetchall()
            return jsonify([dict(row) for row in rows])
        data = data_from_request()
        name = (data.get("name") or "").strip()
        description = (data.get("description") or "").strip()
        if not name or not description:
            return error("Event name and description are required.")
        try:
            cursor = connection.execute(
                "INSERT INTO event_catalog (name, description, image_path) VALUES (?, ?, ?)",
                (name, description, data.get("image_path", "/static/images/themes/floral.svg")),
            )
        except sqlite3.IntegrityError:
            return error("An event with that name already exists.", 409)
        return jsonify({"success": True, "id": cursor.lastrowid}), 201


@admin_api.route("/api/admin/events/<int:event_id>", methods=["PATCH", "DELETE"])
@role_required("admin")
def update_event(event_id):
    with get_db() as connection:
        row = connection.execute(
            "SELECT * FROM event_catalog WHERE id=?", (event_id,)
        ).fetchone()
        if not row:
            return error("Event not found.", 404)
        if request.method == "DELETE":
            connection.execute("UPDATE event_catalog SET active=0 WHERE id=?", (event_id,))
            return jsonify({"success": True, "message": "Event archived."})
        data = data_from_request()
        name = (data.get("name") or row["name"]).strip()
        description = (data.get("description") or row["description"]).strip()
        image_path = (data.get("image_path") or row["image_path"]).strip()
        active = 1 if data.get("active", row["active"]) in (1, True, "1", "true", "on") else 0
        try:
            connection.execute(
                "UPDATE event_catalog SET name=?, description=?, image_path=?, active=? WHERE id=?",
                (name, description, image_path, active, event_id),
            )
        except sqlite3.IntegrityError:
            return error("An event with that name already exists.", 409)
        return jsonify({"success": True})


@admin_api.route("/api/admin/artists", methods=["GET", "POST"])
@role_required("admin")
def manage_artists():
    with get_db() as connection:
        if request.method == "GET":
            rows = connection.execute("SELECT * FROM artists ORDER BY popularity DESC").fetchall()
            return jsonify([dict(row) for row in rows])
        data = data_from_request()
        name = (data.get("name") or "").strip()
        genre = (data.get("genre") or "").strip()
        bio = (data.get("bio") or "").strip()
        if not name or not genre:
            return error("Artist name and genre are required.")
        try:
            popularity = max(0, min(100, int(data.get("popularity", 50))))
        except (TypeError, ValueError):
            return error("Popularity must be a whole number from 0 to 100.")
        try:
            cursor = connection.execute(
                "INSERT INTO artists (name, genre, bio, popularity, image_path) VALUES (?, ?, ?, ?, ?)",
                (name, genre, bio, popularity, data.get("image_path", "")),
            )
        except sqlite3.IntegrityError:
            return error("An artist with that name already exists.", 409)
        return jsonify({"success": True, "id": cursor.lastrowid}), 201


@admin_api.route("/api/admin/artists/<int:artist_id>", methods=["PATCH", "DELETE"])
@role_required("admin")
def update_artist(artist_id):
    with get_db() as connection:
        artist = connection.execute("SELECT * FROM artists WHERE id=?", (artist_id,)).fetchone()
        if not artist:
            return error("Artist not found.", 404)
        if request.method == "DELETE":
            connection.execute("UPDATE artists SET active=0 WHERE id=?", (artist_id,))
            return jsonify({"success": True, "message": "Artist profile archived."})
        data = data_from_request()
        try:
            popularity = max(0, min(100, int(data.get("popularity", artist["popularity"]))))
        except (TypeError, ValueError):
            return error("Popularity must be a whole number from 0 to 100.")
        try:
            connection.execute(
                """
                UPDATE artists SET name=?, genre=?, bio=?, popularity=?, image_path=?, active=?
                WHERE id=?
                """,
                (
                    (data.get("name") or artist["name"]).strip(),
                    (data.get("genre") or artist["genre"]).strip(),
                    (data.get("bio") or artist["bio"]).strip(),
                    popularity,
                    data.get("image_path", artist["image_path"]),
                    1 if data.get("active", artist["active"]) in (1, True, "1", "true", "on") else 0,
                    artist_id,
                ),
            )
        except sqlite3.IntegrityError:
            return error("An artist with that name already exists.", 409)
        return jsonify({"success": True})


@admin_api.route("/api/admin/concerts", methods=["GET", "POST"])
@role_required("admin")
def manage_concerts():
    with get_db() as connection:
        if request.method == "GET":
            rows = connection.execute(
                """
                SELECT concerts.*, artists.genre AS artist_genre
                FROM concerts LEFT JOIN artists ON artists.id=concerts.artist_id
                ORDER BY event_date, event_time
                """
            ).fetchall()
            return jsonify([dict(row) for row in rows])
        data = data_from_request()
        required = ("title", "artist", "genre", "venue", "city", "event_date", "event_time")
        if any(not (data.get(key) or "").strip() for key in required):
            return error("Complete all concert details, including date and time.")
        try:
            capacity = int(data.get("capacity", 0))
            price = float(data.get("base_price", 0))
            artist_id = int(data["artist_id"]) if data.get("artist_id") else None
        except (TypeError, ValueError):
            return error("Capacity, ticket price, and artist id must be valid numbers.")
        if capacity < 1 or price < 0:
            return error("Capacity must be positive and price cannot be negative.")
        try:
            datetime.strptime(data["event_date"].strip(), "%Y-%m-%d")
            datetime.strptime(data["event_time"].strip(), "%H:%M")
        except ValueError:
            return error("Use a valid concert date and 24-hour time.")
        if artist_id and not connection.execute(
            "SELECT 1 FROM artists WHERE id=? AND active=1", (artist_id,)
        ).fetchone():
            return error("Choose an active artist profile.")
        cursor = connection.execute(
            """
            INSERT INTO concerts
                (title, artist, genre, venue, city, event_date, event_time, capacity,
                 base_price, artist_id, description)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["title"].strip(), data["artist"].strip(), data["genre"].strip(),
                data["venue"].strip(), data["city"].strip(), data["event_date"].strip(),
                data["event_time"].strip(), capacity, price, artist_id,
                data.get("description", "").strip(),
            ),
        )
        return jsonify({"success": True, "id": cursor.lastrowid}), 201


@admin_api.route("/api/admin/concerts/<int:concert_id>", methods=["PATCH", "DELETE"])
@role_required("admin")
def update_concert(concert_id):
    with get_db() as connection:
        concert = connection.execute("SELECT * FROM concerts WHERE id=?", (concert_id,)).fetchone()
        if not concert:
            return error("Concert not found.", 404)
        if request.method == "DELETE":
            connection.execute("UPDATE concerts SET active=0 WHERE id=?", (concert_id,))
            return jsonify({"success": True, "message": "Concert archived."})
        data = data_from_request()
        fields = ("title", "artist", "genre", "venue", "city", "event_date", "event_time", "description")
        updates = {field: (data.get(field) or concert[field]).strip() for field in fields}
        try:
            updates["capacity"] = int(data.get("capacity", concert["capacity"]))
            updates["base_price"] = float(data.get("base_price", concert["base_price"]))
            updates["artist_id"] = int(data["artist_id"]) if data.get("artist_id") else concert["artist_id"]
        except (TypeError, ValueError):
            return error("Capacity, ticket price, and artist id must be valid numbers.")
        if updates["capacity"] < 1 or updates["base_price"] < 0:
            return error("Capacity must be positive and price cannot be negative.")
        try:
            datetime.strptime(updates["event_date"], "%Y-%m-%d")
            datetime.strptime(updates["event_time"], "%H:%M")
        except ValueError:
            return error("Use a valid concert date and 24-hour time.")
        if updates["artist_id"] and not connection.execute(
            "SELECT 1 FROM artists WHERE id=? AND active=1", (updates["artist_id"],)
        ).fetchone():
            return error("Choose an active artist profile.")
        connection.execute(
            """
            UPDATE concerts SET title=?, artist=?, genre=?, venue=?, city=?, event_date=?,
                event_time=?, description=?, capacity=?, base_price=?, artist_id=?
            WHERE id=?
            """,
            tuple(updates[field] for field in fields)
            + (updates["capacity"], updates["base_price"], updates["artist_id"], concert_id),
        )
        return jsonify({"success": True})


@admin_api.route("/api/admin/users", methods=["GET", "POST"])
@role_required("admin")
def manage_users():
    with get_db() as connection:
        if request.method == "GET":
            rows = connection.execute(
                "SELECT id, full_name, email, phone, role, status, created_at FROM users ORDER BY id DESC"
            ).fetchall()
            return jsonify([dict(row) for row in rows])
        data = data_from_request()
        name = text_value(data.get("full_name"))
        email = text_value(data.get("email")).lower()
        phone = text_value(data.get("phone"))
        role = text_value(data.get("role") or "customer")
        password = data.get("password") or ""
        if not name or not email or not phone:
            return error("Name, email, and phone are required.")
        try:
            phone = normalize_indian_mobile(phone)
        except ValueError as exc:
            return error(str(exc))
        if (
            len(name) > 120
            or len(email) > 254
            or not valid_email(email)
        ):
            return error("Enter a valid name and email address.")
        if role not in ("customer", "employee", "admin"):
            return error("Role must be customer, employee, or admin.")
        if not isinstance(password, str) or len(password) < 12 or len(password) > 128:
            return error("New account passwords must be between 12 and 128 characters.")
        try:
            cursor = connection.execute(
                """
                INSERT INTO users (full_name, email, phone, password_hash, role)
                VALUES (?, ?, ?, ?, ?)
                """,
                (name, email, phone, generate_password_hash(password), role),
            )
        except sqlite3.IntegrityError:
            return error("A user with that email already exists.", 409)
        return jsonify({"success": True, "id": cursor.lastrowid}), 201


@admin_api.route("/api/admin/users/<int:user_id>", methods=["PATCH", "DELETE"])
@role_required("admin")
def update_user(user_id):
    with get_db() as connection:
        user = connection.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if not user:
            return error("User not found.", 404)
        if request.method == "DELETE":
            if user["role"] == "admin" and user["status"] == "Active":
                active_admins = connection.execute(
                    "SELECT COUNT(*) FROM users WHERE role='admin' AND status='Active'"
                ).fetchone()[0]
                if active_admins <= 1:
                    return error("At least one active admin account must remain.", 409)
            connection.execute("UPDATE users SET status='Inactive' WHERE id=?", (user_id,))
            return jsonify({"success": True, "message": "User deactivated."})
        data = data_from_request()
        role = text_value(data.get("role", user["role"]))
        status = text_value(data.get("status", user["status"]))
        password = data.get("password") or ""
        if role not in ("customer", "employee", "admin"):
            return error("Role must be customer, employee, or admin.")
        if status not in ("Active", "Inactive"):
            return error("Status must be Active or Inactive.")
        if password and (
            not isinstance(password, str) or len(password) < 12 or len(password) > 128
        ):
            return error("New passwords must be between 12 and 128 characters.")
        if user["role"] == "admin" and user["status"] == "Active" and (
            role != "admin" or status != "Active"
        ):
            active_admins = connection.execute(
                "SELECT COUNT(*) FROM users WHERE role='admin' AND status='Active'"
            ).fetchone()[0]
            if active_admins <= 1:
                return error("At least one active admin account must remain.")
        full_name = text_value(data.get("full_name", user["full_name"]))
        email = text_value(data.get("email", user["email"])).lower()
        phone = text_value(data.get("phone", user["phone"]))
        try:
            phone = normalize_indian_mobile(phone)
        except ValueError as exc:
            return error(str(exc))
        if (
            not full_name
            or len(full_name) > 120
            or len(email) > 254
            or not valid_email(email)
        ):
            return error("Enter a valid name and email address.")
        try:
            password_hash = (
                generate_password_hash(password) if password else user["password_hash"]
            )
            connection.execute(
                """
                UPDATE users
                SET full_name=?, email=?, phone=?, role=?, status=?, password_hash=?,
                    sms_consent=CASE WHEN phone<>? THEN 0 ELSE sms_consent END
                WHERE id=?
                """,
                (
                    full_name, email, phone, role, status,
                    password_hash, phone, user_id,
                ),
            )
        except sqlite3.IntegrityError:
            return error("A user with that email already exists.", 409)
        return jsonify({"success": True})
