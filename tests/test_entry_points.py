"""Installing the package registers every service under the platform's entry-point groups."""

import unittest
from importlib.metadata import entry_points

from apx_gcp.cloud_dns import CloudDnsProvider
from apx_gcp.cloud_run import CloudRunPlugin, CloudRunTarget
from apx_gcp.cloud_sql import CloudSqlProvider
from apx_gcp.secret_manager import SecretManagerBackend
from apx_gcp.shared.account.connect import SCRIPT

EXPECTED = {
    "action_platform.plugins": {"gcp-cloud-run": CloudRunPlugin},
    "action_platform.deploy_target": {"gcp/cloud-run": CloudRunTarget},
    "action_platform.database_provider": {"gcp-cloud-sql": CloudSqlProvider},
    "action_platform.domain_provider": {"gcp-dns": CloudDnsProvider},
    "action_platform.secret_backend": {"gcp-secret-manager": SecretManagerBackend},
}


class EntryPointsTest(unittest.TestCase):
    def test_every_service_is_registered_in_its_group(self):
        for group, expected in EXPECTED.items():
            found = entry_points(group=group)

            for name, cls in expected.items():
                with self.subTest(group=group, name=name):
                    self.assertIs(found[name].load(), cls)
                    self.assertEqual(getattr(cls, "slug", cls.name), name)

    def test_the_connect_script_ships_with_the_package(self):
        self.assertTrue(SCRIPT.is_file())
