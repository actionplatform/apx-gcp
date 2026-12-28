"""Google Cloud SQL as a database provider: one PostgreSQL instance per app and scope, reached with the service account of the organization's own databases connection."""

from apx_gcp.cloud_sql.provider import CloudSqlProvider

__all__ = ["CloudSqlProvider"]
