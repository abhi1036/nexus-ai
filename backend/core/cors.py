
import os
from urllib.parse import urlsplit


DEFAULT_CORS_ORIGINS = ("http://localhost:5173",)


def parse_cors_origins(raw_origins: str | None) -> list[str]:
    """Parse and validate a comma-separated list of frontend origins."""

    if raw_origins is None:
        return list(DEFAULT_CORS_ORIGINS)

    origins = []

    for item in raw_origins.split(","):
        origin = item.strip().rstrip("/")

        if not origin:
            continue

        if "*" in origin:
            raise ValueError(
                "Wildcard CORS origins are not permitted."
            )

        if any(character.isspace() for character in origin):
            raise ValueError("Invalid CORS origin.")

        parsed = urlsplit(origin)

        try:
            parsed.port
        except ValueError as exc:
            raise ValueError("Invalid CORS origin port.") from exc

        if (
            parsed.scheme not in ("http", "https")
            or not parsed.netloc
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "CORS origins must be exact HTTP or HTTPS origins without paths."
            )

        origins.append(f"{parsed.scheme}://{parsed.netloc}")

    if not origins:
        raise ValueError("CORS_ORIGINS must contain at least one valid origin.")

    # Remove duplicates while preserving order.
    return list(dict.fromkeys(origins))


def get_cors_origins() -> list[str]:
    """Read allowed origins from the application environment."""
    return parse_cors_origins(os.getenv("CORS_ORIGINS"))
