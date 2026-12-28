import html
import json
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from backend.core.environment import load_app_environment


PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = PROJECT_ROOT / ".env"

load_app_environment(ENV_FILE)


def _build_verification_content(verification_token: str) -> tuple[str, str]:
    """Build plain-text and HTML verification email content."""

    frontend_url = os.getenv(
        "FRONTEND_URL",
        "http://localhost:5173",
    ).rstrip("/")

    verification_query = urlencode({"token": verification_token})
    verification_url = f"{frontend_url}/verify-email?{verification_query}"
    safe_url = html.escape(verification_url, quote=True)

    text_content = (
        "Welcome to Nexus AI.\n\n"
        "Thanks for creating your account.\n"
        f"Verify your email using this link: {verification_url}\n\n"
        "This link expires in 24 hours.\n"
        "If you did not create this account, ignore this email."
    )

    html_content = f"""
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
    """

    return text_content, html_content


def _send_with_brevo(
    recipient_email: str,
    text_content: str,
    html_content: str,
) -> str:
    """Send a transactional email through Brevo's HTTPS API."""

    api_key = os.getenv("BREVO_API_KEY", "").strip()
    sender_email = os.getenv("BREVO_SENDER_EMAIL", "").strip()
    sender_name = os.getenv("BREVO_SENDER_NAME", "Nexus AI").strip()

    if not api_key:
        raise RuntimeError("BREVO_API_KEY is missing.")

    if not sender_email:
        raise RuntimeError("BREVO_SENDER_EMAIL is missing.")

    payload = {
        "sender": {
            "name": sender_name or "Nexus AI",
            "email": sender_email,
        },
        "to": [{"email": recipient_email}],
        "subject": "Verify your Nexus AI account",
        "textContent": text_content,
        "htmlContent": html_content,
    }

    request = Request(
        "https://api.brevo.com/v3/smtp/email",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "accept": "application/json",
            "api-key": api_key,
            "content-type": "application/json",
        },
        method="POST",
    )

    try:
        with urlopen(request, timeout=20) as response:
            response_data = json.loads(
                response.read().decode("utf-8")
            )
    except HTTPError as exc:
        # Do not include request headers or credentials in raised errors.
        raise RuntimeError(
            f"Brevo email request failed with HTTP {exc.code}."
        ) from exc
    except URLError as exc:
        raise RuntimeError(
            "Unable to reach the Brevo email API."
        ) from exc
    except (TimeoutError, OSError) as exc:
        raise RuntimeError(
            "Brevo email request could not be completed."
        ) from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(
            "Brevo returned an invalid email API response."
        ) from exc

    message_id = response_data.get("messageId")
    if not message_id:
        raise RuntimeError(
            "Brevo accepted no message ID for the email request."
        )

    return message_id


def _send_with_smtp(
    recipient_email: str,
    text_content: str,
    html_content: str,
) -> str:
    """Legacy SMTP delivery path retained for local development."""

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
            "This implementation expects SMTP with STARTTLS on port 587."
        )

    message = EmailMessage()
    message["Subject"] = "Verify your Nexus AI account"
    message["From"] = formataddr((sender_name, sender_email))
    message["To"] = recipient_email
    message["Message-ID"] = make_msgid()
    message.set_content(text_content)
    message.add_alternative(html_content, subtype="html")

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
                "SMTP refused one or more email recipients."
            )

    return message["Message-ID"]


def send_verification_email(
    recipient_email: str,
    verification_token: str,
) -> str:
    """
    Send an account verification email.

    Brevo's HTTPS API is used when BREVO_API_KEY is configured.
    Otherwise, the legacy SMTP implementation is used.

    Returns the provider's message ID after successful delivery.
    Raises an exception if configuration or delivery fails.
    """

    text_content, html_content = _build_verification_content(
        verification_token
    )

    if os.getenv("BREVO_API_KEY", "").strip():
        return _send_with_brevo(
            recipient_email,
            text_content,
            html_content,
        )

    return _send_with_smtp(
        recipient_email,
        text_content,
        html_content,
    )
