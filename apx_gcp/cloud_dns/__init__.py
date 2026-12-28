"""Google Cloud DNS as a domain provider: the project's public zones and their records, reached with the service account of the organization's own domains connection."""

from apx_gcp.cloud_dns.provider import CloudDnsProvider

__all__ = ["CloudDnsProvider"]
