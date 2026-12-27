"""The plugin: the gcp/cloud-run overlay and the connection of the project the services run in."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from action_platform.abc import ConnectionCheck, Option, Options, Plugin

from apx_gcp.cloud_run.permissions import missing
from apx_gcp.cloud_run.settings import REGION, SERVICE, SLUG
from apx_gcp.cloud_run.spec import runtime_of
from apx_gcp.shared.account.api import GoogleError, Request, request
from apx_gcp.shared.account.connect import project_option
from apx_gcp.shared.account.federation import ServiceAccount
from apx_gcp.shared.account.project import Project, ProjectUnknown

DENIED = (401, 403)


class CloudRunPlugin(Plugin):
    slug = SLUG
    name = "Google Cloud Run"
    description = (
        "Deploy a Docker image the CI pushes to Artifact Registry to Google Cloud Run"
    )
    min_core = "0.112.0"
    needs = [
        "env: AP_GCP_CLOUD_RUN_PROJECT, AP_GCP_CLOUD_RUN_REGION (the connection's options), AP_APP, AP_REPOSITORY",
        "net: *.googleapis.com; the service's *.run.app url for the health check",
    ]
    options = [
        project_option(SERVICE),
        Option(
            "region",
            "Region",
            "text",
            help="Where the command made the image repository. Change it only if you ran the command with REGION.",
            default=REGION,
        ),
    ]
    send: Request = staticmethod(request)

    @property
    def overlays(self) -> Path:
        return Path(__file__).parent / "overlays"

    def check_connection(
        self, options: Options, identity: Callable[[str], str] | None = None
    ) -> ConnectionCheck:
        value = str(options.get("project") or "").strip()

        if not value:
            return ConnectionCheck("not_configured", "no project is connected")

        try:
            project = Project.parse(value)
            account = ServiceAccount(project, SERVICE, identity, self.send)
            lacking = missing(account, runtime_of(project, account.owner))
        except ProjectUnknown as e:
            return ConnectionCheck("error", str(e))
        except GoogleError as e:
            status = "unauthorized" if e.status in DENIED else "error"

            return ConnectionCheck(status, str(e))

        facts = {"project": project.id, "service_account": account.email}

        if lacking:
            detail = (
                f"{account.email} lacks {', '.join(lacking)}: run the command again"
            )

            return ConnectionCheck("unauthorized", detail, facts)

        return ConnectionCheck("connected", f"acting as {account.email}", facts)
