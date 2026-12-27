"""`gcloud` for the connect script: a project kept in the JSON file FAKE_PROJECT, no network. Creating what exists, or changing what does not, fails as it does on Google Cloud."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

STATE = Path(os.environ["FAKE_PROJECT"])
CHANGES = {"display-name", "description", "issuer-uri", "attribute-mapping"} | {
    "attribute-condition",
    "permissions",
    "title",
    "repository-format",
    "location",
    "immutable-tags",
}


def parse(args: list[str]) -> tuple[list[str], dict[str, str]]:
    words: list[str] = []
    flags: dict[str, str] = {}
    rest = iter(args)

    for arg in rest:
        if not arg.startswith("--"):
            words.append(arg)
        elif "=" in arg:
            name, value = arg[2:].split("=", 1)
            flags[name] = value
        elif arg in ("--quiet", "--immutable-tags", "--all"):
            flags[arg[2:]] = "true"
        else:
            flags[arg[2:]] = next(rest)

    return words, flags


def shown(found: dict, wanted: str) -> str:
    if "deleted" in wanted:
        return f"{found['name']},{'True' if found['state'] == 'DELETED' else ''}"

    return found.get("state", "ACTIVE")


def resource(state: dict, kind: str, verb: str, name: str, flags: dict) -> None:
    held = state.setdefault(kind, {})
    found = held.get(name)
    given = {k: v for k, v in flags.items() if k in CHANGES}

    if verb.startswith("create"):
        if found:
            sys.exit(f"ALREADY_EXISTS: {kind} {name}")

        held[name] = {"name": name, "state": "ACTIVE", **given}
    elif found is None:
        sys.exit(f"NOT_FOUND: {kind} {name}")
    elif verb == "describe":
        print(shown(found, flags.get("format", "")))
    elif verb == "undelete":
        found["state"] = "ACTIVE"
    elif verb.startswith("update"):
        if found["state"] == "DELETED":
            sys.exit(f"FAILED_PRECONDITION: {kind} {name} is deleted")

        found.update(given)
    else:
        sys.exit(f"unknown verb {verb}")


def bind(state: dict, target: str, flags: dict) -> None:
    held = state.setdefault("bindings", [])
    row = [target, flags["role"], flags["member"], flags.get("condition", "")]
    account = flags["member"].removeprefix("serviceAccount:")

    if state.pop("slow", 0):
        sys.exit("INVALID_ARGUMENT: the service account does not exist yet")

    if account != flags["member"] and account not in state.get("accounts", {}):
        sys.exit(f"INVALID_ARGUMENT: {account} does not exist")

    if row not in held:
        held.append(row)


def unbind(state: dict, target: str, flags: dict) -> None:
    held = state.setdefault("bindings", [])
    kept = [r for r in held if r[:3] != [target, flags["role"], flags["member"]]]

    if kept == held:
        sys.exit("Policy bindings with the specified member and role not found!")

    state["bindings"] = kept


def run(state: dict, args: list[str]) -> None:
    words, flags = parse(args)
    line = " ".join(words)

    if any(line.startswith(refused) for refused in state.get("refused", [])):
        sys.exit(f"PERMISSION_DENIED: {line}")

    match words:
        case ["config", "get-value", "project"]:
            print(state.get("project", ""))
        case ["projects", "describe", _]:
            print(state["number"])
        case ["services", "enable", *names]:
            state["apis"] = sorted({*state.get("apis", []), *names})
        case ["iam", "workload-identity-pools", "providers", verb, name]:
            pool = flags["workload-identity-pool"]
            resource(state, "providers", verb, f"{pool}/{name}", flags)
        case ["iam", "workload-identity-pools", verb, name]:
            resource(state, "pools", verb, name, flags)
        case ["iam", "service-accounts", "add-iam-policy-binding", name]:
            bind(state, name, flags)
        case ["iam", "service-accounts", verb, name]:
            email = f"{name}@{flags['project']}.iam.gserviceaccount.com"
            email = name if "@" in name else email
            resource(state, "accounts", verb, email, flags)
        case ["iam", "roles", verb, name]:
            resource(state, "roles", verb, name, flags)
        case ["projects", "add-iam-policy-binding", name]:
            bind(state, name, flags)
        case ["projects", "remove-iam-policy-binding", name]:
            unbind(state, name, flags)
        case ["dns", "managed-zones", "describe", name]:
            print(state["zones"][name])
        case ["artifacts", "repositories", "add-iam-policy-binding", name]:
            bind(state, name, flags)
        case ["artifacts", "repositories", verb, name]:
            resource(state, "repositories", verb, name, flags)
        case _:
            sys.exit(f"unknown command: {line}")


state = json.loads(STATE.read_text())
state.setdefault("calls", []).append(sys.argv[1:])

try:
    run(state, sys.argv[1:])
finally:
    STATE.write_text(json.dumps(state))
