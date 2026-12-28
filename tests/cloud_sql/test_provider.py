from __future__ import annotations

import unittest
from dataclasses import replace

from action_platform.abc.network import Origin
from action_platform.database_provider import DatabaseProviderError, DatabaseSpec
from fakes.google import OWNER, PROJECT, VALUE, FakeGoogle, signer
from fakes.sql import FakeSql

from apx_gcp.cloud_sql import CloudSqlProvider
from apx_gcp.cloud_sql.naming import instance_of

SUBJECT = "org:acme:platform:databases"
PASSWORD = "k" * 40
SPEC = DatabaseSpec(
    organization="acme",
    project="shop",
    app="orders",
    scope="dev",
    name="orders_dev",
    username="orders",
    password=PASSWORD,
    access="public",
)


class Case(unittest.TestCase):
    def setUp(self):
        self.sql = FakeSql()

    def provider(self, subject: str = SUBJECT, **more) -> CloudSqlProvider:
        google = FakeGoogle("sql", SUBJECT, sqladmin=self.sql)
        given = {"identity": signer(subject), **more}
        provider = CloudSqlProvider({"project": VALUE}, send=google, **given)
        provider.instances.sleep = lambda _: None

        return provider

    def made(self, spec: DatabaseSpec = SPEC) -> DatabaseSpec:
        """`spec` once its instance is ready, as the platform keeps it."""
        found = self.provider().ensure(spec)
        self.sql.finish()

        return replace(spec, external_ref=found.external_ref)

    @property
    def only(self) -> dict:
        [found] = self.sql.instances.values()

        return found


class CreateTest(Case):
    def test_a_public_database_requires_tls_and_is_protected(self):
        info = self.provider().ensure(SPEC)
        settings = self.only["settings"]

        self.assertEqual((info.state, info.tls), ("pending", True))
        self.assertTrue(info.external_ref.startswith(f"{OWNER.stem}-orders-dev-"))
        self.assertEqual(self.only["databaseVersion"], "POSTGRES_17")
        self.assertEqual(self.only["region"], "us-central1")
        self.assertEqual(
            settings["ipConfiguration"],
            {
                "sslMode": "ENCRYPTED_ONLY",
                "ipv4Enabled": True,
                "authorizedNetworks": [{"value": "0.0.0.0/0"}],
            },
        )
        self.assertTrue(settings["deletionProtectionEnabled"])
        self.assertTrue(settings["backupConfiguration"]["enabled"])
        self.assertEqual(
            (settings["edition"], settings["tier"]), ("ENTERPRISE", "db-f1-micro")
        )
        self.assertEqual(settings["userLabels"]["ap-app"], "orders")

    def test_a_private_database_has_no_public_address(self):
        for given, network in (
            ({}, f"projects/{PROJECT}/global/networks/default"),
            ({"network": "apps"}, f"projects/{PROJECT}/global/networks/apps"),
            (
                {"network": "projects/acme-net/global/networks/hub"},
                "projects/acme-net/global/networks/hub",
            ),
        ):
            with self.subTest(**given):
                self.sql.instances.clear()
                options = self.provider().settle("private", given)
                spec = self.made(replace(SPEC, access="private", options=options))

                self.assertEqual(
                    self.only["settings"]["ipConfiguration"],
                    {
                        "sslMode": "ENCRYPTED_ONLY",
                        "ipv4Enabled": False,
                        "privateNetwork": network,
                    },
                )
                self.assertEqual(self.provider().status(spec).host, "10.0.0.7")

    def test_the_app_connects_with_the_user_the_instance_is_born_with(self):
        provider = self.provider()
        info = provider.status(self.made())

        self.assertEqual((info.state, info.host), ("ready", "198.51.100.7"))
        self.assertEqual(self.sql.passwords, [PASSWORD])
        self.assertEqual(
            provider.url(SPEC, info),
            f"postgresql://postgres:{PASSWORD}@198.51.100.7:5432/postgres"
            "?sslmode=require",
        )

    def test_asking_again_changes_nothing(self):
        kept = self.made()
        before = dict(self.only)

        for spec in (SPEC, kept):
            self.assertEqual(self.provider().ensure(spec).state, "ready")

        self.assertEqual(self.only, before)
        self.assertEqual(len(self.sql.passwords), 1)

    def test_an_instance_of_someone_else_is_not_taken(self):
        self.made()
        other = replace(SPEC, name="orders_dev_2")

        for act in (self.provider().ensure, self.provider().delete):
            with self.assertRaisesRegex(DatabaseProviderError, "this database"):
                act(other)

        with self.assertRaisesRegex(DatabaseProviderError, "is not private"):
            self.provider().ensure(replace(SPEC, access="private"))

    def test_a_public_database_is_opened_to_the_sources_named(self):
        self.provider().ensure(replace(SPEC, sources=("192.0.2.0/24", "198.51.100.1")))
        found = self.only["settings"]["ipConfiguration"]["authorizedNetworks"]

        self.assertEqual(
            found, [{"value": "192.0.2.0/24"}, {"value": "198.51.100.1/32"}]
        )

    def test_what_cloud_sql_would_refuse_is_refused_before_any_call(self):
        for changed in (
            {"engine": "mysql"},
            {"version": "17.2"},
            {"password": ""},
            {"options": {"region": "Iowa"}},
            {"options": {"tier": "large"}},
            {"sources": ("2001:db8::/32",)},
        ):
            with self.subTest(**changed), self.assertRaises(DatabaseProviderError):
                self.provider().ensure(replace(SPEC, **changed))

        with self.assertRaisesRegex(DatabaseProviderError, "VPC network"):
            self.provider().settle("private", {"network": "https://x/y"})

        self.assertEqual(self.sql.instances, {})

    def test_a_refusal_never_shows_the_password(self):
        self.sql.refused = {"POST": 403}

        with self.assertRaises(DatabaseProviderError) as caught:
            self.provider().ensure(SPEC)

        self.assertNotIn(PASSWORD, str(caught.exception))


