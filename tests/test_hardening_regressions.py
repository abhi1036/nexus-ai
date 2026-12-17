from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from backend.api.chat import ChatRequest, MAX_CHAT_CONTENT_BYTES, MAX_CHAT_MESSAGES
from backend.users import dependencies


def test_chat_request_accepts_multimodal_json_content():
    request = ChatRequest(messages=[{
        "role": "user",
        "content": [
            {"type": "text", "text": "Describe this image."},
            {"type": "image_url", "image_url": {"url": "https://example.test/image.jpg"}},
        ],
    }])
    assert isinstance(request.messages[0]["content"], list)


def test_chat_request_rejects_more_than_maximum_messages():
    messages = [{"role": "user", "content": "hello"}] * (MAX_CHAT_MESSAGES + 1)
    with pytest.raises(ValidationError):
        ChatRequest(messages=messages)


def test_chat_request_rejects_content_over_size_limit():
    oversized_text = "x" * (MAX_CHAT_CONTENT_BYTES + 1)
    with pytest.raises(ValidationError, match="request limit"):
        ChatRequest(messages=[{"role": "user", "content": oversized_text}])


def test_authentication_database_error_returns_service_unavailable(monkeypatch):
    user_id = uuid4()
    monkeypatch.setattr(
        dependencies,
        "decode_access_token_payload",
        lambda token: {"sub": str(user_id), "jti": "test-token-id"},
    )

    def fail_revocation_lookup(db, token_id):
        raise OperationalError("SELECT", {}, RuntimeError("database offline"))

    monkeypatch.setattr(dependencies, "is_token_revoked", fail_revocation_lookup)

    class BrokenSession:
        rolled_back = False

        def rollback(self):
            self.rolled_back = True

    db = BrokenSession()
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="test-token")

    with pytest.raises(HTTPException) as error:
        dependencies.get_current_user(credentials=credentials, db=db)

    assert error.value.status_code == 503
    assert db.rolled_back is True
