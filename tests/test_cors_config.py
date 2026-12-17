import pytest

from backend.core.cors import (
    DEFAULT_CORS_ORIGINS,
    get_cors_origins,
    parse_cors_origins,
)


def test_cors_uses_localhost_default():
    assert parse_cors_origins(None) == list(DEFAULT_CORS_ORIGINS)


def test_cors_parses_multiple_origins():
    origins = parse_cors_origins(
        "http://localhost:5173, https://app.example.com"
    )

    assert origins == [
        "http://localhost:5173",
        "https://app.example.com",
    ]


def test_cors_removes_duplicates():
    origins = parse_cors_origins(
        "https://app.example.com,https://app.example.com"
    )

    assert origins == ["https://app.example.com"]


def test_cors_accepts_trailing_slash():
    origins = parse_cors_origins("https://app.example.com/")

    assert origins == ["https://app.example.com"]


def test_cors_rejects_wildcard():
    with pytest.raises(ValueError, match="Wildcard"):
        parse_cors_origins("*")


def test_cors_rejects_paths():
    with pytest.raises(ValueError, match="exact HTTP or HTTPS"):
        parse_cors_origins("https://app.example.com/dashboard")


def test_cors_rejects_unsupported_scheme():
    with pytest.raises(ValueError, match="exact HTTP or HTTPS"):
        parse_cors_origins("ftp://app.example.com")


def test_cors_rejects_invalid_port():
    with pytest.raises(ValueError, match="port"):
        parse_cors_origins("https://app.example.com:99999")


def test_cors_rejects_empty_configuration():
    with pytest.raises(ValueError, match="at least one"):
        parse_cors_origins(" , ")


def test_get_cors_origins_reads_environment(monkeypatch):
    monkeypatch.setenv(
        "CORS_ORIGINS",
        "https://app.example.com,https://admin.example.com",
    )

    assert get_cors_origins() == [
        "https://app.example.com",
        "https://admin.example.com",
    ]


def test_cors_preflight_allows_configured_origin(client):
    origin = get_cors_origins()[0]

    response = client.options(
        "/api/chat",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert response.headers["access-control-allow-credentials"] == "true"


def test_cors_preflight_rejects_unconfigured_origin(client):
    origin = "https://cors-test-disallowed.invalid"
    assert origin not in get_cors_origins()

    response = client.options(
        "/api/chat",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_cors_exposes_retry_after_header(client):
    origin = get_cors_origins()[0]

    response = client.get(
        "/openapi.json",
        headers={"Origin": origin},
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin

    exposed_headers = response.headers.get(
        "access-control-expose-headers", ""
    )

    assert "retry-after" in {
        header.strip().lower()
        for header in exposed_headers.split(",")
    }