"""Outgoing email: invite links, password resets, sign-in codes. SMTP when SMTP_HOST is set, otherwise the message
goes to the server log (dev). stdlib only."""
import os
import smtplib
import sys
from email.message import EmailMessage

HOST = os.environ.get("SMTP_HOST", "")
PORT = int(os.environ.get("SMTP_PORT", 587))
USER = os.environ.get("SMTP_USER", "")
PASSWORD = os.environ.get("SMTP_PASSWORD", "")
FROM = os.environ.get("SMTP_FROM", "campus-agent <no-reply@localhost>")
SENT: list[dict] = []  # dev and tests: the last messages "sent" to the log


def send(to: str, subject: str, body: str):
    if not HOST:
        SENT[:] = SENT[-49:] + [{"to": to, "subject": subject, "body": body}]
        enc = sys.stdout.encoding or "utf-8"  # a console that can't show a name must not fail the send
        print(f"[mail] to={to} subject={subject}\n{body}\n".encode(enc, "replace").decode(enc), flush=True)
        return
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = FROM, to, subject
    msg.set_content(body)
    with smtplib.SMTP(HOST, PORT, timeout=15) as s:
        s.starttls()
        if USER:
            s.login(USER, PASSWORD)
        s.send_message(msg)


def try_send(to: str, subject: str, body: str) -> bool:
    """send() that never raises: a mail outage must not change a response (no account-existence oracle) or undo a commit."""
    try:
        send(to, subject, body)
        return True
    except Exception as e:
        print(f"[mail] failed to={ascii(to)}: {ascii(e)}", flush=True)
        return False
