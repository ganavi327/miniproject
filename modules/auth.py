from functools import wraps

from flask import abort, jsonify, request
from flask_login import UserMixin, current_user, login_required

from .database import get_db


class User(UserMixin):
    def __init__(self, row):
        self.id = str(row["id"])
        self.full_name = row["full_name"]
        self.email = row["email"]
        self.phone = row["phone"]
        self.sms_consent = bool(row["sms_consent"])
        self.role = row["role"]
        self.status = row["status"]

    @property
    def is_active(self):
        return self.status == "Active"


def load_user(user_id):
    with get_db() as connection:
        row = connection.execute(
            "SELECT id, full_name, email, phone, sms_consent, role, status FROM users "
            "WHERE id=? AND status='Active'",
            (user_id,),
        ).fetchone()
    return User(row) if row else None


def role_required(*allowed_roles):
    def decorate(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if current_user.role not in allowed_roles:
                if request.path.startswith("/api/"):
                    return jsonify({"message": "You are not authorized for this operation."}), 403
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorate
