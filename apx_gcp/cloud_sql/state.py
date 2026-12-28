"""How a Cloud SQL instance reads as a database: its state and the address that matches how it is reached."""

from __future__ import annotations

from action_platform.database_provider import Access, DatabaseInfo, DatabaseState

from apx_gcp.shared.account.api import Record

CREATING = "PENDING_CREATE"
DELETING = "PENDING_DELETE"
FAILED = "FAILED"
RUNNING = "RUNNABLE"
STOPPED = "NEVER"
BROKEN = {DELETING, FAILED, "SUSPENDED"}
ADDRESS = {"public": "PRIMARY", "private": "PRIVATE"}
PORT = 5432


def host_of(found: Record, access: Access) -> str:
    for address in found.get("ipAddresses") or []:
        if address.get("type") == ADDRESS[access]:
            return str(address.get("ipAddress") or "")

    return ""


def state_of(found: Record, host: str) -> tuple[DatabaseState, str]:
    """The database's state, and why when it is not ready."""
    state = str(found.get("state") or CREATING)

    if state in BROKEN:
        return "error", f"Cloud SQL says {state}"

    if state != RUNNING:
        return "pending", f"Cloud SQL says {state}"

    if (found.get("settings") or {}).get("activationPolicy") == STOPPED:
        return "error", "the instance is stopped"

    return ("ready", "") if host else ("pending", "Cloud SQL gave it no address yet")


def info_of(found: Record, access: Access) -> DatabaseInfo:
    host = host_of(found, access)
    state, detail = state_of(found, host)

    return DatabaseInfo(
        external_ref=str(found["name"]),
        state=state,
        host=host,
        port=PORT,
        tls=True,
        detail=detail,
    )
