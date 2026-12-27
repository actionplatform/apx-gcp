"""Secret Manager in memory, answering only what the real API answers."""

from __future__ import annotations

from typing import Any

from fakes.google import NUMBER, error

ROOT = f"/v1/projects/{NUMBER}/secrets"
CREATED = "2026-12-27T10:11:12.123456789Z"


class FakeSecrets:
    def __init__(self, page: int = 100) -> None:
        self.page = page
        self.secrets: dict[str, list[dict[str, Any]]] = {}
        self.labels: dict[str, dict[str, str]] = {}
        self.refused: set[str] = set()

    def __call__(self, method, path, body, query) -> dict[str, Any]:
        rest = path.removeprefix(ROOT).lstrip("/")

        if not rest:
            return self._list(query) if method == "GET" else self._create(body, query)

        rest, _, verb = rest.partition(":")
        name, _, version = rest.partition("/versions")

        if verb in self.refused or method in self.refused:
            raise error(403, f"Permission denied on {name}")

        if name not in self.secrets:
            raise error(404, f"Secret [{ROOT}/{name}] not found.")

        if method == "DELETE":
            del self.secrets[name]

            return {}

        if verb == "addVersion":
            return self._add(name, body["payload"]["data"])

        if verb == "destroy":
            found = self.secrets[name][int(version[1:]) - 1]
            found.update(state="DESTROYED", data=None)

            return self._shown(name, found)

        if path.endswith("/versions"):
            rows = [v for v in reversed(self.secrets[name]) if v["state"] == "ENABLED"]

            return {"versions": [self._shown(name, v) for v in rows]}

        if version == "/latest":
            return self._latest(name, verb)

        raise AssertionError(f"unexpected {method} {path}")

    def live(self, name: str) -> list[int]:
        return [v["number"] for v in self.secrets[name] if v["state"] == "ENABLED"]

    def _create(self, body, query) -> dict[str, Any]:
        name = query["secretId"]

        if name in self.secrets:
            raise error(409, "Secret already exists.")

        assert body["replication"] == {"automatic": {}}
        self.secrets[name] = []
        self.labels[name] = body["labels"]

        return {"name": f"projects/{NUMBER}/secrets/{name}"}

    def _add(self, name: str, data: str) -> dict[str, Any]:
        found = {
            "number": len(self.secrets[name]) + 1,
            "state": "ENABLED",
            "data": data,
        }
        self.secrets[name].append(found)

        return self._shown(name, found)

    def _latest(self, name: str, verb: str) -> dict[str, Any]:
        if not self.secrets[name]:
            raise error(404, "Secret version not found.")

        found = self.secrets[name][-1]

        if verb != "access":
            return self._shown(name, found)

        if found["state"] != "ENABLED":
            raise error(400, "Secret version is in DESTROYED state.")

        return {
            "name": self._shown(name, found)["name"],
            "payload": {"data": found["data"]},
        }

    def _shown(self, name: str, version: dict[str, Any]) -> dict[str, Any]:
        return {
            "name": f"projects/{NUMBER}/secrets/{name}/versions/{version['number']}",
            "createTime": CREATED,
            "state": version["state"],
        }

    def _list(self, query) -> dict[str, Any]:
        wanted = query["filter"].removeprefix("name:")
        names = sorted(n for n in self.secrets if wanted in n)
        start = int(query.get("pageToken") or 0)
        rows = names[start : start + self.page]
        answer: dict[str, Any] = {
            "secrets": [{"name": f"projects/{NUMBER}/secrets/{n}"} for n in rows]
        }

        if start + self.page < len(names):
            answer["nextPageToken"] = str(start + self.page)

        return answer
