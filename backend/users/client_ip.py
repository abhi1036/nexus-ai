
import ipaddress
import os

from fastapi import HTTPException, Request


def get_trusted_proxy_ips() -> set:
    """
    Read trusted proxy IP addresses from the environment.

    TRUSTED_PROXY_IPS accepts comma-separated IP addresses.
    CIDR ranges are intentionally not supported yet.
    """
    raw_value = os.getenv("TRUSTED_PROXY_IPS", "")

    trusted_ips = set()

    for value in raw_value.split(","):
        value = value.strip()

        if not value:
            continue

        try:
            trusted_ips.add(ipaddress.ip_address(value))
        except ValueError as exc:
            raise RuntimeError(
                f"Invalid IP in TRUSTED_PROXY_IPS: {value}"
            ) from exc

    return trusted_ips


def get_client_ip(request: Request) -> str:
    """
    Determine the client IP safely.

    Forwarded headers are considered only when the direct
    connection originates from a configured trusted proxy.

    Expects X-Forwarded-For to contain a single client IP.
    """
    client = request.client

    if client is None or not client.host:
        raise HTTPException(
            status_code=503,
            detail="Unable to determine request origin.",
        )

    try:
        direct_ip = ipaddress.ip_address(client.host)
    except ValueError:
        raise HTTPException(
            status_code=503,
            detail="Unable to determine request origin.",
        )

    trusted_proxies = get_trusted_proxy_ips()

    # Direct connection: ignore all forwarded headers.
    if direct_ip not in trusted_proxies:
        return str(direct_ip)

    forwarded_for = request.headers.get("X-Forwarded-For")

    if not forwarded_for:
        raise HTTPException(
            status_code=400,
            detail="Trusted proxy did not provide a client IP.",
        )

    # Accept exactly one IP. Do not guess which entry in a chain
    # represents the original client.
    if "," in forwarded_for:
        raise HTTPException(
            status_code=400,
            detail="Multiple forwarded IP addresses are not supported.",
        )

    try:
        forwarded_ip = ipaddress.ip_address(forwarded_for.strip())
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Invalid forwarded client IP.",
        )

    return str(forwarded_ip)
