"""What each database is asked for: where it runs, how large it is and, for a private one, the network it answers in."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from ipaddress import IPv4Network

from action_platform.abc.plugin import Option
from action_platform.database_provider import Access, DatabaseProviderError

REGION = re.compile(r"[a-z]+-[a-z]+\d+")
TIER = re.compile(r"db-[a-z0-9]+(-[a-z0-9]+)+")
NETWORK = re.compile(
    r"(projects/(?P<project>[a-z][a-z0-9-]+)/global/networks/)?"
    r"(?P<name>[a-z]([a-z0-9-]*[a-z0-9])?)"
)
DEFAULT_REGION = "us-central1"
DEFAULT_TIER = "db-f1-micro"
DEFAULT_NETWORK = "default"
ANYWHERE = "0.0.0.0/0"

DATABASE_OPTIONS = (
    Option(
        "region",
        "Region",
        "text",
        help="Where the database is created.",
        default=DEFAULT_REGION,
    ),
    Option(
        "tier",
        "Size",
        "text",
        help="The machine type of the Enterprise edition: db-f1-micro, db-g1-small or db-custom-<vCPUs>-<memory in MB>. It can be changed later in Google Cloud.",
        default=DEFAULT_TIER,
    ),
)
PRIVATE_OPTIONS = (
    Option(
        "network",
        "VPC network",
        "text",
        help="An existing network with private services access, by its name or, from another project, projects/<project id>/global/networks/<name>.",
        default=DEFAULT_NETWORK,
    ),
)


@dataclass(frozen=True)
class DatabaseSettings:
    region: str
    tier: str
    network: str

    @classmethod
    def parse(cls, options: Mapping[str, str]) -> DatabaseSettings:
        found = {key: (value or "").strip() for key, value in options.items()}
        region = found.get("region") or DEFAULT_REGION
        tier = found.get("tier") or DEFAULT_TIER
        network = found.get("network") or DEFAULT_NETWORK

        if not REGION.fullmatch(region):
            raise DatabaseProviderError(f"{region!r} is not a Google Cloud region")

        if not TIER.fullmatch(tier):
            raise DatabaseProviderError(
                f"{tier!r} is not a machine type such as {DEFAULT_TIER}"
            )

        if not NETWORK.fullmatch(network):
            raise DatabaseProviderError(f"{network!r} is not a VPC network")

        return cls(region, tier, network)

    def network_in(self, project: str) -> str:
        """The network's resource name; one without a project is the connection's own."""
        if "/" in self.network:
            return self.network

        return f"projects/{project}/global/networks/{self.network}"

    def addresses(
        self, access: Access, project: str, sources: Sequence[str] = ()
    ) -> dict[str, object]:
        """The instance's `ipConfiguration`: TLS is required whichever way it is reached, and a public one is opened to `sources`, any address without them."""
        if access == "private":
            return {
                "sslMode": "ENCRYPTED_ONLY",
                "ipv4Enabled": False,
                "privateNetwork": self.network_in(project),
            }

        return {
            "sslMode": "ENCRYPTED_ONLY",
            "ipv4Enabled": True,
            "authorizedNetworks": [
                {"value": block} for block in blocks_of(sources) or (ANYWHERE,)
            ],
        }


def blocks_of(sources: Sequence[str]) -> tuple[str, ...]:
    """The CIDR blocks as Cloud SQL takes them, IPv4 only."""
    try:
        return tuple(str(IPv4Network(block.strip())) for block in sources)
    except ValueError as e:
        raise DatabaseProviderError(f"Cloud SQL takes IPv4 CIDR blocks: {e}") from e
