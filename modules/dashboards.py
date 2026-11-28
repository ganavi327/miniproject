from flask import Blueprint, jsonify, render_template, request
from flask_login import current_user
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from .auth import role_required
from .database import get_db
from .notifications import record_simulated_notification
from .sms import normalize_indian_mobile, send_user_sms


dashboard_pages = Blueprint("dashboard_pages", __name__)


@dashboard_pages.route("/customer/dashboard")
@role_required("customer")
def customer_dashboard():
    return render_template(
        "customer_dashboard.html",
        name=current_user.full_name,
        email=current_user.email,
        phone=current_user.phone,
        sms_consent=current_user.sms_consent,
    )


@dashboard_pages.route("/employee/dashboard")
@role_required("employee", "admin")
def employee_dashboard():
    return render_template(
        "employee_dashboard.html",
        name=current_user.full_name,
    )


@dashboard_pages.route("/api/customer/history")
@role_required("customer")
def customer_history():
    with get_db() as connection:
        bookings = connection.execute(
            """
            SELECT * FROM bookings
            WHERE user_id=? OR (user_id IS NULL AND lower(email)=lower(?))
            ORDER BY id DESC
            """,
            (int(current_user.get_id()), current_user.email),
        ).fetchall()
        tickets = connection.execute(
            """
            SELECT concert_tickets.*, concerts.title AS concert_title,
                concerts.event_date, concerts.event_time, concerts.venue, concerts.city
            FROM concert_tickets JOIN concerts ON concerts.id=concert_tickets.concert_id
            WHERE concert_tickets.user_id=?
                OR (concert_tickets.user_id IS NULL AND lower(concert_tickets.email)=lower(?))
            ORDER BY concert_tickets.id DESC
            """,
            (int(current_user.get_id()), current_user.email),
        ).fetchall()
        notifications = connection.execute(
            "SELECT channel, message, status, created_at FROM demo_notifications "
            "WHERE lower(email)=lower(?) AND channel!='Simulated SMS Notification' "
            "ORDER BY id DESC LIMIT 20",
            (current_user.email,),
        ).fetchall()
        sms_deliveries = connection.execute(
            """
            SELECT purpose, related_id, status, provider_status, created_at
            FROM sms_deliveries WHERE user_id=? ORDER BY id DESC LIMIT 20
            """,
            (int(current_user.get_id()),),
        ).fetchall()
    return jsonify({
        "event_bookings": [dict(row) for row in bookings],
        "concert_tickets": [dict(row) for row in tickets],
        "notifications": [dict(row) for row in notifications],
        "sms_deliveries": [dict(row) for row in sms_deliveries],
    })


@dashboard_pages.route("/api/customer/wishlist", methods=["GET", "POST"])
@role_required("customer")
def customer_wishlist():
    user_id = int(current_user.get_id())
    with get_db() as connection:
        if request.method == "GET":
            events = connection.execute(
                "SELECT id, name, description FROM event_catalog "
                "WHERE active=1 ORDER BY name"
            ).fetchall()
            concerts = connection.execute(
                "SELECT id, title AS name, artist, genre, event_date "
                "FROM concerts WHERE active=1 ORDER BY event_date"
            ).fetchall()
            saved = connection.execute(
                "SELECT id, item_type, item_id, created_at FROM customer_wishlist "
                "WHERE user_id=? ORDER BY id DESC",
                (user_id,),
            ).fetchall()
            saved_items = []
            for item in saved:
                table, name_column = (
                    ("event_catalog", "name")
                    if item["item_type"] == "event"
                    else ("concerts", "title")
                )
                result = connection.execute(
                    f"SELECT {name_column} AS name FROM {table} WHERE id=?",
                    (item["item_id"],),
                ).fetchone()
                if result:
                    saved_items.append({
                        **dict(item),
                        "name": result["name"],
                    })
            return jsonify({
                "items": saved_items,
                "options": {
                    "events": [dict(row) for row in events],
                    "concerts": [dict(row) for row in concerts],
                },
            })

        data = request.get_json(silent=True) or request.form
        item_type = (data.get("item_type") or "").strip().lower()
        try:
            item_id = int(data.get("item_id", 0))
        except (TypeError, ValueError):
            return jsonify({"message": "Choose a valid event or concert."}), 400
        if item_type == "event":
            exists = connection.execute(
                "SELECT 1 FROM event_catalog WHERE id=? AND active=1", (item_id,)
            ).fetchone()
        elif item_type == "concert":
            exists = connection.execute(
                "SELECT 1 FROM concerts WHERE id=? AND active=1", (item_id,)
            ).fetchone()
        else:
            return jsonify({"message": "Choose an event or concert."}), 400
        if not exists:
            return jsonify({"message": "That event or concert is no longer available."}), 404
        connection.execute(
            """
            INSERT OR IGNORE INTO customer_wishlist (user_id, item_type, item_id)
            VALUES (?, ?, ?)
            """,
            (user_id, item_type, item_id),
        )
    return jsonify({"success": True, "message": "Saved to your wishlist."})


