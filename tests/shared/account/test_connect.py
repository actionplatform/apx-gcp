from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import fakes
from fakes.google import NUMBER, OWNER, PROJECT, VALUE

from apx_gcp.cloud_run.permissions import DEPLOY
from apx_gcp.shared.account.connect import SCRIPT, connect_command
from apx_gcp.shared.naming.owner import Owner

GCLOUD = Path(fakes.__path__[0]) / "gcloud.py"
OURS = "https://platform.example.com"
OTHER = "https://other.example.com"
POOL = f"projects/{NUMBER}/locations/global/workloadIdentityPools/{OWNER.pool}"
SECRETS = f"{OWNER.account('secrets')}@{PROJECT}.iam.gserviceaccount.com"
RUN = f"{OWNER.account('run')}@{PROJECT}.iam.gserviceaccount.com"
STEM = OWNER.stem.split("-", 1)[1].replace("-", ".")


@unittest.skipIf(sys.platform == "win32", "Cloud Shell runs bash")
class ConnectScriptTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.file = self.root / "project.json"
        line = shlex.join([sys.executable, str(GCLOUD)])
        self.tool("gcloud", f'exec {line} "$@"')
        self.tool("curl", f'cp {shlex.quote(str(SCRIPT))} "$4"')
        self.given()

    def tool(self, name: str, line: str) -> None:
        script = self.root / name
        script.write_text(f"#!/bin/sh\n{line}\n")
        script.chmod(0o755)

    def given(self, **more: object) -> None:
        state = {"project": PROJECT, "number": NUMBER, **more}
        self.file.write_text(json.dumps(state))

    def change(self, **more: object) -> None:
        self.file.write_text(json.dumps({**self.state(), **more}))

    def state(self) -> dict:
        return json.loads(self.file.read_text())

    def paste(
        self,
        service: str,
        organization: str = "acme",
        issuer: str = OURS,
        **given: str,
    ):
        command = connect_command(service).replace("{issuer}", issuer)
        env = {
            **os.environ,
            "PATH": f"{self.root}{os.pathsep}{os.environ['PATH']}",
            "FAKE_PROJECT": str(self.file),
            "PAUSE": "0",
            **given,
        }
        env.pop("PROJECT_ID", None)

        return subprocess.run(
            ["bash", "-c", command.replace("{organization}", organization)],
            capture_output=True,
            text=True,
            cwd=self.root,
            env=env,
        )

    def connected(self, service: str = "secrets", **kwargs: str) -> dict:
        done = self.paste(service, **kwargs)

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip().splitlines()[-1], VALUE)

        return self.state()

    def test_the_names_are_the_ones_the_plugin_computes(self):
        state = self.connected()

        self.assertEqual(list(state["pools"]), [OWNER.pool])
        self.assertEqual(list(state["providers"]), [f"{OWNER.pool}/{OWNER.provider}"])
        self.assertEqual(list(state["accounts"]), [SECRETS])

        found = state["providers"][f"{OWNER.pool}/{OWNER.provider}"]
        self.assertEqual(found["issuer-uri"], OURS)
        self.assertEqual(
            found["attribute-condition"],
            "assertion.organization == 'acme' && !has(assertion.actor)",
        )

    def test_the_secrets_account_trusts_one_subject_and_reaches_its_own_names(self):
        state = self.connected()
        roles = f"projects/{PROJECT}/roles/ap.{STEM}.secrets"
        member = f"serviceAccount:{SECRETS}"
        condition = (
            f"title={OWNER.stem},expression=resource.name.startsWith("
            f'"projects/{NUMBER}/secrets/{OWNER.stem}-")'
        )

        self.assertEqual(
            state["bindings"],
            [
                [
                    SECRETS,
                    "roles/iam.workloadIdentityUser",
                    f"principal://iam.googleapis.com/{POOL}/subject/org:acme:platform:secrets",
                    "",
                ],
                [PROJECT, f"{roles}.index", member, "None"],
                [PROJECT, f"{roles}.values", member, condition],
            ],
        )

    def test_the_run_account_trusts_only_deploys_and_acts_only_as_the_runtime(self):
        state = self.connected("run", GITHUB_OWNER="Acme", REGION="europe-west1")
        runtime = f"{OWNER.account('run-app')}@{PROJECT}.iam.gserviceaccount.com"
        member = f"serviceAccount:{RUN}"
        pool = f"principalSet://iam.googleapis.com/{POOL}"
        role = f"projects/{PROJECT}/roles/ap.{STEM}.run.deploy"
        trusted = "roles/iam.workloadIdentityUser"
        mapping = state["providers"][f"{OWNER.pool}/{OWNER.provider}"]
        github = state["providers"][f"{OWNER.pool}/github-{OWNER.provider[4:]}"]

        self.assertEqual(
            state["bindings"],
            [
                [RUN, trusted, f"{pool}/attribute.deploy/acme", ""],
                [runtime, "roles/iam.serviceAccountUser", member, ""],
                [PROJECT, role, member, "None"],
                [OWNER.stem, "roles/artifactregistry.reader", member, ""],
                [
                    OWNER.stem,
                    "roles/artifactregistry.writer",
                    f"{pool}/attribute.images/acme",
                    "",
                ],
            ],
        )
        self.assertIn(
            "assertion.sub.startsWith('org:acme:project:') ? 'acme' : '-'",
            mapping["attribute-mapping"],
        )
        self.assertEqual(
            github["attribute-condition"],
            "assertion.repository_owner == 'Acme' && assertion.ref_type == 'tag'",
        )
        self.assertEqual(state["repositories"][OWNER.stem]["immutable-tags"], "true")
        self.assertEqual(state["repositories"][OWNER.stem]["location"], "europe-west1")

    def test_the_dns_account_writes_only_the_zones_and_types_named(self):
        self.given(zones={"acme-com": "111", "shop": "222"})
        everywhere = self.connected("dns")["bindings"]
        named = self.connected("dns", ZONES="acme-com,shop")["bindings"]
        account = f"{OWNER.account('dns')}@{PROJECT}.iam.gserviceaccount.com"
        roles = f"projects/{PROJECT}/roles/ap.{STEM}.dns"

        self.assertEqual(
            [row[:3] for row in named],
            [
                [
                    account,
                    "roles/iam.workloadIdentityUser",
                    f"principal://iam.googleapis.com/{POOL}/subject/org:acme:platform:domains",
                ],
                [PROJECT, f"{roles}.zones", f"serviceAccount:{account}"],
                [PROJECT, f"{roles}.records", f"serviceAccount:{account}"],
            ],
        )
        self.assertEqual(
            {k: v["permissions"] for k, v in self.state()["roles"].items()},
            {
                f"ap.{STEM}.dns.zones": "dns.changes.create,dns.managedZones.list,"
                "dns.resourceRecordSets.list",
                f"ap.{STEM}.dns.records": "dns.resourceRecordSets.create,"
                "dns.resourceRecordSets.delete,dns.resourceRecordSets.get,"
                "dns.resourceRecordSets.update",
            },
        )
        self.assertNotIn("managedZones", everywhere[-1][3])
        self.assertTrue(everywhere[-1][3].endswith("endsWith('/TXT'))"))
        self.assertTrue(
            named[-1][3].endswith(
                "&& (resource.name.extract('/managedZones/{zone}/') == '111'"
                " || resource.name.extract('/managedZones/{zone}/') == '222')"
            )
        )

    def test_the_sql_account_reaches_only_instances_of_its_own_name(self):
        state = self.connected("sql")
        account = f"{OWNER.account('sql')}@{PROJECT}.iam.gserviceaccount.com"
        role = f"ap.{STEM}.sql.instances"
        condition = (
            f"title={OWNER.stem},expression=resource.name.startsWith("
            f"'projects/{PROJECT}/instances/{OWNER.stem}-')"
        )

        self.assertEqual(
            state["bindings"],
            [
                [
                    account,
                    "roles/iam.workloadIdentityUser",
                    f"principal://iam.googleapis.com/{POOL}/subject/org:acme:platform:databases",
                    "",
                ],
                [
                    PROJECT,
                    f"projects/{PROJECT}/roles/{role}",
                    f"serviceAccount:{account}",
                    condition,
                ],
            ],
        )
        self.assertEqual(
            state["roles"][role]["permissions"],
            "cloudsql.backupRuns.create,cloudsql.instances.create,"
            "cloudsql.instances.delete,cloudsql.instances.get,"
            "cloudsql.instances.update",
        )

    def test_a_wider_grant_that_cannot_be_taken_back_stops_the_command(self):
        self.given(refused=["projects remove-iam-policy-binding"])
        done = self.paste("dns")

        self.assertNotEqual(done.returncode, 0)
        self.assertNotIn(NUMBER, done.stdout)

    def test_the_role_holds_what_the_plugin_asks_for(self):
        held = self.connected("run")["roles"][f"ap.{STEM}.run.deploy"]

        self.assertEqual(held["permissions"].split(","), sorted(DEPLOY))

    def test_without_an_owner_no_github_workflow_may_push(self):
        state = self.connected("run")

        self.assertEqual(list(state["providers"]), [f"{OWNER.pool}/{OWNER.provider}"])
        self.assertNotIn("artifactregistry.writer", json.dumps(state["bindings"]))

    def test_the_services_of_an_organization_share_no_account_and_no_role(self):
        self.connected("secrets")
        self.connected("dns")
        self.connected("sql")
        state = self.connected("run")
        members: dict[str, set[str]] = {}

        for _, role, member, _ in state["bindings"]:
            if role.startswith("projects/"):
                members.setdefault(role, set()).add(member)

        self.assertEqual(len(state["providers"]), 1)
        self.assertEqual(len(state["accounts"]), 5)
        self.assertTrue(all(len(found) == 1 for found in members.values()))

    def test_it_runs_again_without_changing_anything(self):
        for service in ("secrets", "run", "dns", "sql"):
            with self.subTest(service):
                self.given()
                first = self.connected(service, GITHUB_OWNER="acme")
                second = self.connected(service, GITHUB_OWNER="acme")
                first.pop("calls")
                second.pop("calls")

                self.assertEqual(first, second)

    def test_what_was_deleted_a_moment_ago_comes_back(self):
        state = self.connected()

        for kind in ("pools", "providers", "roles"):
            for row in state[kind].values():
                row["state"] = "DELETED"

        self.change(**state)
        state = self.connected()

        for kind in ("pools", "providers", "roles"):
            self.assertEqual({r["state"] for r in state[kind].values()}, {"ACTIVE"})

    def test_platforms_and_organizations_share_nothing_but_the_platforms_pool(self):
        self.connected()
        self.connected(organization="beta")
        state = self.connected(issuer=OTHER)

        self.assertEqual(len(state["pools"]), 2)
        self.assertEqual(len(state["providers"]), 3)
        self.assertEqual(len(state["accounts"]), 3)
        self.assertEqual(len(state["roles"]), 6)

        for owner in (OWNER, Owner.of(OURS, "beta"), Owner.of(OTHER, "acme")):
            account = f"{owner.account('secrets')}@{PROJECT}.iam.gserviceaccount.com"
            trusted = [row[2] for row in state["bindings"] if row[0] == account]

            self.assertEqual(len(trusted), 1)
            self.assertIn(f"/{owner.pool}/subject/org:", trusted[0])

    def test_an_account_google_does_not_know_yet_is_waited_for(self):
        self.given(slow=1)
        self.connected()

    def test_a_failed_step_prints_no_value(self):
        for refused in (
            "projects describe",
            "services enable",
            "iam workload-identity-pools create",
            "iam workload-identity-pools providers create-oidc",
            "iam service-accounts create",
            "iam roles create",
            "projects add-iam-policy-binding",
        ):
            with self.subTest(refused):
                self.given(refused=[refused])
                done = self.paste("secrets")

                self.assertNotEqual(done.returncode, 0)
                self.assertNotIn(NUMBER, done.stdout)

    def test_what_it_cannot_use_is_refused_before_any_change(self):
        for service, kwargs in (
            ("unknown", {}),
            ("secrets", {"organization": "Acme'"}),
            ("secrets", {"issuer": "http://platform.example.com"}),
            ("run", {"GITHUB_OWNER": "acme' || true"}),
            ("dns", {"ZONES": "acme') || ('"}),
        ):
            with self.subTest(service, **kwargs):
                self.given()
                quoted = {
                    k: v if k.isupper() else shlex.quote(v) for k, v in kwargs.items()
                }

                self.assertEqual(self.paste(service, **quoted).returncode, 2)
                self.assertNotIn("pools", self.state())

        self.given(project="")
        self.assertEqual(self.paste("secrets").returncode, 2)
