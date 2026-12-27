"""Keyless access: the platform's OIDC token traded at Google STS for a federated one, which impersonates the service account the connect command made for one service of the organization. No key is stored and no token is ever shown."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from apx_gcp.shared.account.api import GoogleError, Record, Request, request
from apx_gcp.shared.account.project import Project
from apx_gcp.shared.account.token import claims, subject_of
from apx_gcp.shared.naming.owner import Owner

STS = "https://sts.googleapis.com/v1/token"
IAM_CREDENTIALS = "https://iamcredentials.googleapis.com/v1"
IAM_NAME = "iam.googleapis.com"
SCOPE = "https://www.googleapis.com/auth/cloud-platform"
SUBJECT_LIMIT = 127
DENIED = 403
REFUSALS = (400, 401, DENIED, 404)
Identity = Callable[[str], str]


class Refused(GoogleError):
    """Google did not take the platform's token for the service account: status 403, or 0 when nothing could be asked."""


class ServiceAccount:
    """The service account of `service` in `project`, one per platform and organization; the platform's token says which two."""

    def __init__(
        self,
        project: Project,
        service: str,
        identity: Identity | None,
        send: Request = request,
    ) -> None:
        self.project = project
        self.service = service
        self.identity = identity
        self.send = send
        self._owner: Owner | None = None
        self._token = ""

    @property
    def owner(self) -> Owner:
        if self._owner is None:
            found = claims(self._sign(self._pools))
            issuer, organization = found.get("iss"), found.get("organization")

            if not issuer or not organization:
                raise Refused(
                    0, "the platform's identity token names no issuer or organization"
                )

            self._owner = Owner.of(str(issuer), str(organization))

        return self._owner

    @property
    def email(self) -> str:
        name = self.owner.account(self.service)

        return f"{name}@{self.project.id}.iam.gserviceaccount.com"

    @property
    def provider(self) -> str:
        return f"{self._pools}/{self.owner.pool}/providers/{self.owner.provider}"

    @property
    def token(self) -> str:
        if not self._token:
            self._token = self._impersonate()

        return self._token

    def call(
        self,
        method: str,
        url: str,
        body: Record | None = None,
        query: Mapping[str, Any] | None = None,
    ) -> Record:
        """A call to a Google API as the service account."""
        return self.send(method, url, token=self.token, body=body, query=query)

    @property
    def _pools(self) -> str:
        return f"projects/{self.project.number}/locations/global/workloadIdentityPools"

    def _sign(self, resource: str) -> str:
        if self.identity is None:
            raise Refused(
                0,
                "the platform signs no identity token here, so nothing can act as "
                "the connection's service account",
            )

        return self.identity(f"https://{IAM_NAME}/{resource}")

    def _impersonate(self) -> str:
        signed = self._sign(self.provider)
        subject = subject_of(signed)

        if len(subject.encode()) > SUBJECT_LIMIT:
            raise Refused(
                0,
                f"the token's sub {subject} is over the {SUBJECT_LIMIT} bytes Google "
                "takes: shorten the organization, project or app slug",
            )

        try:
            return self._granted(self._federated(signed))
        except GoogleError as e:
            if e.status not in REFUSALS:
                raise

            raise Refused(
                DENIED,
                f"{self.email} does not trust the token's sub {subject or '(none)'}: "
                "run the connection's command in Cloud Shell from this organization, "
                f"then wait a few minutes for Google to apply it ({e})",
            ) from e

    def _federated(self, signed: str) -> str:
        answer = self.send(
            "POST",
            STS,
            form={
                "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                "audience": f"//{IAM_NAME}/{self.provider}",
                "scope": SCOPE,
                "requested_token_type": "urn:ietf:params:oauth:token-type:access_token",
                "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
                "subject_token": signed,
            },
        )

        return given(answer, "access_token", "Google STS")

    def _granted(self, federated: str) -> str:
        answer = self.send(
            "POST",
            f"{IAM_CREDENTIALS}/projects/-/serviceAccounts/{self.email}:generateAccessToken",
            token=federated,
            body={"scope": [SCOPE], "lifetime": "3600s"},
        )

        return given(answer, "accessToken", "IAM Credentials")


def given(answer: Record, key: str, who: str) -> str:
    found = answer.get(key)

    if not found:
        raise GoogleError(0, f"{who} answered without a token")

    return str(found)