@dashboard_pages.route("/api/customer/wishlist/<int:item_id>", methods=["DELETE"])
@role_required("customer")
def remove_customer_wishlist_item(item_id):
    with get_db() as connection:
        cursor = connection.execute(
            "DELETE FROM customer_wishlist WHERE id=? AND user_id=?",
            (item_id, int(current_user.get_id())),
        )
    if not cursor.rowcount:
        return jsonify({"message": "Wishlist item not found."}), 404
    return jsonify({"success": True, "message": "Removed from your wishlist."})


@dashboard_pages.route("/api/customer/recommendations")
@role_required("customer")
def customer_recommendations():
    user_id = int(current_user.get_id())
    interests = (request.args.get("interests") or "").strip()[:200]
    with get_db() as connection:
        events = connection.execute(
            "SELECT id, name, description FROM event_catalog "
            "WHERE active=1 ORDER BY name"
        ).fetchall()
        history = connection.execute(
            "SELECT event_type FROM bookings WHERE user_id=? AND status!='Cancelled'",
            (user_id,),
        ).fetchall()
        wishlisted = connection.execute(
            """
            SELECT event_catalog.name, event_catalog.description
            FROM customer_wishlist JOIN event_catalog
                ON customer_wishlist.item_type='event'
                AND event_catalog.id=customer_wishlist.item_id
            WHERE customer_wishlist.user_id=?
            """,
            (user_id,),
        ).fetchall()
        popular = connection.execute(
            """
            SELECT event_type, COUNT(*) AS bookings
            FROM bookings WHERE status!='Cancelled'
            GROUP BY event_type ORDER BY bookings DESC
            """
        ).fetchall()
    if not events:
        return jsonify({
            "recommendations": [],
            "method": "Content-based recommendations over the active event catalogue.",
        })
    documents = [f"{row['name']} {row['description']}" for row in events]
    preference_text = " ".join(
        [interests]
        + [row["event_type"] for row in history]
        + [f"{row['name']} {row['description']}" for row in wishlisted]
    ).strip()
    if not preference_text:
        preference_text = " ".join(row["event_type"] for row in popular[:3])
    vectorizer = TfidfVectorizer(ngram_range=(1, 2), lowercase=True)
    matrix = vectorizer.fit_transform(documents + [preference_text or "celebration event"])
    similarities = cosine_similarity(matrix[-1], matrix[:-1])[0]
    popularity = {row["event_type"]: row["bookings"] for row in popular}
    ranked = sorted(
        zip(events, similarities),
        key=lambda item: (
            float(item[1]),
            popularity.get(item[0]["name"], 0),
        ),
        reverse=True,
    )
    return jsonify({
        "recommendations": [
            {**dict(row), "similarity": round(float(score), 3)}
            for row, score in ranked[:3]
        ],
        "method": "Demo content-based ranking using TF-IDF similarity to your selected interests, booking history and wishlist.",
    })


@dashboard_pages.route("/api/customer/loyalty")
@role_required("customer")
def customer_loyalty():
    with get_db() as connection:
        event_bookings = connection.execute(
            """
            SELECT COUNT(*) FROM bookings
            WHERE status!='Cancelled' AND
                (user_id=? OR (user_id IS NULL AND lower(email)=lower(?)))
            """,
            (int(current_user.get_id()), current_user.email),
        ).fetchone()[0]
        concert_tickets = connection.execute(
            """
            SELECT COALESCE(SUM(quantity), 0) FROM concert_tickets
            WHERE status!='Cancelled' AND
                (user_id=? OR (user_id IS NULL AND lower(email)=lower(?)))
            """,
            (int(current_user.get_id()), current_user.email),
        ).fetchone()[0]
    return jsonify({
        "points": int(event_bookings) * 10 + int(concert_tickets) * 5,
        "event_bookings": int(event_bookings),
        "concert_tickets": int(concert_tickets),
        "message": "10 points per active event booking and 5 points per active concert ticket. Cancelled bookings do not earn points.",
    })


