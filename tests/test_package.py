import unittest
from importlib.metadata import version


class PackageTest(unittest.TestCase):
    def test_the_distribution_is_installed(self):
        self.assertTrue(version("apx-gcp"))
