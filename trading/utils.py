from __future__ import annotations

import json
import os
import smtplib
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Iterable


def _env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name, default)
    return value if value not in {"", None} else default


def _send_pushover(message: str, user_key: str) -> None:
    token = _env("PUSHOVER_TOKEN")
    user = user_key
    if not token or not user:
        return

    import http.client
    import urllib.parse

    conn = http.client.HTTPSConnection("api.pushover.net:443")
    conn.request(
        "POST",
        "/1/messages.json",
        urllib.parse.urlencode({"token": token, "user": user, "message": message}),
        {"Content-type": "application/x-www-form-urlencoded"},
    )
    conn.getresponse()


def send_pushover(message: str, users: Iterable[str] | None = None) -> None:
    if users is None:
        default_user = _env("PUSHOVER_USER")
        if default_user:
            _send_pushover(message, default_user)
        return

    for user in users:
        if user:
            _send_pushover(message, user)


def send_message(message: str, recipients: Iterable[str] | None = None) -> None:
    send_pushover(message, recipients)


def send_email(title: str, body: str, email: str, attachment_paths: Iterable[str] | None = None) -> None:
    smtp_server = _env("SMTP_SERVER")
    smtp_port = _env("SMTP_PORT")
    smtp_username = _env("SMTP_USERNAME")
    smtp_password = _env("SMTP_PASSWORD")
    sender_email = _env("SMTP_SENDER")

    if not all([smtp_server, smtp_port, smtp_username, smtp_password, sender_email]):
        return

    message = MIMEMultipart()
    message["From"] = sender_email
    message["To"] = email
    message["Subject"] = title
    message.attach(MIMEText(body, "plain"))

    for path in attachment_paths or []:
        with open(path, "rb") as handle:
            part = MIMEApplication(handle.read(), Name=Path(path).name)
        part["Content-Disposition"] = f'attachment; filename="{Path(path).name}"'
        message.attach(part)

    server = smtplib.SMTP(smtp_server, int(smtp_port))
    try:
        server.starttls()
        server.login(smtp_username, smtp_password)
        server.sendmail(sender_email, email, message.as_string())
    finally:
        server.quit()


def write_jsonl(filename: str | Path, log: str) -> None:
    filename = Path(filename)
    filename.parent.mkdir(parents=True, exist_ok=True)
    with filename.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps([log]) + "\n")
