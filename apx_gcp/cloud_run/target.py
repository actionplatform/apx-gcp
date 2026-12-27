"""The `gcp/cloud-run` deploy target: the CI pushes `<image>:<version>` to Artifact Registry, the platform points the scope's Cloud Run service at that tag and sends every request to the new revision. It acts as the service account the connect command made for the organization's deploys, without a key."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from action_platform.abc import DeployTarget
from action_platform.core.context import Check, Context, DeployResult, Diagnosis
from action_platform.core.exception import DeployError
from action_platform.runtime.logging import emit, logger

from apx_gcp.cloud_run.checks import (
    credentials_check,
    image_check,
    permissions_check,
    service_check,
)
from apx_gcp.cloud_run.health import problem_at
from apx_gcp.cloud_run.records import (
    desired,
    image_of,
    message_of,
    serving,
    state_of,
    tag_of,
)
from apx_gcp.cloud_run.services import Services
from apx_gcp.cloud_run.settings import SERVICE, setting
from apx_gcp.cloud_run.spec import Options, Spec
from apx_gcp.cloud_run.traffic import Traffic
from apx_gcp.shared.account.api import GoogleError, Record, Request, request
from apx_gcp.shared.account.federation import Refused, ServiceAccount
from apx_gcp.shared.account.project import Project, ProjectUnknown

CONFIGURE = "connect the organization's project to Google Cloud Run"


@dataclass(frozen=True)
class Scope:
    """One scope of an app, and what acts on it."""

    spec: Spec
    account: ServiceAccount
    services: Services


def signer(ctx: Context) -> Callable[[str], str]:
    def sign(audience: str) -> str:
        token = ctx.identity_token(audience)

        if not token:
            raise Refused(
                0, "nothing signs an identity token here: deploy from the platform"
            )

        return token

    return sign


class CloudRunTarget(DeployTarget):
    name = "gcp/cloud-run"
    pause: float = 5

    def __init__(
        self,
        region: str | None = None,
        image: str | None = None,
        port: int = 8000,
        health: str = "/health",
        public: bool = True,
        env: dict[str, str] | None = None,
        send: Request = request,
        problem: Callable[[str], str | None] = problem_at,
        **_: object,
    ) -> None:
        self.options = Options(
            region=region or "",
            image=image or "",
            port=int(port),
            health=f"/{health.lstrip('/')}" if health else "",
            public=bool(public),
            env={str(k): str(v) for k, v in (env or {}).items()},
        )
        self.send = send
        self.problem = problem
        self._workload: dict[str, str] = {}
        self._last: Context | None = None

    def environment(self, ctx: Context, variables: dict[str, str]) -> None:
        """Set on the revision the next deploy makes, over the target's own `env`; kept in memory, never logged."""
        self._workload = dict(variables)

    def account(self, ctx: Context) -> ServiceAccount:
        project = Project.parse(setting("project", ctx.env))

        return ServiceAccount(project, SERVICE, signer(ctx), self.send)

    def scope(self, ctx: Context, account: ServiceAccount | None = None) -> Scope:
        self._last = ctx
        account = account or self.account(ctx)
        spec = Spec.of(ctx, self.options, account.project, account.owner)

        return Scope(spec, account, Services(account, self.pause))

    def preflight(self, ctx: Context) -> None:
        """Raises on what stops every action; the image and the service are the deploy's own business, since a rollback and a removal need neither."""
        checks, _ = self._access(ctx)
        blocking = [c for c in checks if c.blocking]

        if blocking:
            raise DeployError("; ".join(f"{c.id}: {c.detail}" for c in blocking))

    def readiness(self, ctx: Context) -> list[Check]:
        checks, found = self._access(ctx)

        if found is None:
            return checks

        return [
            *checks,
            image_check(found.account, found.spec),
            service_check(found.services, found.spec),
        ]

    def deploy(self, ctx: Context) -> DeployResult:
        variables, self._workload = self._workload, {}
        found = self.scope(ctx)
        spec = found.spec
        image = image_check(found.account, spec)

        if image.blocking:
            raise DeployError(f"{image.detail}: {image.fix}")

        emit(f"{self.name}: {spec.reference} on {spec.service} ({spec.parent})")
        url, problem = self._ship(found, variables)

        if problem:
            emit(f"{self.name}: {problem}")

            return DeployResult(
                ok=False,
                target=self.name,
                version=spec.version,
                url=url,
                error=f"cloud run: {problem.splitlines()[0]}",
            )

        logger.info("%s: deployed %s to %s", self.name, spec.version, spec.scope)

        return DeployResult(ok=True, target=self.name, version=spec.version, url=url)

    def switch_traffic(self, ctx: Context, weight: int) -> None:
        """`weight` percent to the newest ready revision, the rest to the one that served before it."""
        found = self.scope(ctx)
        latest = Traffic(found.services, found.spec).split(weight)
        emit(f"{self.name}: {weight}% of {found.spec.service} to {latest}")

    def rollback(self, ctx: Context, to_version: str | None = None) -> None:
        found = self.scope(ctx)
        revision = Traffic(found.services, found.spec).back(to_version)
        emit(f"{self.name}: {found.spec.service} serves {revision} again")

    def diagnose(self, ctx: Context) -> Diagnosis:
        try:
            found = self.scope(ctx)
            service = found.services.get(found.spec)
            revision, image = self._serving(found, service)
        except ProjectUnknown as e:
            return self._unwell("unconfigured", error=str(e))
        except GoogleError as e:
            return self._unwell("unreachable", error=str(e))

        if service is None:
            return self._unwell("missing", service=found.spec.service)

        state = state_of(service)

        return Diagnosis(
            ok=state == "ready",
            target=self.name,
            status=state,
            version=tag_of(image),
            url=service.get("uri"),
            details={
                "service": found.spec.service,
                "location": found.spec.parent,
                "revision": revision,
                "image": image,
                "message": message_of(service),
            },
        )

    def delete(self, ctx: Context) -> None:
        found = self.scope(ctx)
        problem = found.services.delete(found.spec)

        if problem:
            raise DeployError(f"deleting {found.spec.service}: {problem}")

    def verify(self, version: str, stage: str | None = None) -> bool:
        found = self.scope(self._context(stage))
        _, image = self._serving(found, found.services.get(found.spec))

        return tag_of(image) == version

    def url(self, version: str, stage: str | None = None) -> str | None:
        try:
            found = self.scope(self._context(stage))
            service = found.services.get(found.spec)
        except (DeployError, GoogleError, ProjectUnknown):
            return None

        return service.get("uri") if service else None

    def _access(self, ctx: Context) -> tuple[list[Check], Scope | None]:
        """The checks of the connection, and the scope once it may be reached."""
        try:
            account = self.account(ctx)
        except ProjectUnknown as e:
            return [Check("gcp.settings", False, str(e), fix=CONFIGURE)], None

        credentials = credentials_check(account)

        if not credentials.ok:
            return [credentials], None

        found = self.scope(ctx, account)

        return [credentials, permissions_check(account, found.spec)], found

    def _ship(
        self, found: Scope, variables: dict[str, str]
    ) -> tuple[str | None, str | None]:
        """The service's url, and what went wrong if anything did."""
        spec = found.spec

        try:
            before = serving(found.services.get(spec))
            problem = found.services.apply(spec, desired(spec, variables))
            url = (found.services.get(spec) or {}).get("uri")
        except GoogleError as e:
            return None, str(e)

        if not problem and url and spec.options.public and spec.options.health:
            problem = self.problem(url.rstrip("/") + spec.options.health)

            if problem and before:
                problem = f"{problem}; {self._restore(found, before)}"

        return url, problem

    def _restore(self, found: Scope, shares: list[tuple[str, int]]) -> str:
        """Sends the requests back to what served before the deploy, and says how that went."""
        try:
            Traffic(found.services, found.spec).share(shares)
        except (DeployError, GoogleError) as e:
            return f"the revision before it was not restored: {e}"

        return f"{shares[0][0]} serves again"

    def _serving(self, found: Scope, service: Record | None) -> tuple[str, str]:
        """The revision with the largest share of requests, and its image."""
        shares = serving(service)

        if not shares:
            return "", ""

        name = shares[0][0]

        return name, image_of(found.services.revision(found.spec, name))

    def _unwell(self, status: str, **details: str) -> Diagnosis:
        return Diagnosis(ok=False, target=self.name, status=status, details=details)

    def _context(self, stage: str | None) -> Context:
        """`verify` and `url` come without a context: the last one this target saw, on the stage asked for."""
        base = self._last or Context(repo_root=Path.cwd())

        return replace(base, stage=stage or base.stage or "dev")
