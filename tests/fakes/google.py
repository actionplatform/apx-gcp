"""Google in memory: STS and IAM Credentials trust one platform token per service account; a service's own fake answers its host."""

from __future__ import annotations

import base64
import json
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from apx_gcp.shared.account.api import GoogleError
from apx_gcp.shared.naming.owner import Owner

ISSUER = "https://platform.example.com"
ORGANIZATION = "acme"
PROJECT = "acme-prod"
NUMBER = "123456789012"
VALUE = f"{PROJECT}/{NUMBER}"
OWNER = Owner.of(ISSUER, ORGANIZATION)
FEDERATED = "federated-token"
ACCESS = "access-token"
Service = Callable[[str, str, Any, dict[str, Any]], dict[str, Any]]


def signer(subject: str, issuer: str = ISSUER, organization: str = ORGANIZATION):
    """An identity that signs as the platform does, the audience readable back from the token."""

    def sign(audience: str) -> str:
        claims = {
            "iss": issuer,
            "sub": subject,
            "aud": audience,
            "organization": organization,
        }
        body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()

        return f"header.{body.rstrip('=')}.signature"

    return sign


def error(status: int, message: str) -> GoogleError:
    return GoogleError(status, message)


class FakeGoogle:
    """`send` for a `ServiceAccount`: `trusted` is the subject the account named `service` lets in."""

    def __init__(self, service: str, trusted: str, **hosts: Service) -> None:
        self.email = f"{OWNER.account(service)}@{PROJECT}.iam.gserviceaccount.com"
        self.trusted = trusted
        self.hosts = {f"{name}.googleapis.com": run for name, run in hosts.items()}
        self.calls: list[tuple[str, str]] = []
        self.audiences: list[str] = []

    def __call__(
        self, method, url, token="", body=None, form=None, query=None
    ) -> dict[str, Any]:
        parts = urlsplit(url)
        self.calls.append((method, f"{parts.netloc}{parts.path}"))

        if parts.netloc == "sts.googleapis.com":
            return self._federate(form)

        if parts.netloc == "iamcredentials.googleapis.com":
            return self._impersonate(parts.path, token)

        if token != ACCESS:
            raise error(401, "Request had invalid authentication credentials.")

        return self.hosts[parts.netloc](method, parts.path, body, query or {})

    def _federate(self, form: dict[str, str]) -> dict[str, Any]:
        body = form["subject_token"].split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        provider = (
            f"projects/{NUMBER}/locations/global/workloadIdentityPools/"
            f"{OWNER.pool}/providers/{OWNER.provider}"
        )
        self.audiences.append(claims["aud"])

        if (
            form["audience"] != f"//iam.googleapis.com/{provider}"
            or claims["aud"] != f"https://iam.googleapis.com/{provider}"
            or claims["iss"] != ISSUER
            or claims["organization"] != ORGANIZATION
        ):
            raise error(400, "invalid_grant: rejected by the attribute condition")

        return {"access_token": f"{FEDERATED}:{claims['sub']}"}

    def _impersonate(self, path: str, token: str) -> dict[str, Any]:
        account = path.rsplit("/", 1)[-1].removesuffix(":generateAccessToken")

        if account != self.email or token != f"{FEDERATED}:{self.trusted}":
            raise error(403, "Permission 'iam.serviceAccounts.getAccessToken' denied")

        return {"accessToken": ACCESS}
