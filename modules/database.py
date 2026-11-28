from contextlib import contextmanager
import sqlite3

from flask import current_app, has_app_context


@contextmanager
def get_db(database_path=None):
    if database_path is None:
        if not has_app_context():
            raise RuntimeError("Database access requires an app context or an explicit path.")
        database_path = current_app.config["DATABASE_PATH"]
    connection = sqlite3.connect(database_path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _ensure_column(connection, table, column, declaration):
    columns = {
        row["name"] for row in connection.execute(f"PRAGMA table_info({table})")
    }
    if column not in columns:
        connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")


def _ensure_sms_delivery_status_values(connection):
    schema = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='sms_deliveries'"
    ).fetchone()
    if (
        schema
        and "'accepted'" in (schema["sql"] or "").lower()
        and "'delivered'" in (schema["sql"] or "").lower()
    ):
        return
    connection.execute(
        """
        CREATE TABLE sms_deliveries_migrated (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER REFERENCES users(id),
            recipient TEXT NOT NULL,
            purpose TEXT NOT NULL,
            related_type TEXT,
            related_id INTEGER,
            dedupe_key TEXT UNIQUE,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending', 'accepted', 'delivered', 'failed', 'skipped')),
            attempt_count INTEGER NOT NULL DEFAULT 0,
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
        INSERT INTO sms_deliveries_migrated
            (id, user_id, recipient, purpose, related_type, related_id, dedupe_key,
             status, attempt_count, message_sid, provider_status, error_code,
             error_message, created_at, updated_at, sent_at)
        SELECT id, user_id, recipient, purpose, related_type, related_id, dedupe_key,
            CASE WHEN status='sent' THEN 'accepted' ELSE status END,
            attempt_count, message_sid, provider_status, error_code, error_message,
            created_at, updated_at, sent_at
        FROM sms_deliveries
        """
    )
    connection.execute("DROP TABLE sms_deliveries")
    connection.execute(
        "ALTER TABLE sms_deliveries_migrated RENAME TO sms_deliveries"
    )


