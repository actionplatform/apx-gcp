"""The Cloud Shell command that connects a Google Cloud project to the platform for one service."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from action_platform.abc.plugin import Option

CLOUD_SHELL = "https://shell.cloud.google.com/?show=terminal"
SOURCE = "https://raw.githubusercontent.com/actionplatform/apx-gcp"
SCRIPT = Path(__file__).parents[1] / "connect" / "connect.sh"
FILE = "ap-connect.sh"


def released() -> str:
    """Where this release's connect script is on GitHub."""
    try:
        ref = f"v{version('apx-gcp')}"
    except PackageNotFoundError:
        ref = "master"

    return f"{SOURCE}/{ref}/apx_gcp/shared/connect/{SCRIPT.name}"


def connect_command(service: str) -> str:
    """What the user pastes in Cloud Shell; the platform fills in its url and the organization. The last line it prints is the value `project_option` takes."""
    return (
        f"curl -fsSL {released()} -o {FILE} && "
        f"sh {FILE} {{issuer}} {{organization}} {service}"
    )


def project_option(service: str) -> Option:
    return Option(
        "project",
        "Google Cloud project",
        "text",
        help="Paste the last line the command prints: <project id>/<project number>.",
        required=True,
        action_label="Connect Google Cloud",
        action_url=CLOUD_SHELL,
        action_copy=connect_command(service),
    )
