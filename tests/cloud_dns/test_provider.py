from __future__ import annotations

import unittest

from action_platform.domain_provider import DnsRecord, DomainProviderError
from fakes.dns import FakeDns
from fakes.google import PROJECT, VALUE, FakeGoogle, signer

from apx_gcp.cloud_dns import CloudDnsProvider
from apx_gcp.cloud_dns.names import decoded, encoded

SUBJECT = "org:acme:platform:domains"
ZONES = (
    ("acme-com", "acme.com.", "public"),
    ("inside", "corp.acme.com.", "private"),
    ("shop", "shop.dev.", "public"),
)


class Case(unittest.TestCase):
    def setUp(self):
        self.dns = FakeDns(*ZONES)

    def provider(self, subject: str = SUBJECT, **more) -> CloudDnsProvider:
        google = FakeGoogle("dns", SUBJECT, dns=self.dns)
        given = {"identity": signer(subject), **more}

        return CloudDnsProvider({"project": VALUE}, send=google, **given)


class ZoneTest(Case):
    def test_only_public_zones_are_held(self):
        self.assertEqual(self.provider().zones(), ["acme.com", "shop.dev"])

        for zone in ("corp.acme.com", "other.com"):
            with self.subTest(zone), self.assertRaisesRegex(DomainProviderError, zone):
                self.provider().records(zone)

    def test_two_public_zones_of_one_domain_are_not_guessed_between(self):
        self.dns.zones.append(
            {"name": "acme-old", "dnsName": "acme.com.", "visibility": "public"}
        )

        with self.assertRaisesRegex(DomainProviderError, "acme-com, acme-old"):
            self.provider().set_record("acme.com", "www", "A", "192.0.2.1")


class RecordTest(Case):
    def test_a_record_is_made_replaced_and_removed(self):
        provider = self.provider()
        key = ("acme-com", "www.acme.com.", "A")

        for name, content in (("www", "192.0.2.1"), ("WWW.acme.com.", "192.0.2.2")):
            written = provider.set_record("acme.com", name, "a", content)

            self.assertEqual(written, DnsRecord("acme.com", "www", "A", content))
            self.assertEqual(self.dns.records[key]["rrdatas"], [content])
            self.assertEqual(provider.records("acme.com"), [written])

        for _ in range(2):
            provider.delete_record("acme.com", "www", "A")
            self.assertEqual(self.dns.records, {})

    def test_names_and_values_are_written_as_cloud_dns_holds_them(self):
        provider = self.provider()
        provider.set_record("acme.com", "@", "TXT", 'v="1"')
        provider.set_record("acme.com", "*", "CNAME", "Edge.example.net")

        self.assertEqual(
            {key[1:]: row["rrdatas"] for key, row in self.dns.records.items()},
            {
                ("acme.com.", "TXT"): ['"v=\\"1\\""'],
                ("*.acme.com.", "CNAME"): ["edge.example.net."],
            },
        )
        self.assertEqual(
            [(r.name, r.content) for r in provider.records("acme.com")],
            [("@", 'v="1"'), ("*", "edge.example.net")],
        )

    def test_a_name_of_another_zone_is_refused(self):
        with self.assertRaisesRegex(DomainProviderError, "not in the zone"):
            self.provider().set_record("acme.com", "x.other.com.", "A", "192.0.2.1")

    def test_a_text_reads_back_as_it_was_written(self):
        for text in ("", "a b", 'q"\\x', "é" * 200, "k" * 600, "\\123"):
            with self.subTest(text[:5]):
                held = encoded("TXT", text)

                self.assertTrue(held.isascii())
                self.assertEqual(decoded("TXT", held), text)

    def test_every_value_of_a_set_is_a_record(self):
        self.dns.records[("acme-com", "acme.com.", "MX")] = {
            "name": "acme.com.",
            "type": "MX",
            "ttl": 60,
            "rrdatas": ["1 a.example.", "5 b.example."],
        }

        self.assertEqual(
            self.provider().records("acme.com"),
            [
                DnsRecord("acme.com", "@", "MX", "1 a.example.", 60),
                DnsRecord("acme.com", "@", "MX", "5 b.example.", 60),
            ],
        )

    def test_what_the_platform_does_not_write_is_left_alone(self):
        self.dns.records[("acme-com", "www.acme.com.", "A")] = {
            "name": "www.acme.com.",
            "type": "A",
            "routingPolicy": {"wrr": {}},
        }

        self.assertEqual(self.provider().records("acme.com"), [])

        for act in (
            lambda: self.provider().set_record("acme.com", "www", "A", "192.0.2.1"),
            lambda: self.provider().delete_record("acme.com", "www", "A"),
        ):
            with self.assertRaisesRegex(DomainProviderError, "routing policy"):
                act()

        self.assertEqual(len(self.dns.records), 1)

        for act in (
            lambda: self.provider().set_record("acme.com", "@", "NS", "ns.example."),
            lambda: self.provider().delete_record("acme.com", "@", "MX"),
        ):
            with self.assertRaisesRegex(DomainProviderError, "A, AAAA, CNAME, TXT"):
                act()


class ConnectionTest(Case):
    def test_a_connection_that_works_names_its_zones(self):
        steps = self.provider().check()

        self.assertEqual([step.ok for step in steps], [True, True])
        self.assertIn(PROJECT, steps[0].detail)
        self.assertEqual(steps[1].detail, "acme.com, shop.dev")

    def test_the_first_step_that_fails_is_the_last(self):
        for more in ({"subject": "org:acme:platform:secrets"}, {"identity": None}):
            with self.subTest(**more):
                [step] = self.provider(**more).check()

                self.assertFalse(step.ok)

        self.dns.denied = True
        self.assertEqual([s.ok for s in self.provider().check()], [True, False])

    def test_a_connection_without_a_project_is_refused(self):
        with self.assertRaisesRegex(DomainProviderError, "<project id>"):
            CloudDnsProvider({})

    def test_no_domain_is_sold(self):
        provider = self.provider()

        for act in (
            lambda: provider.availability("acme", ["com"]),
            lambda: provider.quote("acme.com"),
            lambda: provider.purchase("acme.com", confirm=True),
        ):
            with self.assertRaisesRegex(DomainProviderError, "sells no domain"):
                act()
