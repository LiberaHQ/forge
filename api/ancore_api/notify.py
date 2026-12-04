"""Alerts to a person: email (when SMTP is set in .env) and/or a JSON webhook (ANCORE_ALERT_WEBHOOK_URL).
Sent from a background thread so a slow mail server never holds up a run, a request or the worker."""

from __future__ import annotations

import smtplib
import threading
from datetime import UTC, datetime
from email.message import EmailMessage

import httpx

from .settings import get_settings


def channels() -> list[str]:
    s = get_settings()
    return [n for n, on in (("email", bool(s.smtp_host and s.smtp_from)), ("webhook", bool(s.alert_webhook_url))) if on]


def _email(to: str, subject: str, text: str) -> None:
    s = get_settings()
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = s.smtp_from, to, subject
    msg.set_content(text)
    with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20) as m:
        if s.smtp_tls:
            m.starttls()
        if s.smtp_user:
            m.login(s.smtp_user, s.smtp_password)
        m.send_message(msg)


def _send(event: str, email: str, user_id: str, subject: str, text: str, extra: dict) -> None:
    s = get_settings()
    if s.smtp_host and s.smtp_from and "@" in email:
        try:
            _email(email, subject, text)
        except Exception as e:  # noqa: BLE001 - an alert must never break anything
            print(f"alert email to {email} failed: {e}")
    if s.alert_webhook_url:
        body = {
            "event": event,
            "email": email,
            "user_id": user_id,
            "subject": subject,
            "message": text,
            "time": datetime.now(UTC).isoformat(),
            **extra,
        }
        try:
            httpx.post(s.alert_webhook_url, json=body, timeout=10)
        except httpx.HTTPError as e:
            print(f"alert webhook failed: {e}")


def alert(user, event: str, subject: str, text: str, wait: bool = False, **extra) -> None:
    """event: credit_low, run_stopped_no_credit, serving_stopped_no_credit, run_refunded."""
    if user is None or not channels():
        return
    args = (event, user.email, str(user.id), subject, text, extra)
    if wait:
        _send(*args)
    else:
        threading.Thread(target=_send, args=args, daemon=True).start()
