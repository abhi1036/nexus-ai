
import os
import smtplib
import ssl
import html
from pathlib import Path
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from urllib.parse import urlencode

from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = PROJECT_ROOT / ".env"

# Preserve environment variables supplied by the operating system.
load_dotenv(ENV_FILE, override=False)


def send_verification_email(
    recipient_email: str,
    verification_token: str,
) -> str:
    """
    Send an account verification email through Gmail SMTP.

    Returns the email Message-ID after successful delivery.
    Raises an exception if configuration or delivery fails.
    """

    smtp_host = os.getenv("SMTP_HOST", "smtp.gmail.com")
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    smtp_username = os.getenv("SMTP_USERNAME")
    smtp_password = os.getenv("SMTP_PASSWORD")
    sender_email = os.getenv("SMTP_FROM_EMAIL") or smtp_username
    sender_name = os.getenv("SMTP_FROM_NAME", "Nexus AI")

    required_settings = {
        "SMTP_USERNAME": smtp_username,
        "SMTP_PASSWORD": smtp_password,
        "SMTP_FROM_EMAIL": sender_email,
    }

    missing = [
        name for name, value in required_settings.items()
        if not value
    ]

    if missing:
        raise RuntimeError(
            f"Missing SMTP configuration: {', '.join(missing)}"
        )

    if smtp_port != 587:
        raise RuntimeError(
            "This implementation expects Gmail SMTP with STARTTLS on port 587."
        )

    frontend_url = os.getenv(
        "FRONTEND_URL",
        "http://localhost:5173",
    ).rstrip("/")

    verification_query = urlencode({
        "token": verification_token
    })

    verification_url = (
        f"{frontend_url}/verify-email?{verification_query}"
    )

    safe_url = html.escape(verification_url, quote=True)

    message = EmailMessage()
    message["Subject"] = "Verify your Nexus AI account"
    message["From"] = formataddr((sender_name, sender_email))
    message["To"] = recipient_email
    message["Message-ID"] = make_msgid()

    message.set_content(
        "Welcome to Nexus AI.\n\n"
        "Thanks for creating your account.\n"
        f"Verify your email using this link: {verification_url}\n\n"
        "This link expires in 24 hours.\n"
        "If you did not create this account, ignore this email."
    )

    message.add_alternative(
        f"""
        <div style="font-family:Arial,sans-serif;max-width:600px;
                    margin:auto;color:#292431;">
            <h2>Welcome to Nexus AI</h2>
            <p>Thanks for creating your account.</p>
            <p>Click below to verify your email address.</p>
            <a href="{safe_url}"
               style="display:inline-block;padding:12px 20px;
                      background:#7546aa;color:#ffffff;
                      text-decoration:none;border-radius:6px;">
                Verify Email
            </a>
            <p>This link expires in 24 hours.</p>
            <p>If you did not create this account, ignore this email.</p>
        </div>
        """,
        subtype="html",
    )

    context = ssl.create_default_context()

    with smtplib.SMTP(
        smtp_host,
        smtp_port,
        timeout=30,
    ) as server:
        server.ehlo()
        server.starttls(context=context)
        server.ehlo()

        server.login(smtp_username, smtp_password)

        refused_recipients = server.send_message(message)

        if refused_recipients:
            raise RuntimeError(
                "Gmail SMTP refused one or more email recipients."
            )

    return message["Message-ID"]