class NarrowTest(Case):
    def narrowed(self) -> DatabaseSpec:
        return replace(self.made(), sources=("198.51.100.1",))

    @property
    def networks(self) -> list[str]:
        held = self.only["settings"]["ipConfiguration"]["authorizedNetworks"]

        return [network["value"] for network in held]

    def test_an_early_public_database_takes_only_the_fixed_addresses(self):
        spec = self.narrowed()
        self.sql.busy = 1

        info = self.provider().narrow(spec)
        addresses = self.only["settings"]["ipConfiguration"]

        self.assertEqual((info.external_ref, info.state), (spec.external_ref, "ready"))
        self.assertEqual(self.networks, ["198.51.100.1/32"])
        self.assertEqual(addresses["sslMode"], "ENCRYPTED_ONLY")
        self.assertTrue(addresses["ipv4Enabled"])

    def test_a_network_added_by_hand_stays(self):
        spec = self.narrowed()
        held = self.only["settings"]["ipConfiguration"]["authorizedNetworks"]
        held.append({"value": "192.0.2.0/24", "name": "office"})

        self.provider().narrow(spec)

        self.assertEqual(self.networks, ["192.0.2.0/24", "198.51.100.1/32"])

    def test_one_already_closed_is_not_written(self):
        spec = self.narrowed()
        self.provider().narrow(spec)
        self.sql.refused = {"PATCH": 403}

        self.assertEqual(self.provider().narrow(spec).state, "ready")

    def test_a_refusal_leaves_it_as_it_was(self):
        spec = self.narrowed()
        self.sql.refused = {"PATCH": 403}

        with self.assertRaises(DatabaseProviderError):
            self.provider().narrow(spec)

        self.assertEqual(self.networks, ["0.0.0.0/0"])

    def test_a_change_that_fails_once_accepted_is_an_error(self):
        spec = self.narrowed()
        self.sql.operation = {"error": {"errors": [{"message": "not applied"}]}}

        with self.assertRaisesRegex(DatabaseProviderError, "not applied"):
            self.provider().narrow(spec)

    def test_a_change_still_running_is_not_a_success(self):
        spec = self.narrowed()
        self.sql.operation = {"status": "RUNNING"}

        with self.assertRaisesRegex(DatabaseProviderError, "not confirmed"):
            self.provider().narrow(spec)

    def test_a_change_whose_operation_cannot_be_read_is_not_a_success(self):
        spec = self.narrowed()
        self.sql.unread = True

        with self.assertRaisesRegex(DatabaseProviderError, "not confirmed"):
            self.provider().narrow(spec)

    def test_a_network_added_while_narrowing_stays(self):
        spec = self.narrowed()
        self.sql.edits = ["192.0.2.0/24"]

        self.provider().narrow(spec)

        self.assertEqual(self.networks, ["192.0.2.0/24", "198.51.100.1/32"])
        self.assertEqual(self.sql.patches, 2)

    def test_one_that_keeps_changing_is_left_for_later(self):
        spec = self.narrowed()
        self.sql.edits = ["192.0.2.1/32", "192.0.2.2/32", "192.0.2.3/32"]

        with self.assertRaisesRegex(DatabaseProviderError, "Condition does not match"):
            self.provider().narrow(spec)

        self.assertIn("0.0.0.0/0", self.networks)
        self.assertEqual(self.sql.patches, 3)

    def test_what_is_not_the_platforms_or_cannot_be_taken_is_refused(self):
        spec = self.narrowed()

        with self.assertRaisesRegex(DatabaseProviderError, "IPv4"):
            self.provider().narrow(replace(spec, sources=("2001:db8::/32",)))

        self.only["settings"]["userLabels"] = {}

        with self.assertRaisesRegex(DatabaseProviderError, "not created by"):
            self.provider().narrow(spec)

    def test_one_that_is_gone_is_an_error_and_not_created(self):
        spec = self.narrowed()
        self.sql.instances.clear()

        self.assertEqual(self.provider().narrow(spec).state, "error")
        self.assertEqual(self.sql.instances, {})

    def test_a_private_one_or_no_address_closes_nothing(self):
        for spec in (replace(SPEC, access="private", sources=("192.0.2.1",)), SPEC):
            self.assertIsNone(self.provider().narrow(spec))


