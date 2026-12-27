"""What one call is about, resolved once from the target's options, the context and the connection: the scope, the service, the image. Nothing here talks to Google."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from action_platform.core.context import Context
from action_platform.core.exception import DeployError
from action_platform.plugins import machine_env

from apx_gcp.cloud_run.settings import REGION, setting
from apx_gcp.shared.account.project import Project
from apx_gcp.shared.naming.owner import Owner, digest

MAX_NAME = 49
RUNTIME = "run-app"
ARTIFACT = re.compile(
    r"(?P<location>[a-z0-9-]+)-docker\.pkg\.dev/(?P<project>[^/]+)/"
    r"(?P<repository>[^/]+)/(?P<package>.+)"
)


@dataclass(frozen=True)
class Options:
    """What the app's deploy target sets: `region` where the services run, the connection's when empty, and `image` when it is not the one the overlay's workflow pushes."""

    region: str = ""
    image: str = ""
    port: int = 8000
    health: str = "/health"
    public: bool = True
    env: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Spec:
    project: Project
    owner: Owner
    app: str
    scope: str
    version: str
    region: str
    image: str
    options: Options

    @classmethod
    def of(cls, ctx: Context, options: Options, project: Project, owner: Owner) -> Spec:
        app = app_of(ctx)
        images = setting("region", ctx.env) or REGION
        repository = f"{images}-docker.pkg.dev/{project.id}/{owner.stem}"

        return cls(
            project=project,
            owner=owner,
            app=app,
            scope=ctx.stage or "dev",
            version=ctx.next_version,
            region=options.region or images,
            image=options.image or f"{repository}/{image_name(ctx, app)}",
            options=options,
        )

    @property
    def service(self) -> str:
        return service_name(self.owner, self.app, self.scope)

    @property
    def parent(self) -> str:
        return f"projects/{self.project.id}/locations/{self.region}"

    @property
    def name(self) -> str:
        return f"{self.parent}/services/{self.service}"

    @property
    def reference(self) -> str:
        return f"{self.image}:{self.version}"

    @property
    def artifact(self) -> dict[str, str] | None:
        """Location, project, repository and package when the image lives in Artifact Registry."""
        found = ARTIFACT.fullmatch(self.image)

        return found.groupdict() if found else None

    @property
    def runtime(self) -> str:
        return runtime_of(self.project, self.owner)


def runtime_of(project: Project, owner: Owner) -> str:
    """The service account the organization's apps run as; the connect command gives it no role."""
    return project.email(owner.account(RUNTIME))


def app_of(ctx: Context) -> str:
    """The app's name, from the `<org>/<project>/<app>` the platform hands a deploy."""
    value = ctx.env.get("AP_APP") or machine_env().get("AP_APP") or ""
    parts = value.strip("/").split("/")

    if len(parts) != 3 or not all(parts):
        raise DeployError(
            "the deploy names no app (AP_APP=<org>/<project>/<app>): "
            "deploy from the platform"
        )

    return parts[2]


def image_name(ctx: Context, app: str) -> str:
    """The repository's name, as the overlay's workflow names the image, else the app's."""
    url = ctx.env.get("AP_REPOSITORY") or machine_env().get("AP_REPOSITORY") or app
    name = url.rstrip("/").removesuffix(".git").rsplit("/", 1)[-1]

    return re.sub(r"[^a-z0-9._-]+", "-", name.lower())


def service_name(owner: Owner, app: str, scope: str) -> str:
    """`ap-<platform>-<organization>-<app>-<scope>-<hash>`, at most 49 characters; the hash of the app and the scope tells apart two that read the same once cut."""
    head = f"{owner.stem}-"
    tail = f"-{digest(f'{app}/{scope}')}"
    readable = re.sub(r"[^a-z0-9]+", "-", f"{app}-{scope}".lower())

    return head + readable[: MAX_NAME - len(head + tail)].strip("-") + tail
