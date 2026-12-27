from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

import httpx
from action_platform.core.context import Context
from action_platform.core.exception import DeployError
from action_platform.core.release.workload import conforms
from fakes.google import (
    ACCESS,
    FEDERATED,
    ORGANIZATION,
    OWNER,
    PROJECT,
    VALUE,
    FakeGoogle,
    error,
    signer,
)
from fakes.run import BROKEN, FakeRun

from apx_gcp.cloud_run import CloudRunTarget, health
from apx_gcp.cloud_run.spec import service_name

SUBJECT = "org:acme:project:shop:app:orders"
PARENT = f"projects/{PROJECT}/locations/us-central1/services"
SERVICE = f"{PARENT}/{service_name(OWNER, 'orders', 'dev')}"
IMAGE = f"us-central1-docker.pkg.dev/{PROJECT}/{OWNER.stem}/orders-api"
ENV = {
    "AP_APP": "acme/shop/orders",
    "AP_REPOSITORY": "https://github.com/acme/Orders-API.git",
    "AP_GCP_CLOUD_RUN_PROJECT": VALUE,
}


class Case(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            mock.patch("apx_gcp.cloud_run.settings.stored_options", return_value={})
        )
        self.asked: list[str] = []

    def target(self, run: FakeRun, answer: str | None = None, **options):
        def problem(url: str) -> str | None:
            self.asked.append(url)

            return answer

        google = FakeGoogle("run", SUBJECT, **run.hosts)
        target = CloudRunTarget(send=google, problem=problem, **options)
        target.pause = 0

        return target

    def ctx(self, version: str = "1.0.0", stage: str = "dev", **more) -> Context:
        given = {"env": dict(ENV), "identity": signer(SUBJECT), **more}

        return Context(Path("."), stage=stage, next_version=version, **given)


class DeployTest(Case):
    def test_the_scopes_service_runs_the_releases_image_as_the_runtime_account(self):
        run = FakeRun()
        result = self.target(run).deploy(self.ctx())

        self.assertTrue(result.ok, result.error)
        self.assertEqual(self.asked, [f"{result.url}/health"])
        service = run.services[SERVICE]
        [container] = service["template"]["containers"]

        self.assertEqual(container["image"], f"{IMAGE}:1.0.0")
        self.assertEqual(container["ports"], [{"containerPort": 8000}])
        self.assertTrue(service["invokerIamDisabled"])
        self.assertEqual(service["labels"]["ap-organization"], ORGANIZATION)
        self.assertEqual(
            service["template"]["serviceAccount"],
            f"{OWNER.account('run-app')}@{PROJECT}.iam.gserviceaccount.com",
        )

    def test_the_workload_environment_reaches_the_next_revision_only(self):
        run = FakeRun()
        target = self.target(run, env={"LOG_LEVEL": "info", "AP_API_URL": "mine"})
        given = {"AP_RUNTIME_TOKEN": "s3cret", "AP_API_URL": "https://ap.test"}

        self.assertTrue(conforms(target))
        target.environment(self.ctx(), given)
        target.deploy(self.ctx())
        self.assertEqual(self.env(run), {"LOG_LEVEL": "info", **given})

        target.deploy(self.ctx("1.1.0"))
        self.assertEqual(self.env(run), {"LOG_LEVEL": "info", "AP_API_URL": "mine"})

    def env(self, run: FakeRun) -> dict[str, str]:
        [container] = run.services[SERVICE]["template"]["containers"]

        return {row["name"]: row["value"] for row in container["env"]}

    def test_the_targets_own_region_leaves_the_images_where_they_are(self):
        run = FakeRun()
        env = {**ENV, "AP_GCP_CLOUD_RUN_REGION": "europe-west1"}
        self.target(run, region="europe-west4").deploy(self.ctx(env=env))
        [name] = run.services

        self.assertIn("/locations/europe-west4/", name)
        self.assertIn("/locations/europe-west1/repositories/", run.asked[0])

    def test_a_service_that_is_not_public_is_not_asked_to_answer(self):
        run = FakeRun()

        self.assertTrue(self.target(run, public=False).deploy(self.ctx()).ok)
        self.assertFalse(run.services[SERVICE]["invokerIamDisabled"])
        self.assertEqual(self.asked, [])

    def test_an_image_that_was_not_pushed_stops_the_deploy(self):
        run = FakeRun(tags=())

        with self.assertRaisesRegex(DeployError, "orders-api:1.0.0 is not published"):
            self.target(run).deploy(self.ctx())

        self.assertEqual(run.services, {})

    def test_a_revision_that_does_not_start_keeps_the_one_before(self):
        run = FakeRun(failing=("1.1.0",))
        target = self.target(run)
        target.deploy(self.ctx())
        result = target.deploy(self.ctx("1.1.0"))

        self.assertFalse(result.ok)
        self.assertIn(BROKEN, result.error)
        self.assertTrue(target.verify("1.0.0", "dev"))

    def test_a_service_that_does_not_answer_fails_the_deploy(self):
        result = self.target(FakeRun(), "answered 503").deploy(self.ctx())

        self.assertFalse(result.ok)
        self.assertIn("503", result.error)

    def test_a_release_that_does_not_answer_gives_the_requests_back(self):
        run = FakeRun()
        self.target(run).deploy(self.ctx())
        result = self.target(run, "answered 503").deploy(self.ctx("1.1.0"))

        self.assertFalse(result.ok)
        self.assertIn("r1 serves again", result.error)
        self.assertEqual(run.services[SERVICE]["trafficStatuses"][0]["revision"], "r1")

    def test_a_health_route_is_asked_with_or_without_its_slash(self):
        for given, path in (("up", "/up"), ("/up", "/up")):
            with self.subTest(given):
                result = self.target(FakeRun(), health=given).deploy(self.ctx())

                self.assertEqual(self.asked[-1], result.url + path)

    def test_a_deploy_without_an_app_is_refused(self):
        with self.assertRaisesRegex(DeployError, "names no app"):
            self.target(FakeRun()).deploy(
                self.ctx(env={"AP_GCP_CLOUD_RUN_PROJECT": VALUE})
            )