class StatusTest(Case):
    def test_every_state_reads_as_one_of_the_platforms(self):
        spec = self.made()

        for state, expected in (
            ("RUNNABLE", "ready"),
            ("MAINTENANCE", "pending"),
            ("PENDING_CREATE", "pending"),
            ("SUSPENDED", "error"),
            ("PENDING_DELETE", "error"),
            ("FAILED", "error"),
        ):
            with self.subTest(state):
                self.sql.finish(state)

                self.assertEqual(self.provider().status(spec).state, expected)

    def test_one_without_an_address_waits_and_a_stopped_one_is_an_error(self):
        spec = self.made()
        self.only["ipAddresses"] = []
        self.assertEqual(self.provider().status(spec).state, "pending")

        self.sql.finish()
        self.only["settings"]["activationPolicy"] = "NEVER"
        self.assertEqual(self.provider().status(spec).detail, "the instance is stopped")

    def test_one_that_is_gone_is_an_error(self):
        spec = self.made()
        self.sql.instances.clear()

        self.assertEqual(self.provider().status(spec).state, "error")


class DeleteTest(Case):
    def test_it_leaves_a_final_backup(self):
        spec = self.made()
        self.sql.busy = 2

        self.provider().delete(spec)
        self.provider().delete(spec)

        [asked] = self.sql.deleted
        self.assertEqual(asked["enableFinalBackup"], "true")
        self.assertEqual(asked["finalBackupTtlDays"], 30)

    def test_an_instance_google_keeps_is_protected_again(self):
        spec = self.made()
        self.sql.refused = {"DELETE": 403}

        with self.assertRaises(DatabaseProviderError):
            self.provider().delete(spec)

        self.assertTrue(self.only["settings"]["deletionProtectionEnabled"])

    def test_a_delete_that_fails_once_accepted_is_an_error(self):
        spec = self.made()
        self.sql.operation = {"error": {"errors": [{"message": "backup failed"}]}}

        with self.assertRaisesRegex(DatabaseProviderError, "backup failed"):
            self.provider().delete(spec)

        self.assertTrue(self.only["settings"]["deletionProtectionEnabled"])

    def test_one_that_cannot_be_backed_up_is_kept(self):
        spec = self.made()

        for state in ("FAILED", "PENDING_CREATE"):
            self.sql.finish(state)

            with self.subTest(state), self.assertRaises(DatabaseProviderError):
                self.provider().delete(spec)

        self.sql.finish()
        self.only["settings"]["userLabels"] = {}

        with self.assertRaisesRegex(DatabaseProviderError, "not created by"):
            self.provider().delete(spec)

        self.assertEqual(self.sql.deleted, [])


class ConnectionTest(Case):
    def test_a_connection_that_works(self):
        self.assertEqual([s.ok for s in self.provider().check()], [True, True])
        self.assertEqual(self.sql.instances, {})

    def test_the_first_step_that_fails_is_the_last(self):
        for more in ({"subject": "org:acme:platform:secrets"}, {"identity": None}):
            with self.subTest(**more):
                [step] = self.provider(**more).check()

                self.assertFalse(step.ok)

        self.sql.refused = {"GET": 403}
        self.assertEqual([s.ok for s in self.provider().check()], [True, False])

    def test_public_is_the_default_and_a_project_is_required(self):
        origin = Origin(target="gcp/cloud-run")

        self.assertEqual(self.provider().preferred([origin]), "public")
        self.assertFalse(self.provider().reach("private", origin).ok)

        with self.assertRaisesRegex(DatabaseProviderError, "<project id>"):
            CloudSqlProvider({})


class NameTest(unittest.TestCase):
    def test_a_name_fits_and_two_databases_never_share_one(self):
        specs = [
            replace(SPEC, project=project, app=app, scope=scope)
            for project, app, scope in (
                ("shop", "a-b", "c"),
                ("shop", "a", "b-c"),
                ("store", "a", "b-c"),
                ("shop", "the-orders-api-of-the-whole-shop", "production"),
                ("shop", "the-orders-api-of-the-whole-shop", "production-eu"),
            )
        ]
        names = {instance_of(OWNER, spec) for spec in specs}

        self.assertEqual(len(names), len(specs))

        for name in names:
            self.assertLessEqual(len(name), 63)
            self.assertRegex(name, r"^[a-z][a-z0-9-]*[a-z0-9]$")