@dashboard_pages.route("/api/customer/sms-preferences", methods=["POST"])
@role_required("customer")
def update_sms_preferences():
    data = request.get_json(silent=True) or request.form
    value = data.get("sms_consent")
    if value in (True, 1, "1", "true", "on"):
        consent = 1
    elif value in (False, 0, "0", "false", "off"):
        consent = 0
    else:
        return jsonify({"message": "Choose whether to receive SMS notifications."}), 400
    with get_db() as connection:
        if consent:
            user = connection.execute(
                "SELECT phone FROM users WHERE id=?",
                (int(current_user.get_id()),),
            ).fetchone()
            try:
                phone = normalize_indian_mobile(user["phone"])
            except ValueError:
                return jsonify({
                    "message": "Your registered number is not a valid Indian mobile. Ask an admin to update it before enabling SMS."
                }), 400
            connection.execute(
                "UPDATE users SET phone=?, sms_consent=1 WHERE id=?",
                (phone, int(current_user.get_id())),
            )
        else:
            connection.execute(
                "UPDATE users SET sms_consent=0 WHERE id=?",
                (int(current_user.get_id()),),
            )
    return jsonify({
        "success": True,
        "sms_consent": bool(consent),
        "message": "SMS preferences updated.",
    })


@dashboard_pages.route("/api/customer/bookings/<int:booking_id>/cancel", methods=["POST"])
@role_required("customer")
def cancel_customer_booking(booking_id):
    with get_db() as connection:
        booking = connection.execute(
            """
            SELECT * FROM bookings WHERE id=? AND
                (bookings.user_id=? OR
                 (bookings.user_id IS NULL AND lower(bookings.email)=lower(?)))
            """,
            (booking_id, int(current_user.get_id()), current_user.email),
        ).fetchone()
        if not booking:
            return jsonify({"message": "Booking not found."}), 404
        if booking["status"] == "Cancelled":
            return jsonify({"message": "This booking is already cancelled."}), 409
        connection.execute("UPDATE bookings SET status='Cancelled' WHERE id=?", (booking_id,))
        record_simulated_notification(
            connection,
            booking["email"],
            None,
            f"Demo cancellation confirmation for event booking #{booking_id}.",
        )
    send_user_sms(
        user_id=int(current_user.get_id()),
        email=current_user.email,
        purpose="booking_cancellation",
        values={
            "customer_name": current_user.full_name,
            "item_type": "event",
            "booking_id": str(booking_id),
            "item_name": booking["event_type"],
            "booking_date": booking["date"] or "to be scheduled",
            "status": "Cancelled",
            "refund_status": "No payment or refund was recorded.",
        },
        related_type="event_booking",
        related_id=booking_id,
    )
    return jsonify({
        "success": True,
        "message": "Booking cancelled. Email remains simulated; check SMS delivery history for status.",
    })


