from __future__ import annotations

import unittest

import httpx
from fakes.google import ACCESS, NUMBER, OWNER, VALUE, FakeGoogle, signer

from apx_gcp.shared.account import api
from apx_gcp.shared.account.federation import Refused, ServiceAccount
from apx_gcp.shared.account.project import Project

SUBJECT = "org:acme:platform:secrets"


class ServiceAccountTest(unittest.TestCase):
    def account(self, subject: str = SUBJECT, **more: str) -> ServiceAccount:
        google = FakeGoogle("secrets", SUBJECT)

        return ServiceAccount(
            Project.parse(VALUE), "secrets", signer(subject, **more), google
        )

    def test_the_token_is_traded_once_for_the_services_account(self):
        account = self.account()

        self.assertEqual([account.token, account.token], [ACCESS, ACCESS])
        self.assertEqual(
            [host.split("/")[0] for _, host in account.send.calls],
            ["sts.googleapis.com", "iamcredentials.googleapis.com"],
        )
        self.assertEqual(
            account.send.audiences,
            [
                f"https://iam.googleapis.com/projects/{NUMBER}/locations/global/"
                f"workloadIdentityPools/{OWNER.pool}/providers/{OWNER.provider}"
            ],
        )

    def test_another_platform_reaches_another_pool(self):
        with self.assertRaises(Refused) as caught:
            self.account(issuer="https://other.example.com").token

        self.assertEqual(caught.exception.status, 403)
        self.assertNotIn("header.", str(caught.exception))

    def test_a_subject_google_does_not_take_is_refused_before_the_exchange(self):
        account = self.account(f"org:acme:project:{'p' * 60}:app:{'a' * 60}")

        with self.assertRaisesRegex(Refused, "over the 127 bytes"):
            account.token

        self.assertEqual(account.send.calls, [])


class RequestTest(unittest.TestCase):
    def answer(self, status: int, **content) -> str:
        found = httpx.Response(status, **content)
        original = httpx.request
        httpx.request = lambda *args, **kwargs: found
        self.addCleanup(setattr, httpx, "request", original)

        with self.assertRaises(api.GoogleError) as caught:
            api.request("GET", "https://x.googleapis.com/v1/y?key=hidden", token="t0k")

        self.assertEqual(caught.exception.status, status)

        return str(caught.exception)

    def test_googles_own_message_is_said_without_the_query_or_the_token(self):
        said = self.answer(403, json={"error": {"message": "Permission denied"}})

        self.assertEqual(
            said, "GET x.googleapis.com/v1/y answered 403: Permission denied"
        )

    def test_the_message_of_sts_and_of_a_proxy_are_said(self):
        sts = {"error": "invalid_grant", "error_description": "bad audience"}

        self.assertIn("invalid_grant: bad audience", self.answer(400, json=sts))
        self.assertIn("Bad Gateway", self.answer(502, text="Bad Gateway"))
