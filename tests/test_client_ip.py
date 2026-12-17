
import pytest

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from backend.users.client_ip import get_client_ip


app = FastAPI()


@app.get("/client-ip")
def client_ip_endpoint(request: Request):
    return {"ip": get_client_ip(request)}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("TRUSTED_PROXY_IPS", raising=False)

    return TestClient(
        app,
        client=("127.0.0.1", 50000),
    )


def test_direct_client_ip_is_used(client):
    response = client.get("/client-ip")

    assert response.status_code == 200
    assert response.json()["ip"] == "127.0.0.1"


def test_untrusted_forwarded_header_is_ignored(client):
    response = client.get(
        "/client-ip",
        headers={"X-Forwarded-For": "198.51.100.25"},
    )

    assert response.status_code == 200
    assert response.json()["ip"] == "127.0.0.1"


def test_trusted_proxy_forwarded_ip_is_used(client, monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "127.0.0.1")

    response = client.get(
        "/client-ip",
        headers={"X-Forwarded-For": "198.51.100.25"},
    )

    assert response.status_code == 200
    assert response.json()["ip"] == "198.51.100.25"


def test_untrusted_client_cannot_use_forwarded_header(client, monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "10.0.0.10")

    response = client.get(
        "/client-ip",
        headers={"X-Forwarded-For": "198.51.100.25"},
    )

    assert response.status_code == 200
    assert response.json()["ip"] == "127.0.0.1"


def test_trusted_proxy_requires_forwarded_header(client, monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "127.0.0.1")

    response = client.get("/client-ip")

    assert response.status_code == 400


def test_invalid_forwarded_ip_is_rejected(client, monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "127.0.0.1")

    response = client.get(
        "/client-ip",
        headers={"X-Forwarded-For": "not-an-ip"},
    )

    assert response.status_code == 400


def test_multiple_forwarded_ips_are_rejected(client, monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "127.0.0.1")

    response = client.get(
        "/client-ip",
        headers={
            "X-Forwarded-For": "198.51.100.25, 203.0.113.10"
        },
    )

    assert response.status_code == 400


def test_invalid_trusted_proxy_configuration_is_rejected(
    client,
    monkeypatch,
):
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "not-an-ip")

    with pytest.raises(RuntimeError, match="Invalid IP"):
        client.get("/client-ip")

def test_invalid_trusted_proxy_configuration_fails_app_startup(
    monkeypatch,
):
    from backend.main import app as main_app

    monkeypatch.setenv("TRUSTED_PROXY_IPS", "not-an-ip")

    with pytest.raises(RuntimeError, match="Invalid IP"):
        with TestClient(main_app):
            pass