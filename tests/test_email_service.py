import json
from io import BytesIO

import pytest

from backend.users import email_service


class FakeResponse:
    def __init__(self, payload):
        self._payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def read(self):
        return self._payload


def test_brevo_sends_verification_email(monkeypatch):
    monkeypatch.setenv("BREVO_API_KEY", "test-api-key")
    monkeypatch.setenv("BREVO_SENDER_EMAIL", "verified@example.com")
    monkeypatch.setenv("BREVO_SENDER_NAME", "Nexus AI")
    monkeypatch.setenv("FRONTEND_URL", "https://nexus-ai-enr.pages.dev")

    captured = {}

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["headers"] = dict(request.header_items())
        captured["timeout"] = timeout
        captured["payload"] = json.loads(request.data.decode("utf-8"))
        return FakeResponse({"messageId": "brevo-message-id"})

    monkeypatch.setattr(email_service, "urlopen", fake_urlopen)

    result = email_service.send_verification_email(
        "recipient@example.com",
        "test-token",
    )

    assert result == "brevo-message-id"
    assert captured["url"] == "https://api.brevo.com/v3/smtp/email"
    assert captured["timeout"] == 20
    assert captured["headers"]["Api-key"] == "test-api-key"
    assert captured["payload"]["sender"]["email"] == "verified@example.com"
    assert captured["payload"]["sender"]["name"] == "Nexus AI"
    assert captured["payload"]["to"] == [{"email": "recipient@example.com"}]
    assert "test-token" in captured["payload"]["textContent"]
    assert "test-token" in captured["payload"]["htmlContent"]


def test_brevo_requires_sender_email(monkeypatch):
    monkeypatch.setenv("BREVO_API_KEY", "test-api-key")
    monkeypatch.delenv("BREVO_SENDER_EMAIL", raising=False)

    with pytest.raises(RuntimeError, match="BREVO_SENDER_EMAIL"):
        email_service.send_verification_email(
            "recipient@example.com",
            "test-token",
        )


def test_brevo_http_error_does_not_expose_api_key(monkeypatch):
    from urllib.error import HTTPError

    monkeypatch.setenv("BREVO_API_KEY", "super-secret-test-key")
    monkeypatch.setenv("BREVO_SENDER_EMAIL", "verified@example.com")

    def fake_urlopen(request, timeout):
        raise HTTPError(
            request.full_url,
            401,
            "Unauthorized",
            hdrs=None,
            fp=BytesIO(b'{"message":"unauthorized"}'),
        )

    monkeypatch.setattr(email_service, "urlopen", fake_urlopen)

    with pytest.raises(RuntimeError, match="HTTP 401") as exc_info:
        email_service.send_verification_email(
            "recipient@example.com",
            "test-token",
        )

    assert "super-secret-test-key" not in str(exc_info.value)