class LifeTest(Case):
    def shipped(self) -> tuple[FakeRun, CloudRunTarget]:
        run = FakeRun()
        target = self.target(run)

        for version in ("1.0.0", "1.1.0"):
            target.deploy(self.ctx(version))

        return run, target

    def shares(self, run: FakeRun) -> list[tuple[str, int]]:
        traffic = run.services[SERVICE]["traffic"]

        return [(row["revision"], row["percent"]) for row in traffic]

    def test_verify_and_url_ask_the_scope_named(self):
        _, target = self.shipped()

        self.assertTrue(target.verify("1.1.0", "dev"))
        self.assertFalse(target.verify("1.0.0", "dev"))
        self.assertFalse(target.verify("1.1.0", "prod"))
        self.assertIsNone(target.url("1.1.0", "prod"))
        self.assertTrue(target.url("1.1.0", "dev").endswith(".a.run.app"))

    def test_a_rollback_goes_to_the_release_before_or_to_the_one_named(self):
        run, target = self.shipped()

        target.rollback(self.ctx())
        self.assertEqual(self.shares(run), [("r1", 100)])
        self.assertEqual(target.live_version(self.ctx()), "1.0.0")

        target.rollback(self.ctx(), to_version="1.1.0")
        self.assertEqual(self.shares(run), [("r2", 100)])
        self.assertEqual(len(run.revisions[SERVICE]), 2)

        with self.assertRaisesRegex(DeployError, "runs 9.9.9"):
            target.rollback(self.ctx(), to_version="9.9.9")

    def test_the_first_release_has_nothing_to_go_back_to(self):
        target = self.target(FakeRun())
        target.deploy(self.ctx())

        with self.assertRaisesRegex(DeployError, "an earlier version"):
            target.rollback(self.ctx())

        with self.assertRaisesRegex(DeployError, "nothing to split with"):
            target.switch_traffic(self.ctx(), 50)

    def test_traffic_is_split_with_the_release_before(self):
        run, target = self.shipped()

        target.switch_traffic(self.ctx(), 10)
        self.assertEqual(self.shares(run), [("r2", 10), ("r1", 90)])
        self.assertEqual(target.live_version(self.ctx()), "1.0.0")

        target.switch_traffic(self.ctx(), 100)
        self.assertEqual(self.shares(run), [("r2", 100)])

    def test_a_deleted_scope_is_missing_and_deleting_it_again_is_no_error(self):
        run, target = self.shipped()
        self.assertEqual(target.diagnose(self.ctx()).status, "ready")

        target.delete(self.ctx())
        target.delete(self.ctx())

        self.assertEqual(run.services, {})
        self.assertEqual(target.diagnose(self.ctx()).status, "missing")

    def test_a_scope_that_is_not_connected_says_so(self):
        found = self.target(FakeRun()).diagnose(self.ctx(env={}))

        self.assertEqual(found.status, "unconfigured")
        self.assertIn("<project id>/<project number>", found.details["error"])


