from __future__ import annotations

import logging
import unittest

from action_platform.core.secrets import SecretBackendError, SecretRef
from fakes.google import ACCESS, OWNER, VALUE, FakeGoogle, signer
from fakes.secrets import FakeSecrets

from apx_gcp.secret_manager import SecretManagerBackend

SUBJECT = "org:acme:platform:secrets"
REF = SecretRef("app1", "prod", "DB_URL")
VALUE_OF = "postgres://user:very-secret@host/ação"


class BackendTest(unittest.TestCase):
    def setUp(self):
        self.held = FakeSecrets(page=2)
        self.google = FakeGoogle("secrets", SUBJECT, secretmanager=self.held)
        self.backend = SecretManagerBackend(
            {"project": VALUE}, signer(SUBJECT), self.google
        )

    def test_a_value_is_written_read_and_deleted(self):
        written = self.backend.put(REF, VALUE_OF)

        self.assertEqual(written.version, "1")
        self.assertEqual(written.updated_at.isoformat(), "2026-12-27T10:11:12+00:00")
        self.assertEqual(self.backend.get(REF), VALUE_OF)

        self.backend.delete(REF)
        self.backend.delete(REF)
        self.assertIsNone(self.backend.metadata(REF))

        with self.assertRaisesRegex(SecretBackendError, "no value for DB_URL"):
            self.backend.get(REF)

    def test_a_new_value_destroys_the_one_before(self):
        name = self.backend.name_of(REF)

        for value in ("one", "two", "three"):
            self.backend.put(REF, value)

        self.assertEqual(self.backend.get(REF), "three")
        self.assertEqual(self.held.live(name), [3])
        self.assertEqual(self.backend.metadata(REF).version, "3")

    def test_a_version_that_cannot_be_destroyed_keeps_the_new_value(self):
        self.backend.put(REF, "one")
        self.held.refused.add("destroy")

        with self.assertLogs("apx_gcp", logging.WARNING):
            self.backend.put(REF, "two")

        self.assertEqual(self.backend.get(REF), "two")

    def test_every_name_starts_with_the_organizations_stem(self):
        self.backend.put(REF, "x")
        (name,) = self.held.secrets

        self.assertTrue(name.startswith(f"{OWNER.stem}-app1-prod-"))
        self.assertTrue(name.endswith("-DB_URL"))
        self.assertEqual(
            self.held.labels[name],
            {"managed-by": "action-platform", "ap-app": "app1", "ap-scope": "prod"},
        )

    def test_scopes_that_read_the_same_do_not_share_a_name(self):
        one = SecretRef("app", "web-prod", "KEY")
        two = SecretRef("app-web", "prod", "KEY")

        self.assertNotEqual(self.backend.name_of(one), self.backend.name_of(two))

    def test_a_scope_lists_its_own_values_across_pages(self):
        names = ["A", "B", "C", "D-E", "F_G"]

        for name in names:
            self.backend.put(SecretRef("app1", "prod", name), "x")

        self.backend.put(SecretRef("app1", "dev", "OTHER"), "x")
        found = self.backend.list("app1", "prod")

        self.assertEqual([row.ref.name for row in found], names)
        self.assertEqual({row.version for row in found}, {"1"})

    def test_what_secret_manager_cannot_hold_is_refused_before_any_call(self):
        for ref, value, said in (
            (SecretRef("app1", "prod", "A.B"), "x", "cannot be part"),
            (SecretRef("app1", "prod", "N" * 250), "x", "over 255"),
            (REF, "x" * 65537, "65537 bytes"),
        ):
            with self.subTest(said):
                with self.assertRaisesRegex(SecretBackendError, said):
                    self.backend.put(ref, value)

        self.assertEqual(self.google.calls, [])

    def test_a_refusal_never_carries_the_value_or_a_token(self):
        self.held.refused.add("addVersion")

        with self.assertRaises(SecretBackendError) as caught:
            self.backend.put(REF, VALUE_OF)

        self.assertNotIn("very-secret", str(caught.exception))
        self.assertNotIn(ACCESS, str(caught.exception))

    def test_a_connection_without_a_project_is_refused(self):
        for value in ("", "acme-prod", "123456789012", "acme-prod/x"):
            with self.subTest(value):
                with self.assertRaisesRegex(SecretBackendError, "connect command"):
                    SecretManagerBackend({"project": value})


class CheckTest(unittest.TestCase):
    def check(self, held: FakeSecrets, identity=signer(SUBJECT)):
        google = FakeGoogle("secrets", SUBJECT, secretmanager=held)

        return SecretManagerBackend({"project": VALUE}, identity, google).check()

    def test_it_writes_reads_and_deletes_a_throw_away_secret(self):
        held = FakeSecrets()
        found = self.check(held)

        self.assertTrue(found.ok, found.detail)
        self.assertEqual(
            found.steps,
            [
                ("assume service account", True),
                ("write", True),
                ("read", True),
                ("delete", True),
            ],
        )
        self.assertEqual(held.secrets, {})

    def test_a_refused_step_is_unauthorized_and_leaves_nothing(self):
        held = FakeSecrets()
        held.refused.add("access")
        found = self.check(held)

        self.assertEqual(found.status, "unauthorized")
        self.assertEqual(found.steps[-1], ("read", False))
        self.assertEqual(held.secrets, {})

    def test_the_token_of_another_service_or_organization_is_not_trusted(self):
        for identity in (
            signer("org:acme:platform:databases"),
            signer("org:acme:project:shop:app:web"),
            signer("org:beta:platform:secrets", organization="beta"),
        ):
            found = self.check(FakeSecrets(), identity)

            self.assertEqual(found.status, "unauthorized")
            self.assertEqual(found.steps, [("assume service account", False)])
            self.assertIn("does not trust the token's sub org:", found.detail)

    def test_nothing_that_signs_is_an_error(self):
        found = self.check(FakeSecrets(), None)

        self.assertEqual(found.status, "error")
        self.assertIn("signs no identity token", found.detail)
