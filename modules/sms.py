import os
import re
import time
from datetime import datetime, timezone

import requests
from flask import current_app
from twilio.base.exceptions import TwilioException
from twilio.request_validator import RequestValidator
from twilio.rest import Client

from .database import get_db


PURPOSE_TEMPLATES = {
    "event_booking_confirmation": "BOOKING",
    "concert_booking_confirmation": "BOOKING",
    "booking_cancellation": "CANCELLATION",
    "event_reminder": "REMINDER",
    "concert_reminder": "REMINDER",
    "payment_confirmation": "PAYMENT",
    "refund_confirmation": "REFUND",
}

DEFAULT_TEMPLATES = {
    "BOOKING": (
        "Preravi: Hi {customer_name}, your {item_type} booking {booking_id} "
        "for {item_name} on {booking_date} is {status}."
    ),
    "CANCELLATION": (
        "Preravi: Hi {customer_name}, your {item_type} booking {booking_id} "
        "for {item_name} on {booking_date} is {status}. {refund_status}"
    ),
    "REMINDER": (
        "Preravi reminder: Hi {customer_name}, your {item_type} {item_name} "
        "booking {booking_id} is on {booking_date}. Status: {status}."
    ),
    "PAYMENT": (
        "Preravi: payment for booking {booking_id} ({item_name}) is {status}."
    ),
    "REFUND": (
        "Preravi: refund for booking {booking_id} ({item_name}) is {status}."
    ),
}

_ACCEPTED_PROVIDER_STATES = {"accepted", "queued", "sending", "sent", "scheduled"}
_SENT_PROVIDER_STATES = {"sent", "delivered"}
_FAILED_PROVIDER_STATES = {"failed", "undelivered", "canceled"}
MAX_SMS_ATTEMPTS = 3


def normalize_indian_mobile(phone):
    if not isinstance(phone, str) or not phone.strip():
        raise ValueError("An Indian mobile number is required.")
    value = phone.strip()
    if re.search(r"[^\d\s()+-]", value):
        raise ValueError("Enter a valid Indian mobile number.")
    digits = re.sub(r"\D", "", value)
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) != 10 or digits[0] not in "6789":
        raise ValueError("Enter a valid 10-digit Indian mobile number.")
    return "+91" + digits


def _dedupe_key(purpose, related_type, related_id):
    if related_type is None or related_id is None:
        return None
    return "{}:{}:{}".format(purpose, related_type, related_id)


def _render_message(purpose, values):
    template_group = PURPOSE_TEMPLATES.get(purpose)
    if not template_group:
        raise ValueError("Unsupported SMS purpose.")
    route = os.environ.get("TWILIO_INDIA_ROUTE", "domestic").strip().lower()
    env_name = "TWILIO_SMS_TEMPLATE_{}".format(template_group)
    template = os.environ.get(env_name, "").strip()
    if route == "domestic":
        template_id = os.environ.get(
            "TWILIO_DLT_TEMPLATE_ID_{}".format(template_group), ""
        ).strip()
        entity_id = os.environ.get("TWILIO_DLT_ENTITY_ID", "").strip()
        if not template or not template_id or not entity_id:
            raise RuntimeError(
                "The approved domestic DLT template, template ID, and entity ID "
                "must be configured."
            )
    elif route == "international":
        template = template or DEFAULT_TEMPLATES[template_group]
    else:
        raise RuntimeError("TWILIO_INDIA_ROUTE must be domestic or international.")
    try:
        return template.format_map(values)
    except (KeyError, ValueError) as exc:
        raise RuntimeError("The configured SMS template has invalid placeholders.") from exc


def _twilio_sender_configuration():
    account_sid = os.environ.get("TWILIO_ACCOUNT_SID", "").strip()
    auth_token = os.environ.get("TWILIO_AUTH_TOKEN", "").strip()
    messaging_service_sid = os.environ.get("TWILIO_MESSAGING_SERVICE_SID", "").strip()
    from_number = os.environ.get("TWILIO_FROM_NUMBER", "").strip()
    route = os.environ.get("TWILIO_INDIA_ROUTE", "domestic").strip().lower()
    if not account_sid or not auth_token:
        raise RuntimeError("Twilio credentials are not configured.")
    if route == "domestic" and not messaging_service_sid:
        raise RuntimeError(
            "Domestic India SMS requires a Messaging Service configured with its "
            "DLT-registered sender ID."
        )
    if not messaging_service_sid and not from_number:
        raise RuntimeError("Configure a Twilio Messaging Service SID or sender number.")
    return account_sid, auth_token, messaging_service_sid, from_number


