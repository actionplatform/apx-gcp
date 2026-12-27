import re
import unittest

from apx_gcp.shared.naming.labels import label
from apx_gcp.shared.naming.owner import Owner

ACCOUNT = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")
POOL = re.compile(r"[a-z0-9-]{4,32}")


class OwnerTest(unittest.TestCase):
    def test_the_way_the_url_is_written_does_not_change_the_platform(self):
        self.assertEqual(
            Owner.of("https://Platform.example.com/", "acme"),
            Owner.of("https://platform.example.com", "acme"),
        )

    def test_platforms_organizations_and_services_never_share_a_name(self):
        names = {
            Owner.of(f"https://{host}", organization).account(service)
            for host in ("one.example.com", "two.example.com")
            for organization in ("acme", "acme-web")
            for service in ("secrets", "run", "dns", "sql")
        }

        self.assertEqual(len(names), 16)

    def test_names_fit_google_cloud(self):
        owner = Owner.of("https://a-very-long-host.example.com", "o" * 63)

        self.assertRegex(owner.account("secrets"), ACCOUNT)
        self.assertTrue(POOL.fullmatch(owner.pool))
        self.assertTrue(POOL.fullmatch(owner.provider))

    def test_a_label_holds_only_what_google_takes(self):
        self.assertEqual(label("Prod EU.1"), "prod-eu-1")
        self.assertEqual(len(label("x" * 80)), 63)