def init_db(event_catalog, concert_seed, artist_popularity, vendor_seed=()):
    with get_db() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS bookings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                phone TEXT NOT NULL,
                email TEXT,
                event_type TEXT NOT NULL,
                venue_option TEXT NOT NULL,
                location TEXT,
                guests INTEGER,
                date TEXT,
                status TEXT NOT NULL DEFAULT 'Pending'
            );
            CREATE TABLE IF NOT EXISTS contact_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL,
                phone TEXT,
                message TEXT NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS guests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_name TEXT NOT NULL,
                name TEXT NOT NULL,
                email TEXT,
                phone TEXT,
                rsvp TEXT NOT NULL DEFAULT 'Pending'
            );
            CREATE TABLE IF NOT EXISTS checklists (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_name TEXT NOT NULL,
                task TEXT NOT NULL,
                done INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS event_catalog (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                description TEXT NOT NULL,
                image_path TEXT NOT NULL DEFAULT '',
                active INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                phone TEXT NOT NULL,
                sms_consent INTEGER NOT NULL DEFAULT 0,
                password_hash TEXT,
                role TEXT NOT NULL CHECK(role IN ('customer', 'employee', 'admin')),
                status TEXT NOT NULL DEFAULT 'Active',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS user_event_menus (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id),
                event_name TEXT NOT NULL,
                items TEXT NOT NULL,
                UNIQUE(user_id, event_name)
            );
            CREATE TABLE IF NOT EXISTS artists (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                genre TEXT NOT NULL DEFAULT '',
                bio TEXT NOT NULL DEFAULT '',
                popularity INTEGER NOT NULL DEFAULT 50,
                image_path TEXT NOT NULL DEFAULT '',
                active INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS concerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                artist TEXT NOT NULL,
                genre TEXT NOT NULL,
                venue TEXT NOT NULL,
                city TEXT NOT NULL,
                event_date TEXT NOT NULL,
                capacity INTEGER NOT NULL,
                base_price REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS concert_tickets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                concert_id INTEGER NOT NULL REFERENCES concerts(id),
                customer_name TEXT NOT NULL,
                email TEXT NOT NULL,
                category TEXT NOT NULL,
                seat_numbers TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                total REAL NOT NULL,
                ticket_code TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL DEFAULT 'Confirmed (demo)',
                checked_in INTEGER NOT NULL DEFAULT 0,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS waitlist (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                concert_id INTEGER NOT NULL REFERENCES concerts(id),
                customer_name TEXT NOT NULL,
                email TEXT NOT NULL,
                phone TEXT,
                notified INTEGER NOT NULL DEFAULT 0,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                module TEXT NOT NULL,
                subject TEXT NOT NULL,
                rating INTEGER NOT NULL,
                comment TEXT NOT NULL,
                sentiment TEXT NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS event_menus (
                event_name TEXT PRIMARY KEY,
                items TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS demo_notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT,
                phone TEXT,
                channel TEXT NOT NULL,
                message TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'Simulated Notifications - not sent',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS sms_deliveries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER REFERENCES users(id),
                recipient TEXT NOT NULL,
                purpose TEXT NOT NULL,
                related_type TEXT,
                related_id INTEGER,
                dedupe_key TEXT UNIQUE,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending', 'accepted', 'delivered', 'failed', 'skipped')),
                attempt_count INTEGER NOT NULL DEFAULT 0,
                message_sid TEXT UNIQUE,
                provider_status TEXT,
                error_code TEXT,
                error_message TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                sent_at DATETIME
            );
            CREATE TABLE IF NOT EXISTS vendors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                category TEXT NOT NULL,
                phone TEXT NOT NULL DEFAULT '',
                email TEXT NOT NULL DEFAULT '',
                service_area TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                rating REAL NOT NULL DEFAULT 0,
                estimated_price REAL NOT NULL DEFAULT 0,
                active INTEGER NOT NULL DEFAULT 1,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(name, category)
            );
            CREATE TABLE IF NOT EXISTS event_expenses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_name TEXT NOT NULL,
                category TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                amount REAL NOT NULL CHECK(amount >= 0),
                spent_on TEXT NOT NULL,
                vendor_id INTEGER REFERENCES vendors(id) ON DELETE SET NULL,
                created_by INTEGER REFERENCES users(id),
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS customer_wishlist (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                item_type TEXT NOT NULL CHECK(item_type IN ('event', 'concert')),
                item_id INTEGER NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(user_id, item_type, item_id)
            );
            CREATE TABLE IF NOT EXISTS employee_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                employee_id INTEGER NOT NULL REFERENCES users(id),
                booking_id INTEGER REFERENCES bookings(id) ON DELETE SET NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                due_date TEXT,
                status TEXT NOT NULL DEFAULT 'Pending'
                    CHECK(status IN ('Pending', 'In Progress', 'Completed')),
                assigned_by INTEGER REFERENCES users(id),
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS event_updates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_name TEXT NOT NULL,
                update_text TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'On Track',
                created_by INTEGER REFERENCES users(id),
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            """
        )

        _ensure_column(connection, "bookings", "created_at", "DATETIME")
        _ensure_column(
            connection,
            "bookings",
            "user_id",
            "INTEGER REFERENCES users(id)",
        )
        _ensure_column(connection, "guests", "user_id", "INTEGER REFERENCES users(id)")
        _ensure_column(connection, "checklists", "user_id", "INTEGER REFERENCES users(id)")
        _ensure_column(
            connection,
            "concert_tickets",
            "user_id",
            "INTEGER REFERENCES users(id)",
        )
        _ensure_column(connection, "waitlist", "user_id", "INTEGER REFERENCES users(id)")
        _ensure_column(connection, "reviews", "user_id", "INTEGER REFERENCES users(id)")
        _ensure_column(connection, "reviews", "status", "TEXT NOT NULL DEFAULT 'Open'")
        _ensure_column(connection, "reviews", "staff_note", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(connection, "users", "password_hash", "TEXT")
        _ensure_column(
            connection,
            "users",
            "sms_consent",
            "INTEGER NOT NULL DEFAULT 0",
        )
        _ensure_column(
            connection,
            "sms_deliveries",
            "attempt_count",
            "INTEGER NOT NULL DEFAULT 0",
        )
        _ensure_sms_delivery_status_values(connection)
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_sms_deliveries_created_at
            ON sms_deliveries(created_at DESC)
            """
        )
        connection.execute(
            "UPDATE bookings SET created_at=CURRENT_TIMESTAMP WHERE created_at IS NULL"
        )
        for table in ("bookings", "concert_tickets", "waitlist", "guests"):
            connection.execute(
                f"""
                UPDATE {table}
                SET user_id=(
                    SELECT users.id FROM users
                    WHERE lower(users.email)=lower({table}.email)
                )
                WHERE user_id IS NULL AND email IS NOT NULL
                """
            )
        _ensure_column(connection, "concerts", "artist_id", "INTEGER")
        _ensure_column(connection, "concerts", "event_time", "TEXT NOT NULL DEFAULT '19:00'")
        _ensure_column(connection, "concerts", "description", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(connection, "concerts", "active", "INTEGER NOT NULL DEFAULT 1")
        _ensure_column(
            connection,
            "concert_tickets",
            "payment_status",
            "TEXT NOT NULL DEFAULT 'Simulated Payment - no payment collected'",
        )
        _ensure_column(
            connection,
            "concert_tickets",
            "checked_in_by",
            "INTEGER REFERENCES users(id)",
        )
        _ensure_column(connection, "concert_tickets", "checked_in_at", "DATETIME")
        connection.execute(
            """
            UPDATE concert_tickets
            SET payment_status='Simulated Payment - no payment collected'
            WHERE payment_status='Simulated - not paid'
            """
        )
        connection.execute(
            """
            UPDATE demo_notifications
            SET status='Simulated Notifications - not sent'
            WHERE status='Demo only - not sent'
            """
        )

        for name, description in event_catalog.items():
            connection.execute(
                """
                INSERT INTO event_catalog (name, description, image_path)
                VALUES (?, ?, ?)
                ON CONFLICT(name) DO NOTHING
                """,
                (name, description, "/static/images/themes/traditional.svg"),
            )
        for vendor in vendor_seed:
            connection.execute(
                """
                INSERT INTO vendors
                    (name, category, service_area, notes, rating, estimated_price)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(name, category) DO NOTHING
                """,
                (
                    vendor["name"],
                    vendor["type"],
                    ", ".join(vendor.get("tags", [])),
                    "Seeded planner suggestion; verify availability and pricing.",
                    vendor["rating"],
                    vendor["price"],
                ),
            )
        for concert in concert_seed:
            title, artist, genre, venue, city, event_date, capacity, base_price = concert
            connection.execute(
                """
                INSERT INTO artists (name, genre, bio, popularity, image_path)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(name) DO NOTHING
                """,
                (
                    artist,
                    genre,
                    f"{artist} is a featured {genre} performer in the Preravi demo catalogue.",
                    artist_popularity.get(artist, 60),
                    "/static/images/themes/modern.svg",
                ),
            )
            artist_row = connection.execute(
                "SELECT id FROM artists WHERE name=?", (artist,)
            ).fetchone()
            connection.execute(
                """
                INSERT INTO concerts
                    (title, artist, genre, venue, city, event_date, capacity,
                     base_price, artist_id, event_time, description)
                SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?, '19:00', ?
                WHERE NOT EXISTS (SELECT 1 FROM concerts WHERE title=?)
                """,
                (
                    title,
                    artist,
                    genre,
                    venue,
                    city,
                    event_date,
                    capacity,
                    base_price,
                    artist_row["id"],
                    f"{title}, a {genre} concert featuring {artist}.",
                    title,
                ),
            )
        connection.execute(
            """
            UPDATE concerts
            SET artist_id=(SELECT id FROM artists WHERE artists.name=concerts.artist)
            WHERE artist_id IS NULL
            """
        )
        for task in (
            "Confirm venue and event date",
            "Finalize decoration and theme",
            "Confirm catering and menu",
            "Send invitations and track RSVPs",
            "Confirm vendors and event timeline",
        ):
            connection.execute(
                "INSERT INTO checklists (event_name, task) "
                "SELECT 'My Event', ? WHERE NOT EXISTS "
                "(SELECT 1 FROM checklists WHERE event_name='My Event' AND task=?)",
                (task, task),
            )