@dashboard_pages.route("/api/customer/tickets/<int:ticket_id>/cancel", methods=["POST"])
@role_required("customer")
def cancel_customer_ticket(ticket_id):
    with get_db() as connection:
        ticket = connection.execute(
            """
            SELECT concert_tickets.*, concerts.title AS concert_title,
                concerts.event_date
            FROM concert_tickets JOIN concerts ON concerts.id=concert_tickets.concert_id
            WHERE concert_tickets.id=? AND
                (concert_tickets.user_id=? OR
                 (concert_tickets.user_id IS NULL AND lower(concert_tickets.email)=lower(?)))
            """,
            (ticket_id, int(current_user.get_id()), current_user.email),
        ).fetchone()
        if not ticket or ticket["status"] == "Cancelled":
            return jsonify({"message": "Active ticket not found."}), 404
        connection.execute(
            "UPDATE concert_tickets SET status='Cancelled' WHERE id=?", (ticket_id,)
        )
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
        if waiting:
            connection.execute("UPDATE waitlist SET notified=1 WHERE id=?", (waiting["id"],))
            record_simulated_notification(
                connection,
                waiting["email"],
                None,
                "A ticket became available. This Simulated Notification was not sent.",
            )
    send_user_sms(
        user_id=int(current_user.get_id()),
        email=current_user.email,
        purpose="booking_cancellation",
        values={
            "customer_name": current_user.full_name,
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
    return jsonify({
        "success": True,
        "message": "Ticket cancelled. Email remains simulated; check SMS delivery history for status.",
        "waitlist_alert": dict(waiting) if waiting else None,
    })


@dashboard_pages.route("/api/employee/overview")
@role_required("employee", "admin")
def employee_overview():
    with get_db() as connection:
        bookings = connection.execute(
            "SELECT * FROM bookings ORDER BY id DESC LIMIT 100"
        ).fetchall()
        tickets = connection.execute(
            """
            SELECT concert_tickets.*, concerts.title AS concert_title,
                COALESCE(users.phone, '') AS phone
            FROM concert_tickets JOIN concerts ON concerts.id=concert_tickets.concert_id
            LEFT JOIN users ON users.id=concert_tickets.user_id
            ORDER BY concert_tickets.id DESC LIMIT 100
            """
        ).fetchall()
        vendors = connection.execute(
            """
            SELECT id, name, category, phone, email, service_area, rating,
                estimated_price
            FROM vendors WHERE active=1 ORDER BY rating DESC, name
            """
        ).fetchall()
        expenses = connection.execute(
            """
            SELECT event_expenses.*, vendors.name AS vendor_name,
                users.full_name AS created_by_name
            FROM event_expenses LEFT JOIN vendors ON vendors.id=event_expenses.vendor_id
            LEFT JOIN users ON users.id=event_expenses.created_by
            ORDER BY event_expenses.spent_on DESC, event_expenses.id DESC LIMIT 50
            """
        ).fetchall()
        feedback = connection.execute(
            """
            SELECT reviews.id, reviews.module, reviews.subject, reviews.rating,
                reviews.comment, reviews.sentiment, reviews.status,
                reviews.staff_note, reviews.created_at,
                COALESCE(users.full_name, 'Customer') AS customer_name
            FROM reviews LEFT JOIN users ON users.id=reviews.user_id
            ORDER BY reviews.id DESC LIMIT 30
            """
        ).fetchall()
        customers = connection.execute(
            """
            SELECT id, full_name, email, phone, sms_consent, status, created_at
            FROM users WHERE role='customer' ORDER BY id DESC LIMIT 100
            """
        ).fetchall()
        event_updates = connection.execute(
            """
            SELECT event_updates.*, users.full_name AS author_name
            FROM event_updates LEFT JOIN users ON users.id=event_updates.created_by
            ORDER BY event_updates.id DESC LIMIT 30
            """
        ).fetchall()
    return jsonify({
        "event_bookings": [dict(row) for row in bookings],
        "concert_tickets": [dict(row) for row in tickets],
        "vendors": [dict(row) for row in vendors],
        "expenses": [dict(row) for row in expenses],
        "feedback": [dict(row) for row in feedback],
        "customers": [dict(row) for row in customers],
        "event_updates": [dict(row) for row in event_updates],
    })


@dashboard_pages.route("/api/customer/profile", methods=["PATCH"])
@role_required("customer")
def update_customer_profile():
    data = request.get_json(silent=True) or request.form
    full_name = (data.get("full_name") or "").strip()
    phone_raw = (data.get("phone") or "").strip()
    if not full_name or len(full_name) > 120:
        return jsonify({"message": "Enter a valid full name (up to 120 characters)."}), 400
    try:
        phone = normalize_indian_mobile(phone_raw)
    except ValueError as exc:
        return jsonify({"message": str(exc)}), 400
    with get_db() as connection:
        connection.execute(
            "UPDATE users SET full_name=?, phone=? WHERE id=?",
            (full_name, phone, int(current_user.get_id())),
        )
    return jsonify({
        "success": True,
        "full_name": full_name,
        "phone": phone,
        "message": "Profile updated.",
    })


@dashboard_pages.route("/api/bookings/<int:booking_id>/status", methods=["PATCH"])
@role_required("employee", "admin")
def update_booking_status(booking_id):
    data = request.get_json(silent=True) or request.form
    status = (data.get("status") or "").strip()
    if status not in ("Pending", "Confirmed", "Completed", "Cancelled"):
        return jsonify({"message": "Choose Pending, Confirmed, Completed, or Cancelled."}), 400
    with get_db() as connection:
        booking = connection.execute(
            "SELECT * FROM bookings WHERE id=?", (booking_id,)
        ).fetchone()
        if not booking:
            return jsonify({"message": "Booking not found."}), 404
        connection.execute(
            "UPDATE bookings SET status=? WHERE id=?", (status, booking_id)
        )
        if booking["email"]:
            record_simulated_notification(
                connection,
                booking["email"],
                None,
                f"Booking #{booking_id} ({booking['event_type']}) status updated to {status}.",
            )
    return jsonify({"success": True, "status": status, "message": f"Booking #{booking_id} marked {status}."})


@dashboard_pages.route("/api/employee/event-updates", methods=["GET", "POST"])
@role_required("employee", "admin")
def manage_event_updates():
    with get_db() as connection:
        if request.method == "GET":
            rows = connection.execute(
                """
                SELECT event_updates.*, users.full_name AS author_name
                FROM event_updates LEFT JOIN users ON users.id=event_updates.created_by
                ORDER BY event_updates.id DESC LIMIT 30
                """
            ).fetchall()
            return jsonify([dict(row) for row in rows])
        data = request.get_json(silent=True) or request.form
        event_name = (data.get("event_name") or "").strip()
        update_text = (data.get("update_text") or "").strip()
        status = (data.get("status") or "On Track").strip()
        if not event_name or not update_text:
            return jsonify({"message": "Event name and update details are required."}), 400
        if status not in ("On Track", "In Setup", "Completed", "Attention Needed"):
            status = "On Track"
        cursor = connection.execute(
            """
            INSERT INTO event_updates (event_name, update_text, status, created_by)
            VALUES (?, ?, ?, ?)
            """,
            (event_name[:120], update_text[:500], status, int(current_user.get_id())),
        )
    return jsonify({"success": True, "id": cursor.lastrowid, "message": "Event update posted."}), 201


@dashboard_pages.route("/api/employee/feedback/<int:review_id>", methods=["PATCH"])
@role_required("employee", "admin")
def update_feedback_review(review_id):
    data = request.get_json(silent=True) or request.form
    status = (data.get("status") or "Reviewed").strip()
    staff_note = (data.get("staff_note") or "").strip()[:300]
    if status not in ("Open", "Reviewed", "Resolved"):
        return jsonify({"message": "Choose Open, Reviewed, or Resolved."}), 400
    with get_db() as connection:
        cursor = connection.execute(
            "UPDATE reviews SET status=?, staff_note=? WHERE id=?",
            (status, staff_note, review_id),
        )
    if not cursor.rowcount:
        return jsonify({"message": "Feedback record not found."}), 404
    return jsonify({"success": True, "message": "Feedback updated."})


@dashboard_pages.route("/api/employee/tasks")
@role_required("employee")
def employee_tasks():
    with get_db() as connection:
        rows = connection.execute(
            """
            SELECT employee_tasks.*, bookings.event_type,
                bookings.date AS event_date, bookings.name AS customer_name
            FROM employee_tasks
            LEFT JOIN bookings ON bookings.id=employee_tasks.booking_id
            WHERE employee_tasks.employee_id=?
            ORDER BY CASE employee_tasks.status
                WHEN 'Pending' THEN 0 WHEN 'In Progress' THEN 1 ELSE 2 END,
                employee_tasks.id DESC
            """,
            (int(current_user.get_id()),),
        ).fetchall()
    return jsonify([dict(row) for row in rows])


@dashboard_pages.route("/api/employee/tasks/<int:task_id>", methods=["PATCH"])
@role_required("employee")
def update_employee_task_status(task_id):
    data = request.get_json(silent=True) or request.form
    status = (data.get("status") or "").strip()
    if status not in ("Pending", "In Progress", "Completed"):
        return jsonify({"message": "Choose Pending, In Progress or Completed."}), 400
    with get_db() as connection:
        cursor = connection.execute(
            """
            UPDATE employee_tasks SET status=?, updated_at=CURRENT_TIMESTAMP
            WHERE id=? AND employee_id=?
            """,
            (status, task_id, int(current_user.get_id())),
        )
    if not cursor.rowcount:
        return jsonify({"message": "Assigned task not found."}), 404
    return jsonify({"success": True, "message": "Task status updated."})
