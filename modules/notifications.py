def record_simulated_notification(connection, email, phone, message):
    if email:
        connection.execute(
            """
            INSERT INTO demo_notifications (email, phone, channel, message)
            VALUES (?, ?, 'Simulated Email Notification', ?)
            """,
            (email, phone, message),
        )
