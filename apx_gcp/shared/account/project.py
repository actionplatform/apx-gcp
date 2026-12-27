"""The Google Cloud project a connection names: the one value the connect command prints, `<project id>/<project number>`. Names carry the id, Workload Identity Federation the number."""

from __future__ import annotations

import re
from dataclasses import dataclass

from action_platform.core.exception import ActionPlatformError

VALUE = re.compile(r"(?P<id>[a-z][a-z0-9-]{4,28}[a-z0-9])/(?P<number>\d{6,20})")


class ProjectUnknown(ActionPlatformError):
    """The connection's value names no project."""


@dataclass(frozen=True)
class Project:
    id: str
    number: str

    @classmethod
    def parse(cls, value: str | None) -> Project:
        found = VALUE.fullmatch((value or "").strip())

        if found is None:
            raise ProjectUnknown(
                "the connection needs the value the connect command printed: "
                "<project id>/<project number>, such as acme-prod/123456789012"
            )

        return cls(found["id"], found["number"])

    def email(self, account: str) -> str:
        """The address of the project's service account named `account`."""
        return f"{account}@{self.id}.iam.gserviceaccount.com"
