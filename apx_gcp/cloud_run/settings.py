"""The organization's connection as a deploy reads it: what the job carries (`AP_GCP_CLOUD_RUN_<KEY>`), else the environment and the plugin's options file of a machine, never the hosted platform's own environment."""

from __future__ import annotations

from collections.abc import Mapping

from action_platform.plugins import machine_env, stored_options

SLUG = "gcp-cloud-run"
SERVICE = "run"
REGION = "us-central1"


def env_name(key: str) -> str:
    return f"AP_{SLUG}_{key}".upper().replace("-", "_")


def setting(key: str, env: Mapping[str, str]) -> str:
    name = env_name(key)
    found = env.get(name) or machine_env().get(name) or stored_options(SLUG).get(key)

    return str(found or "").strip()
