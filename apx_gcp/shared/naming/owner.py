"""Who a name in Google Cloud belongs to: platform, organization, service, type. One project may be connected to several platforms and organizations, and no two of them, nor two services of one, share a service account."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

LENGTH = 8


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:LENGTH]


@dataclass(frozen=True)
class Owner:
    """`platform` is the host of the platform's url and `organization` a slug. Google takes 30 characters for a service account, so names carry the first 8 hexadecimal characters of the SHA-256 of each, as the connect command computes them."""

    platform: str
    organization: str

    @classmethod
    def of(cls, issuer: str, organization: str) -> Owner:
        host = issuer.strip().rstrip("/").removeprefix("https://").lower()

        return cls(host, organization)

    @property
    def stem(self) -> str:
        """`ap-<platform>-<organization>`: what every name of the organization starts with."""
        return f"ap-{digest(self.platform)}-{digest(self.organization)}"

    @property
    def pool(self) -> str:
        return f"action-platform-{digest(self.platform)}"

    @property
    def provider(self) -> str:
        return f"org-{digest(self.organization)}"

    def account(self, service: str) -> str:
        """The name of the service account of one service."""
        return f"{self.stem}-{service}"
