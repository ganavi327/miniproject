from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
import os

import app
from modules.sms import normalize_indian_mobile, send_sms
from requests import RequestException
from twilio.base.exceptions import TwilioException
from twilio.request_validator import RequestValidator
from werkzeug.security import check_password_hash, generate_password_hash


class FeatureTests(unittest.TestCase):
    def setUp(self):
        self.original_db_path = app.DB_PATH
        self.original_csrf_enabled = app.app.config["WTF_CSRF_ENABLED"]
        app.app.config["WTF_CSRF_ENABLED"] = False
        self.temp_dir = tempfile.TemporaryDirectory()
        app.DB_PATH = Path(self.temp_dir.name) / "test.db"
        app.init_db()
        with app.app.app_context():
            with app.get_db() as connection:
                for name, email, phone, role in (
                    ("Test Customer", "customer@example.com", "555-0101", "customer"),
                    ("Test Employee", "employee@example.com", "555-0102", "employee"),
                    ("Test Admin", "admin@example.com", "555-0103", "admin"),
                ):
                    connection.execute(
                        """
                        INSERT INTO users (full_name, email, phone, password_hash, role)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (name, email, phone, generate_password_hash("test-password-123"), role),
                    )
        self.client = app.app.test_client()
        self.login(self.client, "customer@example.com", "customer")

    def tearDown(self):
        app.DB_PATH = self.original_db_path
        app.app.config["WTF_CSRF_ENABLED"] = self.original_csrf_enabled
        self.temp_dir.cleanup()

    def login(self, client, email, role, password="test-password-123"):
        response = client.post(
            "/api/login",
            data={
                "email": email,
                "password": password,
                "role": role,
            },
        )
        self.assertEqual(response.status_code, 200)
        return response

    def test_planner_returns_sample_model_estimates(self):
        response = self.client.post(
            "/api/features/planner",
            data={
                "event_type": "Marriage",
                "guests": "120",
                "budget": "300000",
                "theme": "floral",
                "venue_option": "Without Place",
                "outdoor": "true",
            },
        )
        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertGreater(result["predicted_budget"], 0)
        self.assertEqual(result["venue_option"], "Without Place")
        self.assertIn("LinearRegression", result["budget_method"])
        self.assertTrue(result["timeline"])
        self.assertTrue(result["vendors"])

    def test_feature_modules_render_on_separate_pages(self):
        hub = self.client.get("/features").get_data(as_text=True)
        home = self.client.get("/home").get_data(as_text=True)
        self.assertIn('data-book-event="Marriage"', home)
        self.assertNotIn('onclick="openBooking', home)
        self.assertIn('href="/planner"', hub)
        self.assertIn('href="/concerts"', hub)
        self.assertNotIn("Student project demo:", hub)
        planner = self.client.get("/planner").get_data(as_text=True)
        concerts = self.client.get("/concerts").get_data(as_text=True)
        guests = self.client.get("/guests").get_data(as_text=True)
        menu = self.client.get("/menu").get_data(as_text=True)
        invitations = self.client.get("/invitations").get_data(as_text=True)
        feedback = self.client.get("/feedback").get_data(as_text=True)
        self.assertIn('id="planner-form"', planner)
        self.assertNotIn('id="concert-search"', planner)
        self.assertIn('id="concert-search"', concerts)
        self.assertNotIn('id="planner-form"', concerts)
        self.assertIn('id="guest-form"', guests)
        self.assertIn('id="menu-form"', menu)
        self.assertIn('id="invitation-form"', invitations)
        self.assertIn('id="review-form"', feedback)

    def test_login_is_first_screen_and_role_login_opens_dashboard(self):
        anonymous = app.app.test_client()
        first_page = anonymous.get("/")
        self.assertEqual(first_page.status_code, 302)
        self.assertTrue(first_page.headers["Location"].endswith("/login"))

        login_page = anonymous.get("/login").get_data(as_text=True)
        self.assertIn('name="role"', login_page)
        self.assertIn('value="customer"', login_page)
        self.assertIn('value="employee"', login_page)
        self.assertIn('value="admin"', login_page)
        self.assertIn("data-toggle-password", login_page)
        self.assertIn("/customer-register", login_page)
        self.assertIn("/forgot-password", login_page)

        signed_in = anonymous.post(
            "/login",
            data={
                "role": "employee",
                "email": "employee@example.com",
                "password": "test-password-123",
            },
        )
        self.assertEqual(signed_in.status_code, 302)
        self.assertTrue(signed_in.headers["Location"].endswith("/employee/dashboard"))
        self.assertEqual(anonymous.get("/").status_code, 302)
        self.assertEqual(anonymous.get("/forgot-password").status_code, 200)

    def test_vip_can_book_reserved_seat_and_duplicate_checkin_is_rejected(self):
        concert = self.client.get("/api/concerts").get_json()[0]
        normal_booking = self.client.post(
            "/api/concert-bookings",
            json={
                "concert_id": concert["id"],
                "name": "Normal customer",
                "email": "normal@example.com",
                "category": "Normal",
                "seats": ["A1"],
            },
        )
        self.assertEqual(normal_booking.status_code, 400)

        vip_booking = self.client.post(
            "/api/concert-bookings",
            json={
                "concert_id": concert["id"],
                "name": "VIP customer",
                "email": "vip@example.com",
                "category": "VIP",
                "seats": ["A1"],
            },
        )
        self.assertEqual(vip_booking.status_code, 201)
        code = vip_booking.get_json()["ticket_code"]
        self.assertEqual(self.client.get(f"/api/tickets/{code}/qr").status_code, 200)
        self.login(self.client, "employee@example.com", "employee")
        self.assertEqual(self.client.post(f"/api/tickets/{code}/check-in").status_code, 200)
        self.assertEqual(self.client.post(f"/api/tickets/{code}/check-in").status_code, 409)

    def test_simultaneous_requests_cannot_book_the_same_seat(self):
        concert = self.client.get("/api/concerts").get_json()[0]
        seat = next(item["seat"] for item in concert["seats"] if item["status"] == "available")
        barrier = Barrier(2)

        def reserve(email):
            with app.app.test_client() as client:
                client.post(
                    "/api/login",
                    data={
                        "email": "customer@example.com",
                        "password": "test-password-123",
                        "role": "customer",
                    },
                )
                barrier.wait()
                return client.post(
                    "/api/concert-bookings",
                    json={
                        "concert_id": concert["id"],
                        "name": email.split("@", 1)[0],
                        "email": email,
                        "seats": [seat],
                    },
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as executor:
            statuses = list(executor.map(reserve, ("one@example.com", "two@example.com")))
        self.assertCountEqual(statuses, [201, 400])

    def test_guest_rsvp_checklist_and_review_features(self):
        guest = self.client.post(
            "/api/features/guests",
            data={"name": "Test Guest", "email": "guest@example.com"},
        ).get_json()
        update = self.client.patch(
            f"/api/features/guests/{guest['id']}",
            json={"rsvp": "Accepted"},
        )
        self.assertEqual(update.status_code, 200)
        self.assertEqual(self.client.get("/api/features/guests").get_json()[0]["rsvp"], "Accepted")

        task = self.client.post(
            "/api/features/checklist",
            data={"task": "Confirm venue"},
        ).get_json()
        self.assertEqual(
            self.client.patch(
                f"/api/features/checklist/{task['id']}",
                json={"done": True},
            ).status_code,
            200,
        )

        review = self.client.post(
            "/api/features/reviews",
            data={
                "module": "Event",
                "subject": "Test celebration",
                "rating": "5",
                "comment": "Amazing and excellent service",
            },
        )
        self.assertEqual(review.status_code, 201)
        self.assertEqual(review.get_json()["sentiment"], "Positive")

    def test_waitlist_is_alerted_after_ticket_cancellation(self):
        concert = self.client.get("/api/concerts").get_json()[0]
        self.client.post(
            f"/api/concerts/{concert['id']}/waitlist",
            data={"name": "Waiting customer", "email": "wait@example.com"},
        )
        seat = next(item["seat"] for item in concert["seats"] if item["status"] == "available")
        ticket = self.client.post(
            "/api/concert-bookings",
            json={
                "concert_id": concert["id"],
                "name": "Ticket holder",
                "email": "ticket@example.com",
                "seats": [seat],
            },
        ).get_json()
        self.login(self.client, "employee@example.com", "employee")
        response = self.client.post(f"/api/concert-tickets/{ticket['ticket_id']}/cancel")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json()["waitlist_alert"]["email"],
            "customer@example.com",
        )

    def test_customer_dashboard_history_cancellation_and_demo_notification(self):
        dashboard_redirect = self.client.get("/")
        self.assertEqual(dashboard_redirect.status_code, 302)
        self.assertTrue(dashboard_redirect.headers["Location"].endswith("/customer/dashboard"))
        self.assertEqual(self.client.get("/features").status_code, 200)
        response = self.client.post(
            "/api/login",
            data={
                "email": "customer@example.com",
                "password": "test-password-123",
                "role": "customer",
            },
        )
        self.assertEqual(response.get_json()["redirect"], "/customer/dashboard")
        booking = self.client.post(
            "/api/bookings",
            data={
                "name": "Demo Customer",
                "phone": "555-0101",
                "event_type": "Marriage",
                "venue_option": "With Place",
            },
        )
        self.assertEqual(booking.status_code, 201)
        with app.app.app_context():
            with app.get_db() as connection:
                delivery = connection.execute(
                    "SELECT status FROM sms_deliveries "
                    "WHERE related_type='event_booking' AND related_id=?",
                    (booking.get_json()["booking_id"],),
                ).fetchone()
        self.assertEqual(delivery["status"], "skipped")
        self.assertEqual(self.client.get("/customer/dashboard").status_code, 200)
        history = self.client.get("/api/customer/history").get_json()
        self.assertEqual(len(history["event_bookings"]), 1)

        cancelled = self.client.post(
            f"/api/customer/bookings/{booking.get_json()['booking_id']}/cancel"
        )
        self.assertEqual(cancelled.status_code, 200)
        history = self.client.get("/api/customer/history").get_json()
        self.assertEqual(history["event_bookings"][0]["status"], "Cancelled")
        self.assertTrue(history["notifications"])
        self.assertIn("not sent", history["notifications"][0]["status"])

        concert = self.client.get("/api/concerts").get_json()[0]
        available_seat = next(
            seat["seat"] for seat in concert["seats"] if seat["status"] == "available"
        )
        ticket = self.client.post(
            "/api/concert-bookings",
            json={
                "concert_id": concert["id"],
                "name": "Demo Customer",
                "email": "customer@example.com",
                "seats": [available_seat],
            },
        )
        self.assertEqual(ticket.status_code, 201)
        ticket_id = ticket.get_json()["ticket_id"]
        self.assertEqual(
            self.client.post(f"/api/customer/tickets/{ticket_id}/cancel").status_code,
            200,
        )
        history = self.client.get("/api/customer/history").get_json()
        self.assertEqual(history["concert_tickets"][0]["status"], "Cancelled")

    def test_employee_dashboard_and_admin_management_apis(self):
        login = self.client.post(
            "/api/login",
            data={
                "email": "employee@example.com",
                "password": "test-password-123",
                "role": "employee",
            },
        )
        self.assertEqual(login.get_json()["redirect"], "/employee/dashboard")
        self.assertEqual(self.client.get("/employee/dashboard").status_code, 200)
        self.assertEqual(self.client.get("/api/employee/overview").status_code, 200)
        self.login(self.client, "admin@example.com", "admin")

        artist = self.client.post(
            "/api/admin/artists",
            json={"name": "Demo Artist", "genre": "Jazz", "bio": "A test profile", "popularity": 76},
        )
        self.assertEqual(artist.status_code, 201)
        event = self.client.post(
            "/api/admin/events",
            json={"name": "Graduation", "description": "Graduation celebration"},
        )
        self.assertEqual(event.status_code, 201)
        planner = self.client.post(
            "/api/features/planner",
            data={
                "event_type": "Graduation",
                "guests": "100",
                "budget": "200000",
                "theme": "modern",
                "venue_option": "With Place",
            },
        )
        self.assertEqual(planner.status_code, 200)
        concert = self.client.post(
            "/api/admin/concerts",
            json={
                "title": "Jazz Evening",
                "artist": "Demo Artist",
                "artist_id": artist.get_json()["id"],
                "genre": "Jazz",
                "venue": "Demo Hall",
                "city": "Pune",
                "event_date": "2027-05-01",
                "event_time": "20:30",
                "capacity": 120,
                "base_price": 499,
            },
        )
        self.assertEqual(concert.status_code, 201)
        saved = next(
            item for item in self.client.get("/api/admin/concerts").get_json()
            if item["id"] == concert.get_json()["id"]
        )
        self.assertEqual(saved["event_time"], "20:30")
        self.assertEqual(saved["artist"], "Demo Artist")
        edited = self.client.patch(
            f"/api/admin/concerts/{concert.get_json()['id']}",
            json={"event_time": "21:00", "description": "Updated concert details"},
        )
        self.assertEqual(edited.status_code, 200)
        updated = next(
            item for item in self.client.get("/api/admin/concerts").get_json()
            if item["id"] == concert.get_json()["id"]
        )
        self.assertEqual(updated["event_time"], "21:00")

        user = self.client.post(
            "/api/admin/users",
            json={
                "full_name": "Staff Demo",
                "email": "staff@example.com",
                "phone": "9876543214",
                "role": "employee",
                "password": "a-strong-password-123",
            },
        )
        self.assertEqual(user.status_code, 201)
        user_update = self.client.patch(
            f"/api/admin/users/{user.get_json()['id']}",
            json={"role": "admin", "status": "Inactive"},
        )
        self.assertEqual(user_update.status_code, 200)
        summary = self.client.get("/api/admin/summary").get_json()
        self.assertIn("popular_events", summary)
        self.assertEqual(summary["users"]["admin"], 1)
        self.assertIn("estimated_revenue", summary)
        self.assertIn("total_events", summary)
        self.assertIn("total_concerts", summary)
        self.assertIn("total_customers", summary)
        self.assertIn("total_employees", summary)
        self.assertIn("total_bookings", summary)
        self.assertIn("monthly_revenue", summary)
        self.assertNotIn("demo_ticket_sales", summary)
        users = self.client.get("/api/admin/users").get_json()
        self.assertTrue(all("password_hash" not in user for user in users))
        admin_page = self.client.get("/admin")
        self.assertEqual(admin_page.status_code, 200)
        self.assertIn(b"Customer bookings", admin_page.data)
        self.assertIn(b"admin-event-bookings", admin_page.data)
        self.assertEqual(self.client.get("/admin/sms-history").status_code, 200)

    def test_admin_bookings_show_customer_and_event_or_concert_details(self):
        forbidden = self.client.get("/api/admin/bookings")
        self.assertEqual(forbidden.status_code, 403)

        event_response = self.client.post(
            "/api/bookings",
            data={
                "name": "Test Customer",
                "phone": "1111111111",
                "event_type": "Marriage",
                "venue_option": "With Place",
                "location": "Pune",
                "guests": "80",
                "date": "2027-06-15",
            },
        )
        self.assertEqual(event_response.status_code, 201)

        concert = self.client.get("/api/concerts").get_json()[0]
        seat = next(
            item["seat"] for item in concert["seats"] if item["status"] == "available"
        )
        concert_response = self.client.post(
            "/api/concert-bookings",
            json={
                "concert_id": concert["id"],
                "seats": [seat],
                "category": "Normal",
            },
        )
        self.assertEqual(concert_response.status_code, 201)

        self.login(self.client, "admin@example.com", "admin")
        result = self.client.get("/api/admin/bookings")
        self.assertEqual(result.status_code, 200)
        bookings = result.get_json()
        event = next(
            item for item in bookings["event_bookings"]
            if item["id"] == event_response.get_json()["booking_id"]
        )
        ticket = next(
            item for item in bookings["concert_bookings"]
            if item["id"] == concert_response.get_json()["ticket_id"]
        )
        self.assertEqual(event["customer_name"], "Test Customer")
        self.assertEqual(event["event_type"], "Marriage")
        self.assertEqual(event["event_date"], "2027-06-15")
        self.assertEqual(event["guests"], 80)
        self.assertEqual(ticket["customer_name"], "Test Customer")
        self.assertEqual(ticket["concert_title"], concert["title"])
        self.assertIn(seat, ticket["seat_numbers"])
        self.assertIn("Simulated Payment", ticket["payment_status"])

    def test_password_authentication_and_role_restrictions(self):
        anonymous = app.app.test_client()
        self.assertEqual(anonymous.get("/planner").status_code, 200)
        self.assertEqual(anonymous.get("/admin").status_code, 302)
        self.assertEqual(anonymous.get("/api/admin/summary").status_code, 401)

        forbidden = self.client.get("/employee/dashboard")
        self.assertEqual(forbidden.status_code, 403)
        forbidden_api = self.client.get("/api/admin/summary")
        self.assertEqual(forbidden_api.status_code, 403)
        self.assertEqual(self.client.get("/admin/sms-history").status_code, 403)

        bad_login = anonymous.post(
            "/api/login",
            data={
                "email": "customer@example.com",
                "password": "incorrect-password",
                "role": "customer",
            },
        )
        self.assertEqual(bad_login.status_code, 401)
        form_login = anonymous.post(
            "/customer-login",
            data={"email": "customer@example.com", "password": "incorrect-password"},
        )
        self.assertEqual(form_login.status_code, 200)
        self.assertIn(b"Invalid email or password.", form_login.data)
        successful_form_login = anonymous.post(
            "/customer-login",
            data={
                "email": "customer@example.com",
                "password": "test-password-123",
            },
        )
        self.assertEqual(successful_form_login.status_code, 302)
        self.assertEqual(
            successful_form_login.headers["Location"],
            "/customer/dashboard",
        )
        self.assertTrue(app.app.config["SESSION_COOKIE_HTTPONLY"])
        self.assertEqual(app.app.config["SESSION_COOKIE_SAMESITE"], "Lax")
        self.assertEqual(
            anonymous.post(
                "/api/login",
                data={
                    "email": "customer@example.com",
                    "password": "test-password-123",
                    "role": "admin",
                },
            ).status_code,
            401,
        )

    def test_customer_registration_hashes_password_and_scopes_bookings(self):
        registration = self.client.post(
            "/customer-register",
            data={
                "full_name": "Second Customer",
                "email": "second@example.com",
                "phone": "09876543210",
                "password": "a-strong-password-123",
                "confirm_password": "a-strong-password-123",
                "sms_consent": "y",
            },
        )
        self.assertEqual(registration.status_code, 302)
        with app.app.app_context():
            with app.get_db() as connection:
                row = connection.execute(
                    "SELECT password_hash, phone, sms_consent FROM users WHERE email='second@example.com'"
                ).fetchone()
        self.assertNotEqual(row["password_hash"], "a-strong-password-123")
        self.assertTrue(check_password_hash(row["password_hash"], "a-strong-password-123"))
        self.assertEqual(row["phone"], "+919876543210")
        self.assertEqual(row["sms_consent"], 1)

        self.login(self.client, "customer@example.com", "customer")
        booking = self.client.post(
            "/api/bookings",
            data={
                "name": "First Customer",
                "phone": "555-0101",
                "event_type": "Marriage",
                "venue_option": "With Place",
            },
        )
        self.assertEqual(booking.status_code, 201)
        self.login(
            self.client,
            "second@example.com",
            "customer",
            password="a-strong-password-123",
        )
        response = self.client.post(
            f"/api/customer/bookings/{booking.get_json()['booking_id']}/cancel"
        )
        self.assertEqual(response.status_code, 404)

    def test_csrf_protects_state_changing_login_and_contact_requests(self):
        app.app.config["WTF_CSRF_ENABLED"] = True
        client = app.app.test_client()
        login = client.post(
            "/api/login",
            data={
                "email": "customer@example.com",
                "password": "test-password-123",
                "role": "customer",
            },
        )
        contact = client.post(
            "/api/contact",
            data={"name": "Visitor", "email": "visitor@example.com", "message": "Hello"},
        )
        self.assertEqual(login.status_code, 400)
        self.assertEqual(contact.status_code, 400)
        app.app.config["WTF_CSRF_ENABLED"] = False

    def test_initial_admin_cli_bootstraps_a_hashed_account(self):
        with app.app.app_context():
            with app.get_db() as connection:
                connection.execute(
                    "UPDATE users SET status='Inactive' WHERE role='admin'"
                )
        result = app.app.test_cli_runner().invoke(
            args=[
                "create-admin",
                "--name",
                "Bootstrap Admin",
                "--email",
                "bootstrap@example.com",
                "--phone",
                "9876543215",
                "--password",
                "bootstrap-password-123",
            ]
        )
        self.assertEqual(result.exit_code, 0, result.output)
        with app.app.app_context():
            with app.get_db() as connection:
                row = connection.execute(
                    "SELECT password_hash FROM users WHERE email='bootstrap@example.com'"
                ).fetchone()
        self.assertTrue(
            check_password_hash(row["password_hash"], "bootstrap-password-123")
        )

    def test_additive_schema_migration_preserves_existing_booking(self):
        temporary_path = app.DB_PATH
        legacy_path = Path(self.temp_dir.name) / "legacy.db"
        connection = sqlite3.connect(legacy_path)
        try:
            connection.execute(
                """
                CREATE TABLE bookings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
                    phone TEXT NOT NULL, email TEXT, event_type TEXT NOT NULL,
                    venue_option TEXT NOT NULL, location TEXT, guests INTEGER,
                    date TEXT, status TEXT NOT NULL DEFAULT 'Pending'
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, full_name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE, phone TEXT NOT NULL,
                    role TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Active',
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            connection.execute(
                """
                INSERT INTO users (full_name, email, phone, role)
                VALUES ('Existing User', 'existing@example.com', '555-0103', 'customer')
                """
            )
            connection.execute(
                """
                CREATE TABLE sms_deliveries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER REFERENCES users(id),
                    recipient TEXT NOT NULL,
                    purpose TEXT NOT NULL,
                    related_type TEXT,
                    related_id INTEGER,
                    dedupe_key TEXT UNIQUE,
                    status TEXT NOT NULL DEFAULT 'pending'
                        CHECK(status IN ('pending', 'sent', 'failed', 'skipped')),
                    message_sid TEXT UNIQUE,
                    provider_status TEXT,
                    error_code TEXT,
                    error_message TEXT,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    sent_at DATETIME
                )
                """
            )
            connection.execute(
                """
                INSERT INTO sms_deliveries
                    (user_id, recipient, purpose, status, message_sid, provider_status)
                VALUES (1, '+919876543210', 'event_booking_confirmation', 'sent',
                    'SM00000000000000000000000000000001', 'sent')
                """
            )
            connection.execute(
                """
                INSERT INTO bookings
                    (name, phone, email, event_type, venue_option, guests, status)
                VALUES ('Existing User', '555-0103', 'existing@example.com',
                    'Marriage', 'With Place', 80, 'Pending')
                """
            )
            connection.commit()
        finally:
            connection.close()
        try:
            app.DB_PATH = legacy_path
            app.init_db()
            with app.get_db() as connection:
                booking = connection.execute(
                    "SELECT name, user_id FROM bookings WHERE email='existing@example.com'"
                ).fetchone()
                user = connection.execute(
                    "SELECT id, password_hash, sms_consent "
                    "FROM users WHERE email='existing@example.com'"
                ).fetchone()
                old_delivery = connection.execute(
                    "SELECT status, message_sid, provider_status FROM sms_deliveries"
                ).fetchone()
                connection.execute(
                    """
                    INSERT INTO sms_deliveries (recipient, purpose, status)
                    VALUES ('+919876543210', 'event_reminder', 'delivered')
                    """
                )
                columns = {
                    row["name"] for row in connection.execute("PRAGMA table_info(concerts)")
                }
            self.assertEqual(booking["name"], "Existing User")
            self.assertEqual(booking["user_id"], user["id"])
            self.assertIsNone(user["password_hash"])
            self.assertEqual(user["sms_consent"], 0)
            self.assertEqual(old_delivery["status"], "accepted")
            self.assertEqual(old_delivery["provider_status"], "sent")
            self.assertTrue(old_delivery["message_sid"].startswith("SM"))
            self.assertTrue({"artist_id", "event_time", "description"} <= columns)
        finally:
            app.DB_PATH = temporary_path
            app.init_db()

    def test_indian_mobile_numbers_are_normalized_and_validated(self):
        self.assertEqual(normalize_indian_mobile("09876543210"), "+919876543210")
        self.assertEqual(normalize_indian_mobile("+91 98765 43210"), "+919876543210")
        for invalid_number in ("555-0101", "1234567890", "+1 9876543210"):
            with self.subTest(phone=invalid_number):
                with self.assertRaises(ValueError):
                    normalize_indian_mobile(invalid_number)

    def test_sms_preferences_validate_registered_number_and_support_opt_out(self):
        invalid_number = self.client.post(
            "/api/customer/sms-preferences",
            json={"sms_consent": True},
        )
        self.assertEqual(invalid_number.status_code, 400)
        with app.app.app_context():
            with app.get_db() as connection:
                connection.execute(
                    "UPDATE users SET phone='09876543210' WHERE email='customer@example.com'"
                )
        opted_in = self.client.post(
            "/api/customer/sms-preferences",
            json={"sms_consent": True},
        )
        self.assertEqual(opted_in.status_code, 200)
        self.assertTrue(opted_in.get_json()["sms_consent"])
        opted_out = self.client.post(
            "/api/customer/sms-preferences",
            json={"sms_consent": False},
        )
        self.assertEqual(opted_out.status_code, 200)
        self.assertFalse(opted_out.get_json()["sms_consent"])
        with app.app.app_context():
            with app.get_db() as connection:
                user = connection.execute(
                    "SELECT phone, sms_consent FROM users WHERE email='customer@example.com'"
                ).fetchone()
        self.assertEqual(user["phone"], "+919876543210")
        self.assertEqual(user["sms_consent"], 0)

    def test_booking_commits_even_when_sms_configuration_is_missing(self):
        with app.app.app_context():
            with app.get_db() as connection:
                connection.execute(
                    "UPDATE users SET phone='+919876543210', sms_consent=1 "
                    "WHERE email='customer@example.com'"
                )
        with patch.dict(
            os.environ,
            {
                "TWILIO_ACCOUNT_SID": "",
                "TWILIO_AUTH_TOKEN": "",
                "TWILIO_MESSAGING_SERVICE_SID": "",
                "TWILIO_FROM_NUMBER": "",
                "TWILIO_STATUS_CALLBACK_URL": "",
            },
        ):
            response = self.client.post(
                "/api/bookings",
                data={
                    "name": "Test Customer",
                    "phone": "1111111111",
                    "event_type": "Marriage",
                    "venue_option": "With Place",
                    "date": "2027-03-01",
                },
            )
        self.assertEqual(response.status_code, 201)
        with app.app.app_context():
            with app.get_db() as connection:
                booking = connection.execute(
                    "SELECT id FROM bookings ORDER BY id DESC LIMIT 1"
                ).fetchone()
                delivery = connection.execute(
                    "SELECT status, error_message, message_sid FROM sms_deliveries "
                    "WHERE related_type='event_booking' AND related_id=?",
                    (booking["id"],),
                ).fetchone()
        self.assertEqual(delivery["status"], "failed")
        self.assertIn("credentials", delivery["error_message"])
        self.assertIsNone(delivery["message_sid"])

    def test_booking_commits_when_twilio_provider_request_fails(self):
        with app.app.app_context():
            with app.get_db() as connection:
                connection.execute(
                    "UPDATE users SET phone='+919876543210', sms_consent=1 "
                    "WHERE email='customer@example.com'"
                )
        twilio_environment = {
            "TWILIO_ACCOUNT_SID": "AC" + "a" * 32,
            "TWILIO_AUTH_TOKEN": "test-auth-token",
            "TWILIO_MESSAGING_SERVICE_SID": "MG" + "c" * 32,
            "TWILIO_INDIA_ROUTE": "international",
            "TWILIO_STATUS_CALLBACK_URL": "https://preravi.example/api/webhooks/twilio/sms-status",
        }
        with patch.dict(os.environ, twilio_environment):
            with patch("modules.sms.Client") as twilio_client:
                twilio_client.return_value.messages.create.side_effect = RequestException(
                    "provider unavailable"
                )
                response = self.client.post(
                    "/api/bookings",
                    data={
                        "name": "Test Customer",
                        "phone": "1111111111",
                        "event_type": "Marriage",
                        "venue_option": "With Place",
                        "date": "2027-03-01",
                    },
                )
        self.assertEqual(response.status_code, 201)
        with app.app.app_context():
            with app.get_db() as connection:
                booking = connection.execute(
                    "SELECT id FROM bookings ORDER BY id DESC LIMIT 1"
                ).fetchone()
                delivery = connection.execute(
                    "SELECT status, error_message FROM sms_deliveries "
                    "WHERE related_type='event_booking' AND related_id=?",
                    (booking["id"],),
                ).fetchone()
        self.assertEqual(delivery["status"], "failed")
        self.assertIn("provider unavailable", delivery["error_message"])

    def test_concert_booking_sends_to_the_registered_number(self):
        with app.app.app_context():
            with app.get_db() as connection:
                connection.execute(
                    "UPDATE users SET phone='09876543210', sms_consent=1 "
                    "WHERE email='customer@example.com'"
                )
        concert = self.client.get("/api/concerts").get_json()[0]
        seat = next(
            item["seat"] for item in concert["seats"] if item["status"] == "available"
        )
        environment = {
            "TWILIO_ACCOUNT_SID": "AC" + "a" * 32,
            "TWILIO_AUTH_TOKEN": "test-auth-token",
            "TWILIO_MESSAGING_SERVICE_SID": "MG" + "c" * 32,
            "TWILIO_INDIA_ROUTE": "international",
            "TWILIO_STATUS_CALLBACK_URL": "",
        }
        with patch.dict(os.environ, environment):
            with patch("modules.sms.Client") as twilio_client:
                twilio_client.return_value.messages.create.return_value = SimpleNamespace(
                    status="queued",
                    sid="SM" + "e" * 32,
                )
                response = self.client.post(
                    "/api/concert-bookings",
                    json={
                        "concert_id": concert["id"],
                        "name": "Untrusted submitted name",
                        "email": "other@example.com",
                        "seats": [seat],
                    },
                )
        self.assertEqual(response.status_code, 201)
        provider_parameters = (
            twilio_client.return_value.messages.create.call_args.kwargs
        )
        self.assertEqual(provider_parameters["to"], "+919876543210")
        self.assertNotIn("status_callback", provider_parameters)
        ticket_id = response.get_json()["ticket_id"]
        with app.app.app_context():
            with app.get_db() as connection:
                delivery = connection.execute(
                    """
                    SELECT recipient, status, message_sid
                    FROM sms_deliveries
                    WHERE related_type='concert_ticket' AND related_id=?
                    """,
                    (ticket_id,),
                ).fetchone()
        self.assertEqual(delivery["recipient"], "+919876543210")
        self.assertEqual(delivery["status"], "accepted")
        self.assertIsNotNone(delivery["message_sid"])

    def test_twilio_status_callback_is_signed_and_updates_delivery_state(self):
        account_sid = "AC" + "a" * 32
        message_sid = "SM" + "b" * 32
        auth_token = "test-auth-token"
        callback_url = "https://preravi.example/api/webhooks/twilio/sms-status"
        twilio_environment = {
            "TWILIO_ACCOUNT_SID": account_sid,
            "TWILIO_AUTH_TOKEN": auth_token,
            "TWILIO_MESSAGING_SERVICE_SID": "MG" + "c" * 32,
            "TWILIO_FROM_NUMBER": "",
            "TWILIO_INDIA_ROUTE": "international",
            "TWILIO_STATUS_CALLBACK_URL": callback_url,
        }
        with app.app.app_context():
            with patch.dict(os.environ, twilio_environment):
                with patch("modules.sms.Client") as twilio_client:
                    twilio_client.return_value.messages.create.return_value = SimpleNamespace(
                        status="queued",
                        sid=message_sid,
                    )
                    delivery = send_sms(
                        user_id=1,
                        recipient="9876543210",
                        consent=True,
                        purpose="event_booking_confirmation",
                        values={
                            "customer_name": "Test Customer",
                            "item_type": "event",
                            "booking_id": "test-1",
                            "item_name": "Marriage",
                            "booking_date": "2027-03-01",
                            "status": "Pending",
                        },
                        related_type="test",
                        related_id=1,
                    )
                self.assertEqual(delivery["status"], "accepted")
                self.assertEqual(delivery["message_sid"], message_sid)

                params = {
                    "MessageSid": message_sid,
                    "MessageStatus": "sent",
                }
                signature = RequestValidator(auth_token).compute_signature(
                    callback_url, params
                )
                rejected = self.client.post(
                    "/api/webhooks/twilio/sms-status",
                    data=params,
                    headers={"X-Twilio-Signature": "invalid"},
                )
                self.assertEqual(rejected.status_code, 403)
                accepted = self.client.post(
                    "/api/webhooks/twilio/sms-status",
                    data=params,
                    headers={"X-Twilio-Signature": signature},
                )
                self.assertEqual(accepted.status_code, 204)
                params["MessageStatus"] = "delivered"
                signature = RequestValidator(auth_token).compute_signature(
                    callback_url, params
                )
                delivered = self.client.post(
                    "/api/webhooks/twilio/sms-status",
                    data=params,
                    headers={"X-Twilio-Signature": signature},
                )
                self.assertEqual(delivered.status_code, 204)
                params["MessageStatus"] = "queued"
                signature = RequestValidator(auth_token).compute_signature(
                    callback_url, params
                )
                stale_update = self.client.post(
                    "/api/webhooks/twilio/sms-status",
                    data=params,
                    headers={"X-Twilio-Signature": signature},
                )
                self.assertEqual(stale_update.status_code, 204)

        with app.app.app_context():
            with app.get_db() as connection:
                row = connection.execute(
                    "SELECT status, provider_status FROM sms_deliveries WHERE message_sid=?",
                    (message_sid,),
                ).fetchone()
        self.assertEqual(row["status"], "delivered")
        self.assertEqual(row["provider_status"], "delivered")

        self.assertEqual(self.client.get("/api/admin/sms-deliveries").status_code, 403)
        self.login(self.client, "admin@example.com", "admin")
        admin_rows = self.client.get("/api/admin/sms-deliveries").get_json()
        self.assertEqual(admin_rows[0]["status"], "delivered")
        self.assertTrue(admin_rows[0]["recipient"].endswith("3210"))

    def test_outbound_sms_does_not_require_a_status_callback(self):
        environment = {
            "TWILIO_ACCOUNT_SID": "AC" + "a" * 32,
            "TWILIO_AUTH_TOKEN": "test-auth-token",
            "TWILIO_MESSAGING_SERVICE_SID": "MG" + "c" * 32,
            "TWILIO_INDIA_ROUTE": "international",
            "TWILIO_STATUS_CALLBACK_URL": "",
        }
        with app.app.app_context():
            with patch.dict(os.environ, environment):
                with patch("modules.sms.Client") as twilio_client:
                    twilio_client.return_value.messages.create.return_value = SimpleNamespace(
                        status="queued",
                        sid="SM" + "d" * 32,
                    )
                    delivery = send_sms(
                        user_id=1,
                        recipient="9876543210",
                        consent=True,
                        purpose="event_booking_confirmation",
                        values={
                            "customer_name": "Test Customer",
                            "item_type": "event",
                            "booking_id": "test-no-callback",
                            "item_name": "Marriage",
                            "booking_date": "2027-03-01",
                            "status": "Pending",
                        },
                        related_type="test",
                        related_id=2,
                    )
        self.assertEqual(delivery["status"], "accepted")
        parameters = twilio_client.return_value.messages.create.call_args.kwargs
        self.assertNotIn("status_callback", parameters)

    def test_event_booking_sends_one_accepted_sms_to_registered_mobile(self):
        with app.app.app_context():
            with app.get_db() as connection:
                connection.execute(
                    "UPDATE users SET phone='09876543210', sms_consent=1 "
                    "WHERE email='customer@example.com'"
                )
        environment = {
            "TWILIO_ACCOUNT_SID": "AC" + "a" * 32,
            "TWILIO_AUTH_TOKEN": "test-auth-token",
            "TWILIO_MESSAGING_SERVICE_SID": "MG" + "c" * 32,
            "TWILIO_INDIA_ROUTE": "international",
            "TWILIO_STATUS_CALLBACK_URL": "",
        }
        with patch.dict(os.environ, environment):
            with patch("modules.sms.Client") as twilio_client:
                twilio_client.return_value.messages.create.return_value = SimpleNamespace(
                    status="queued",
                    sid="SM" + "f" * 32,
                )
                response = self.client.post(
                    "/api/bookings",
                    data={
                        "name": "Test Customer",
                        "phone": "1111111111",
                        "event_type": "Marriage",
                        "venue_option": "With Place",
                        "date": "2027-03-01",
                    },
                )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(twilio_client.return_value.messages.create.call_count, 1)
        request_parameters = twilio_client.return_value.messages.create.call_args.kwargs
        self.assertEqual(request_parameters["to"], "+919876543210")
        self.assertIn("Marriage", request_parameters["body"])
        self.assertIn("2027-03-01", request_parameters["body"])
        booking_id = response.get_json()["booking_id"]
        with app.app.app_context():
            with app.get_db() as connection:
                delivery = connection.execute(
                    """
                    SELECT status, attempt_count, message_sid
                    FROM sms_deliveries
                    WHERE related_type='event_booking' AND related_id=?
                    """,
                    (booking_id,),
                ).fetchone()
        self.assertEqual(delivery["status"], "accepted")
        self.assertEqual(delivery["attempt_count"], 1)
        self.assertEqual(delivery["message_sid"], "SM" + "f" * 32)

    def test_sms_retries_rate_limits_but_stops_after_three_attempts(self):
        environment = {
            "TWILIO_ACCOUNT_SID": "AC" + "a" * 32,
            "TWILIO_AUTH_TOKEN": "test-auth-token",
            "TWILIO_MESSAGING_SERVICE_SID": "MG" + "c" * 32,
            "TWILIO_INDIA_ROUTE": "international",
            "TWILIO_STATUS_CALLBACK_URL": "",
        }
        rate_limit = TwilioException("rate limited")
        rate_limit.status = 429
        with app.app.app_context():
            with patch.dict(os.environ, environment):
                with patch("modules.sms.time.sleep") as sleep:
                    with patch("modules.sms.Client") as twilio_client:
                        twilio_client.return_value.messages.create.side_effect = rate_limit
                        delivery = send_sms(
                            user_id=1,
                            recipient="9876543210",
                            consent=True,
                            purpose="event_booking_confirmation",
                            values={
                                "customer_name": "Test Customer",
                                "item_type": "event",
                                "booking_id": "retry-test",
                                "item_name": "Marriage",
                                "booking_date": "2027-03-01",
                                "status": "Pending",
                            },
                            related_type="retry_test",
                            related_id=1,
                        )
        self.assertEqual(twilio_client.return_value.messages.create.call_count, 3)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(delivery["status"], "failed")
        self.assertEqual(delivery["attempt_count"], 3)

    def test_duplicate_booking_sms_does_not_call_twilio_twice(self):
        environment = {
            "TWILIO_ACCOUNT_SID": "AC" + "a" * 32,
            "TWILIO_AUTH_TOKEN": "test-auth-token",
            "TWILIO_MESSAGING_SERVICE_SID": "MG" + "c" * 32,
            "TWILIO_INDIA_ROUTE": "international",
            "TWILIO_STATUS_CALLBACK_URL": "",
        }
        values = {
            "customer_name": "Test Customer",
            "item_type": "event",
            "booking_id": "duplicate-test",
            "item_name": "Marriage",
            "booking_date": "2027-03-01",
            "status": "Pending",
        }
        with app.app.app_context():
            with patch.dict(os.environ, environment):
                with patch("modules.sms.Client") as twilio_client:
                    twilio_client.return_value.messages.create.return_value = SimpleNamespace(
                        status="queued",
                        sid="SM" + "g" * 32,
                    )
                    first = send_sms(
                        user_id=1,
                        recipient="9876543210",
                        consent=True,
                        purpose="event_booking_confirmation",
                        values=values,
                        related_type="event_booking",
                        related_id=999,
                    )
                    duplicate = send_sms(
                        user_id=1,
                        recipient="9876543210",
                        consent=True,
                        purpose="event_booking_confirmation",
                        values=values,
                        related_type="event_booking",
                        related_id=999,
                    )
        self.assertEqual(twilio_client.return_value.messages.create.call_count, 1)
        self.assertEqual(first["id"], duplicate["id"])
        self.assertEqual(duplicate["status"], "accepted")

    def test_upgraded_dashboards_recommendations_profile_and_employee_workflows(self):
        # Customer recommendations, profile update, events, and notifications
        recs = self.client.get("/api/customer/recommendations?interests=floral+wedding")
        self.assertEqual(recs.status_code, 200)
        self.assertTrue(recs.get_json()["recommendations"])

        events = self.client.get("/api/events")
        self.assertEqual(events.status_code, 200)
        self.assertTrue(any(ev["name"] == "Marriage" for ev in events.get_json()))

        profile = self.client.patch(
            "/api/customer/profile",
            json={"full_name": "Updated Customer", "phone": "09876543210"},
        )
        self.assertEqual(profile.status_code, 200)
        self.assertEqual(profile.get_json()["phone"], "+919876543210")

        booking = self.client.post(
            "/api/bookings",
            data={
                "name": "Updated Customer",
                "phone": "9876543210",
                "event_type": "Marriage",
                "venue_option": "With Place",
                "guests": "120",
                "date": "2027-08-20",
            },
        )
        self.assertEqual(booking.status_code, 201)
        booking_id = booking.get_json()["booking_id"]

        review = self.client.post(
            "/api/features/reviews",
            data={"module": "Event", "subject": "Marriage", "rating": "5", "comment": "Wonderful arrangement"},
        )
        self.assertEqual(review.status_code, 201)
        review_id = review.get_json()["id"]

        cust_html = self.client.get("/customer/dashboard").get_data(as_text=True)
        self.assertIn("dashboard-sidebar", cust_html)
        self.assertIn("mobile-bottom-nav", cust_html)
        self.assertIn("customer-budget-form", cust_html)
        self.assertIn("qr-modal", cust_html)
        self.assertIn("dashboard-sidebar", self.client.get("/planner").get_data(as_text=True))
        self.assertEqual(self.client.get("/api/notifications").status_code, 200)
        self.assertEqual(self.client.patch(f"/api/bookings/{booking_id}/status", json={"status": "Confirmed"}).status_code, 403)

        # Employee booking status, event updates, feedback management, and overview
        self.login(self.client, "employee@example.com", "employee")
        emp_html = self.client.get("/employee/dashboard").get_data(as_text=True)
        self.assertIn("employee-customers-section", emp_html)
        self.assertIn("employee-updates-section", emp_html)

        status_res = self.client.patch(f"/api/bookings/{booking_id}/status", json={"status": "Confirmed"})
        self.assertEqual(status_res.status_code, 200)
        self.assertEqual(status_res.get_json()["status"], "Confirmed")

        upd_res = self.client.post(
            "/api/employee/event-updates",
            json={"event_name": "Marriage", "status": "In Setup", "update_text": "Stage decor started"},
        )
        self.assertEqual(upd_res.status_code, 201)

        fb_res = self.client.patch(f"/api/employee/feedback/{review_id}", json={"status": "Resolved"})
        self.assertEqual(fb_res.status_code, 200)

        overview = self.client.get("/api/employee/overview").get_json()
        self.assertTrue(overview["customers"])
        self.assertTrue(overview["event_updates"])
        self.assertEqual(overview["event_bookings"][0]["status"], "Confirmed")

        # Admin notifications, SMS history layout, and summary
        self.login(self.client, "admin@example.com", "admin")
        admin_html = self.client.get("/admin").get_data(as_text=True)
        self.assertIn("Welcome Admin", admin_html)
        self.assertIn("notifications-admin", admin_html)
        sms_html = self.client.get("/admin/sms-history").get_data(as_text=True)
        self.assertIn("dashboard-sidebar", sms_html)
        self.assertEqual(self.client.get("/api/notifications").status_code, 200)


if __name__ == "__main__":
    unittest.main()
