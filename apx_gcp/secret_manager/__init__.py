"""Google Secret Manager as a secret backend: one secret per value, reached with the service account of the organization's own secrets connection."""

from apx_gcp.secret_manager.backend import SecretManagerBackend

__all__ = ["SecretManagerBackend"]
