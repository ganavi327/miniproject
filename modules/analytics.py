import numpy as np
import pandas as pd


def build_admin_analytics(connection):
    bookings = pd.read_sql_query(
        "SELECT event_type, guests, date, status, created_at FROM bookings",
        connection,
    )
    tickets = pd.read_sql_query(
        """
        SELECT concert_id, quantity, total, status, created_at
        FROM concert_tickets
        """,
        connection,
    )
    concerts = pd.read_sql_query(
        "SELECT id, title, event_date FROM concerts WHERE active=1",
        connection,
    )
    reviews = pd.read_sql_query(
        "SELECT sentiment FROM reviews",
        connection,
    )
    users = pd.read_sql_query("SELECT role, status FROM users", connection)

    active_bookings = bookings[bookings["status"] != "Cancelled"]
    active_tickets = tickets[tickets["status"] != "Cancelled"]
    event_counts = active_bookings["event_type"].value_counts()
    ticket_counts = active_tickets.groupby("concert_id")["quantity"].sum()
    concert_counts = concerts.set_index("id")["title"].map(ticket_counts).fillna(0)
    sentiment_counts = reviews["sentiment"].value_counts()
    role_counts = users[users["status"] == "Active"]["role"].value_counts()
    all_role_counts = users["role"].value_counts()
    total_events = connection.execute(
        "SELECT COUNT(*) FROM event_catalog"
    ).fetchone()[0]
    total_concerts = connection.execute(
        "SELECT COUNT(*) FROM concerts"
    ).fetchone()[0]

    booking_dates = pd.to_datetime(active_bookings["date"], errors="coerce")
    monthly_events = booking_dates.dropna().dt.to_period("M").astype(str).value_counts().sort_index()
    event_guest_count = pd.to_numeric(active_bookings["guests"], errors="coerce").fillna(0)
    ticket_revenue = pd.to_numeric(active_tickets["total"], errors="coerce").fillna(0)
    ticket_months = pd.to_datetime(active_tickets["created_at"], errors="coerce")
    monthly_revenue_frame = pd.DataFrame({
        "month": ticket_months,
        "estimated_revenue": ticket_revenue,
    }).dropna(subset=["month"])
    monthly_revenue = monthly_revenue_frame.groupby(
        monthly_revenue_frame["month"].dt.to_period("M").astype(str)
    )["estimated_revenue"].sum().sort_index()
    estimated_ticket_revenue = float(
        np.sum(ticket_revenue.to_numpy())
    )

    return {
        "total_events": int(total_events),
        "total_concerts": int(total_concerts),
        "total_customers": int(all_role_counts.get("customer", 0)),
        "total_employees": int(all_role_counts.get("employee", 0)),
        "total_bookings": int(len(bookings) + len(tickets)),
        "event_bookings": int(len(active_bookings)),
        "estimated_event_guests": int(np.sum(event_guest_count.to_numpy())),
        "concert_tickets": int(np.sum(active_tickets["quantity"].fillna(0).to_numpy())),
        "estimated_revenue": estimated_ticket_revenue,
        "reviews": int(len(reviews)),
        "positive_feedback_percent": (
            round(100 * int(sentiment_counts.get("Positive", 0)) / len(reviews))
            if len(reviews)
            else 0
        ),
        "users": {role: int(role_counts.get(role, 0)) for role in ("customer", "employee", "admin")},
        "popular_events": {
            "labels": event_counts.index.tolist(),
            "values": event_counts.astype(int).tolist(),
        },
        "concert_bookings": {
            "labels": concert_counts.index.tolist(),
            "values": concert_counts.astype(int).tolist(),
            "concert_names": concerts.set_index("id")["title"].to_dict(),
        },
        "monthly_bookings": {
            "labels": monthly_events.index.tolist(),
            "values": monthly_events.astype(int).tolist(),
        },
        "monthly_revenue": {
            "labels": monthly_revenue.index.tolist(),
            "values": monthly_revenue.round(2).tolist(),
        },
        "sentiment": {
            "labels": sentiment_counts.index.tolist(),
            "values": sentiment_counts.astype(int).tolist(),
        },
        "note": "Estimated Revenue is calculated from sample ticket records; no payment was collected.",
    }