def _status_for_provider(provider_status):
    status = (provider_status or "").lower()
    if status == "delivered":
        return "delivered"
    if status in _ACCEPTED_PROVIDER_STATES:
        return "accepted"
    if status in _FAILED_PROVIDER_STATES:
        return "failed"
    return "pending"


def _delivery_row(delivery_id):
    with get_db() as connection:
        row = connection.execute(
            "SELECT id, status, message_sid, provider_status, error_message, "
            "attempt_count "
            "FROM sms_deliveries WHERE id=?",
            (delivery_id,),
        ).fetchone()
    return dict(row) if row else None


def _is_retryable_provider_error(error):
    status_code = getattr(error, "status", None)
    if status_code is None:
        response = getattr(error, "response", None)
        status_code = getattr(response, "status_code", None)
    return status_code == 429


def _retry_delay(error, attempt):
    headers = getattr(error, "headers", None) or {}
    retry_after = headers.get("Retry-After")
    if retry_after is not None:
        try:
            return min(max(float(retry_after), 0.1), 2.0)
        except (TypeError, ValueError):
            pass
    return 0.25 * (2 ** (attempt - 1))


def send_sms(
    *,
    user_id,
    recipient,
    consent,
    purpose,
    values,
    related_type=None,
    related_id=None,
):
    if purpose not in PURPOSE_TEMPLATES:
        raise ValueError("Unsupported SMS purpose.")

    raw_recipient = recipient.strip()[:32] if isinstance(recipient, str) else ""
    try:
        formatted_recipient = normalize_indian_mobile(recipient)
        validation_error = None
    except ValueError as exc:
        formatted_recipient = raw_recipient
        validation_error = str(exc)

    body = None
    configuration_error = None
    sender_configuration = None
    callback_url = os.environ.get("TWILIO_STATUS_CALLBACK_URL", "").strip()
    if validation_error is None and consent:
        try:
            sender_configuration = _twilio_sender_configuration()
            body = _render_message(purpose, values)
        except RuntimeError as exc:
            configuration_error = str(exc)

    dedupe_key = _dedupe_key(purpose, related_type, related_id)
    with get_db() as connection:
        if dedupe_key:
            existing = connection.execute(
                "SELECT id FROM sms_deliveries WHERE dedupe_key=?",
                (dedupe_key,),
            ).fetchone()
            if existing:
                return _delivery_row(existing["id"])
        initial_status = (
            "skipped"
            if not consent
            else "failed"
            if validation_error or configuration_error
            else "pending"
        )
        initial_error = validation_error or (
            "Customer has not opted in to transactional SMS." if not consent else configuration_error
        )
        cursor = connection.execute(
            """
            INSERT INTO sms_deliveries
                (user_id, recipient, purpose, related_type, related_id, dedupe_key,
                 status, error_message)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                formatted_recipient,
                purpose,
                related_type,
                related_id,
                dedupe_key,
                initial_status,
                initial_error,
            ),
        )
        delivery_id = cursor.lastrowid

    if validation_error or not consent or configuration_error:
        return _delivery_row(delivery_id)

    account_sid, auth_token, messaging_service_sid, from_number = sender_configuration
    if callback_url and not callback_url.lower().startswith("https://"):
        current_app.logger.warning(
            "Ignoring the non-HTTPS Twilio status callback; SMS will be sent without status updates."
        )
        callback_url = ""
    try:
        client = Client(account_sid, auth_token)
    except (TwilioException, ValueError) as exc:
        current_app.logger.warning(
            "Twilio SMS client initialization failed for delivery %s: %s",
            delivery_id,
            str(exc),
        )
        _update_delivery(
            delivery_id,
            status="failed",
            error_code=getattr(exc, "code", None),
            error_message=str(exc)[:500],
        )
        return _delivery_row(delivery_id)
    message_parameters = {
        "to": formatted_recipient,
        "body": body,
    }
    if messaging_service_sid:
        message_parameters["messaging_service_sid"] = messaging_service_sid
    else:
        message_parameters["from_"] = from_number
    if callback_url:
        message_parameters["status_callback"] = callback_url

    for attempt in range(1, MAX_SMS_ATTEMPTS + 1):
        _update_delivery(
            delivery_id,
            status="pending",
            attempt_count=attempt,
            error_code=None,
            error_message=None,
        )
        try:
            provider_message = client.messages.create(**message_parameters)
        except (TwilioException, requests.RequestException, ValueError) as exc:
            if _is_retryable_provider_error(exc) and attempt < MAX_SMS_ATTEMPTS:
                current_app.logger.warning(
                    "Twilio rate limited delivery %s; retrying attempt %s of %s.",
                    delivery_id,
                    attempt + 1,
                    MAX_SMS_ATTEMPTS,
                )
                time.sleep(_retry_delay(exc, attempt))
                continue
            current_app.logger.warning(
                "Twilio SMS request failed for delivery %s after %s attempt(s): %s",
                delivery_id,
                attempt,
                str(exc),
            )
            _update_delivery(
                delivery_id,
                status="failed",
                attempt_count=attempt,
                error_code=getattr(exc, "code", None),
                error_message=str(exc)[:500],
            )
            return _delivery_row(delivery_id)

        provider_status = getattr(provider_message, "status", None)
        _update_delivery(
            delivery_id,
            status=_status_for_provider(provider_status),
            message_sid=getattr(provider_message, "sid", None),
            provider_status=provider_status,
            attempt_count=attempt,
            sent_at=(
                datetime.now(timezone.utc).isoformat()
                if (provider_status or "").lower() in _SENT_PROVIDER_STATES
                else None
            ),
            error_message=None,
        )
        return _delivery_row(delivery_id)


def send_user_sms(
    *,
    user_id,
    email,
    purpose,
    values,
    related_type=None,
    related_id=None,
):
    try:
        with get_db() as connection:
            user = connection.execute(
                """
                SELECT id, phone, sms_consent FROM users
                WHERE role='customer' AND status='Active'
                    AND ((? IS NOT NULL AND id=?) OR lower(email)=lower(?))
                ORDER BY CASE WHEN id=? THEN 0 ELSE 1 END
                LIMIT 1
                """,
                (user_id, user_id, email, user_id),
            ).fetchone()
        if not user:
            current_app.logger.warning(
                "SMS skipped for %s record %s: no registered user was found.",
                purpose,
                related_id,
            )
            return None
        delivery = send_sms(
            user_id=user["id"],
            recipient=user["phone"],
            consent=bool(user["sms_consent"]),
            purpose=purpose,
            values=values,
            related_type=related_type,
            related_id=related_id,
        )
    except Exception:
        current_app.logger.exception(
            "SMS processing failed for %s related record %s",
            purpose,
            related_id,
        )
        return {"status": "failed", "error_message": "SMS processing failed."}
    if delivery and delivery["status"] == "failed":
        current_app.logger.warning(
            "SMS delivery %s failed: %s",
            delivery["id"],
            delivery.get("error_message"),
        )
    return delivery


def _update_delivery(
    delivery_id,
    *,
    status,
    message_sid=None,
    provider_status=None,
    error_code=None,
    error_message=None,
    sent_at=None,
    attempt_count=None,
):
    with get_db() as connection:
        connection.execute(
            """
            UPDATE sms_deliveries
            SET status=?, message_sid=COALESCE(?, message_sid),
                provider_status=COALESCE(?, provider_status),
                error_code=?, error_message=?, sent_at=COALESCE(?, sent_at),
                attempt_count=COALESCE(?, attempt_count),
                updated_at=CURRENT_TIMESTAMP
            WHERE id=?
            """,
            (
                status,
                message_sid,
                provider_status,
                error_code,
                error_message,
                sent_at,
                attempt_count,
                delivery_id,
            ),
        )


def update_delivery_from_callback(form):
    message_sid = form.get("MessageSid") or form.get("SmsSid")
    provider_status = (form.get("MessageStatus") or form.get("SmsStatus") or "").lower()
    if not message_sid or not provider_status:
        return False
    status = _status_for_provider(provider_status)
    sent_at = (
        datetime.now(timezone.utc).isoformat()
        if provider_status in _SENT_PROVIDER_STATES
        else None
    )
    with get_db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        existing = connection.execute(
            "SELECT status FROM sms_deliveries WHERE message_sid=?",
            (message_sid,),
        ).fetchone()
        if not existing:
            return False
        current_status = existing["status"]
        if (
            current_status == "delivered"
            or (current_status == "failed" and status in ("pending", "accepted"))
            or (current_status == "accepted" and status == "pending")
        ):
            return True
        cursor = connection.execute(
            """
            UPDATE sms_deliveries
            SET status=?, provider_status=?, error_code=?, error_message=?,
                sent_at=COALESCE(?, sent_at), updated_at=CURRENT_TIMESTAMP
            WHERE message_sid=?
            """,
            (
                status,
                provider_status,
                form.get("ErrorCode"),
                (form.get("ErrorMessage") or "")[:500] or None,
                sent_at,
                message_sid,
            ),
        )
    return cursor.rowcount > 0


def validate_twilio_callback(signature, parameters):
    auth_token = os.environ.get("TWILIO_AUTH_TOKEN", "").strip()
    callback_url = os.environ.get("TWILIO_STATUS_CALLBACK_URL", "").strip()
    if not auth_token or not callback_url or not signature:
        return False
    return RequestValidator(auth_token).validate(callback_url, parameters, signature)
