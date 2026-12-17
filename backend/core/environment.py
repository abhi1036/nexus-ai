import os
from pathlib import Path

from dotenv import dotenv_values


ADMIN_ONLY_ENV_VARS = {"DB_ADMIN_URL"}


def load_app_environment(env_file: Path) -> None:
    """
    Load application environment variables from .env.

    Provisioning-only credentials must never enter the API runtime.
    Existing operating-system environment variables take precedence.
    """

    # Remove provisioning credentials, even if inherited from the shell.
    for name in ADMIN_ONLY_ENV_VARS:
        os.environ.pop(name, None)

    if not env_file.is_file():
        return

    file_values = dotenv_values(env_file)

    for name, value in file_values.items():
        if name in ADMIN_ONLY_ENV_VARS or value is None:
            continue

        os.environ.setdefault(name, value)