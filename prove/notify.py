"""Optional completion email (set SMTP_EMAIL and SMTP_PASSWORD in .env)."""
import os
import smtplib
from email.message import EmailMessage
from pathlib import Path


def send_notification_email(recipient, paper_name, attachments=(), fast=False):
    sender, password = os.getenv("SMTP_EMAIL"), os.getenv("SMTP_PASSWORD")
    if not sender or not password:
        return False, "SMTP_EMAIL / SMTP_PASSWORD are not set in .env."
    message = EmailMessage()
    message["From"], message["To"] = sender, recipient
    message["Subject"] = f"Prove: {paper_name} is ready"
    text = "Your paper has been generated. The PDF and LaTeX source are attached."
    if fast:
        text += ("\n\nThis is the fast draft. Prove now polishes it once with the reviser, which keeps an edit only if it passes "
                 "every check. The polished version, and every earlier one, will be in the paper's Versions tab in the app.")
    message.set_content(text)
    for path in map(Path, attachments):
        if path.is_file():
            message.add_attachment(path.read_bytes(), maintype="application", subtype="octet-stream",
                                   filename=path.name)
    try:
        with smtplib.SMTP_SSL(os.getenv("SMTP_HOST", "smtp.gmail.com"), 465, timeout=60) as server:
            server.login(sender, password)
            server.send_message(message)
    except Exception as exc:
        return False, str(exc)
    return True, "Email sent."