class ReadinessTest(Case):
    def checks(self, run: FakeRun, **more) -> dict:
        found = self.target(run).readiness(self.ctx(**more))

        return {check.id: check for check in found}

    def test_a_scope_ready_for_its_first_deploy(self):
        checks = self.checks(FakeRun())

        self.assertEqual(
            list(checks),
            ["gcp.credentials", "gcp.permissions", "image.published", "service.state"],
        )
        self.assertTrue(all(check.ok for check in checks.values()))

    def test_what_stops_early_blocks(self):
        beta = signer("org:beta:project:shop:app:orders", organization="beta")

        for name, more in (
            ("gcp.settings", {"env": {}}),
            ("gcp.credentials", {"identity": None}),
            ("gcp.credentials", {"identity": beta}),
            ("gcp.credentials", {"identity": signer("org:acme:platform:secrets")}),
        ):
            with self.subTest(name, **more):
                checks = self.checks(FakeRun(), **more)

                self.assertEqual(list(checks), [name])
                self.assertTrue(checks[name].blocking)
                self.assertTrue(checks[name].fix)

                for token in (ACCESS, FEDERATED, "header."):
                    self.assertNotIn(token, checks[name].detail)

    def test_missing_permissions_are_named(self):
        for acting in ((), None):
            with self.subTest(acting=acting):
                run = FakeRun(granted=("run.services.get",), acting=acting)
                check = self.checks(run)["gcp.permissions"]

                self.assertTrue(check.blocking)
                self.assertIn("run.services.create", check.detail)
                self.assertIn("iam.serviceAccounts.actAs", check.detail)

    def test_an_image_that_was_not_pushed_blocks(self):
        self.assertTrue(self.checks(FakeRun(tags=()))["image.published"].blocking)

    def test_an_image_of_ones_own_that_cannot_be_read_only_warns(self):
        run = FakeRun()
        run.images = mock.Mock(side_effect=error(403, "denied"))
        image = "us-docker.pkg.dev/other/images/api"
        found = self.target(run, image=image).readiness(self.ctx())
        check = next(c for c in found if c.id == "image.published")

        self.assertFalse(check.blocking)
        self.assertEqual(check.severity, "warning")

    def test_a_rollout_blocks_and_a_failed_revision_only_warns(self):
        for run, blocking in (
            (FakeRun(reconciling=True), True),
            (FakeRun(failing=("1.0.0",)), False),
        ):
            with self.subTest(blocking=blocking):
                self.target(run).deploy(self.ctx())
                check = self.checks(run)["service.state"]

                self.assertEqual(check.blocking, blocking)

    def test_preflight_stops_on_access_and_leaves_the_image_to_the_deploy(self):
        self.target(FakeRun(tags=())).preflight(self.ctx())

        with self.assertRaisesRegex(DeployError, "gcp.permissions"):
            self.target(FakeRun(granted=())).preflight(self.ctx())


class NameTest(unittest.TestCase):
    def test_a_service_name_fits_and_two_scopes_never_share_one(self):
        names = [
            service_name(OWNER, app, scope)
            for app, scope in (
                ("orders", "dev"),
                ("a-b", "c"),
                ("a", "b-c"),
                ("the-orders-api-of-the-shop", "production"),
                ("the-orders-api-of-the-shop", "production-eu"),
                ("Api.v2", "dev"),
            )
        ]

        self.assertEqual(len(set(names)), len(names))

        for name in names:
            self.assertLessEqual(len(name), 49)
            self.assertRegex(name, rf"^{OWNER.stem}-[a-z0-9-]*[a-z0-9]$")
            self.assertNotIn("--", name)


class HealthTest(unittest.TestCase):
    def test_it_waits_for_the_first_instance(self):
        answers = [httpx.ConnectError("refused"), httpx.Response(503)]
        down = [*answers, *[httpx.Response(500)] * health.ATTEMPTS]

        for found, expected in (([*answers, httpx.Response(204)], None), (down, "500")):
            with (
                self.subTest(expected=expected),
                mock.patch.object(health.time, "sleep"),
                mock.patch.object(health.httpx, "get", side_effect=found),
            ):
                problem = health.problem_at("https://x.a.run.app/health")

                self.assertIn(expected or "None", str(problem))
