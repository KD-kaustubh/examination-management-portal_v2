"""Email sending with the standard library (smtplib).

For local demos point MAIL_SERVER/MAIL_PORT at MailHog or Mailpit
(localhost:1025) and open its web inbox. With MAIL_SUPPRESS_SEND the
messages are only recorded in ``app.extensions["outbox"]`` (used by tests).
"""

import re
import smtplib
from email.message import EmailMessage
from html import unescape

from flask import current_app


def html_to_text(html):
    text = re.sub(r"<(br|/p|/tr|/h[1-6]|/li)[^>]*>", "\n", html, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\n\s*\n+", "\n\n", unescape(text))
    return text.strip()


def send_email(to, subject, html, attachments=()):
    """Send one HTML email. attachments: iterable of (filename, bytes, mime type)."""
    config = current_app.config
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = config["MAIL_DEFAULT_SENDER"]
    message["To"] = to if isinstance(to, str) else ", ".join(to)
    message.set_content(html_to_text(html))
    message.add_alternative(html, subtype="html")
    for filename, content, mime_type in attachments:
        maintype, subtype = mime_type.split("/", 1)
        message.add_attachment(content, maintype=maintype, subtype=subtype, filename=filename)

    if config["MAIL_SUPPRESS_SEND"]:
        current_app.extensions.setdefault("outbox", []).append(message)
        return message

    with smtplib.SMTP(config["MAIL_SERVER"], config["MAIL_PORT"], timeout=10) as smtp:
        if config["MAIL_USE_TLS"]:
            smtp.starttls()
        if config["MAIL_USERNAME"]:
            smtp.login(config["MAIL_USERNAME"], config["MAIL_PASSWORD"])
        smtp.send_message(message)
    return message
