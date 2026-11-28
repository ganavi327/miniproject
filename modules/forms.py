from wtforms import BooleanField, PasswordField, StringField, SubmitField
from wtforms.validators import DataRequired, EqualTo, Length, Regexp, ValidationError
from flask_wtf import FlaskForm

from .sms import normalize_indian_mobile

EMAIL_VALIDATOR = Regexp(
    r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    message="Enter a valid email address.",
)

def validate_indian_phone(_form, field):
    try:
        normalize_indian_mobile(field.data)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


class LoginForm(FlaskForm):
    email = StringField(
        "Email address",
        validators=[DataRequired(), Length(max=254), EMAIL_VALIDATOR],
    )
    password = PasswordField("Password", validators=[DataRequired(), Length(max=128)])
    submit = SubmitField("Sign in")


class RegistrationForm(FlaskForm):
    full_name = StringField(
        "Full name",
        validators=[DataRequired(), Length(min=2, max=120)],
    )
    email = StringField(
        "Email address",
        validators=[DataRequired(), Length(max=254), EMAIL_VALIDATOR],
    )
    phone = StringField(
        "Indian mobile number",
        validators=[DataRequired(), validate_indian_phone],
    )
    sms_consent = BooleanField(
        "I agree to receive booking confirmations, cancellations, and reminders by SMS."
    )
    password = PasswordField(
        "Password",
        validators=[DataRequired(), Length(min=12, max=128)],
    )
    confirm_password = PasswordField(
        "Confirm password",
        validators=[DataRequired(), EqualTo("password", message="Passwords must match.")],
    )
    submit = SubmitField("Create customer account")
