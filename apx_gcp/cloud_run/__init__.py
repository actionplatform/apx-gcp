"""`gcp-cloud-run`: the `gcp/cloud-run` deploy target, with its overlay and the connection form."""

from apx_gcp.cloud_run.plugin import CloudRunPlugin
from apx_gcp.cloud_run.target import CloudRunTarget

__all__ = ["CloudRunPlugin", "CloudRunTarget"]
