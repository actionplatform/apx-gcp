from __future__ import annotations

import json
import tomllib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from action_platform.core.scaffold.catalog import Matrix, with_plugin_clouds
from action_platform.plugins import Loaded, Plugins, PluginState, registry
from cookiecutter.main import cookiecutter
from fakes.google import PROJECT, VALUE, FakeGoogle, signer
from fakes.run import FakeRun

from apx_gcp.cloud_run import CloudRunPlugin

SUBJECT = "org:acme:project:connection:app:check"
OVERLAY = CloudRunPlugin().overlays / "cloud" / "gcp" / "cloud-run"


class CheckTest(unittest.TestCase):
    def check(self, run: FakeRun, subject: str = SUBJECT, **options: str):
        plugin = CloudRunPlugin()
        plugin.send = FakeGoogle("run", SUBJECT, **run.hosts)

        return plugin.check_connection(
            options or {"project": VALUE}, signer(subject) if subject else None
        )

    def test_a_connected_project_names_who_acts(self):
        found = self.check(FakeRun())

        self.assertTrue(found.ok, found.detail)
        self.assertEqual(found.facts["project"], PROJECT)

    def test_what_does_not_work_is_told_apart(self):
        for status, run, given in (
            ("not_configured", FakeRun(), {"project": " "}),
            ("error", FakeRun(), {"project": "acme"}),
            ("error", FakeRun(), {"subject": ""}),
            ("unauthorized", FakeRun(), {"subject": "org:acme:platform:secrets"}),
            ("unauthorized", FakeRun(acting=()), {}),
        ):
            with self.subTest(status, **given):
                self.assertEqual(self.check(run, **given).status, status)


class OverlayTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_the_overlay_joins_the_clouds(self):
        state = PluginState(file=self.root / "plugins.json")
        plugins = Plugins([Loaded(CloudRunPlugin(), "apx-gcp", "0.0.0")], state)
        self.addCleanup(registry.reset)
        registry._current = plugins
        merged = with_plugin_clouds(Matrix.from_dict({"clouds": []}))

        self.assertEqual([c.name for c in merged.clouds], ["gcp/cloud-run"])

    def test_it_renders_for_every_language_and_ci(self):
        choices = json.loads((OVERLAY / "cookiecutter.json").read_text())

        for language in choices["language"]:
            for ci in choices["ci"]:
                with self.subTest(language=language, ci=ci):
                    made = self.rendered(language, ci)
                    kept = (made / ".github/workflows/docker-publish.yml").exists()

                    self.assertEqual(kept, ci == "github")
                    self.assertIn("EXPOSE 8000", (made / "Dockerfile").read_text())
                    self.assertNotIn("{%", (made / "DEPLOY.md").read_text())

    def rendered(self, language: str, ci: str) -> Path:
        return Path(
            cookiecutter(
                str(OVERLAY),
                no_input=True,
                output_dir=str(self.root / f"{language}-{ci}"),
                extra_context={"language": language, "ci": ci, "project_name": "demo"},
                config_file=str(self.config()),
            )
        )

    def config(self) -> Path:
        file = self.root / "cookiecutter.yaml"
        folders = {
            "cookiecutters_dir": str(self.root / "templates"),
            "replay_dir": str(self.root / "replay"),
        }
        file.write_text(json.dumps(folders))

        return file

    def test_the_overlay_ships_with_the_package(self):
        root = Path(__file__).parents[2]
        project = tomllib.loads((root / "pyproject.toml").read_text())
        patterns = project["tool"]["setuptools"]["package-data"]["apx_gcp"]
        shipped = {f for p in patterns for f in (root / "apx_gcp").glob(p)}
        files = {f for f in OVERLAY.rglob("*") if f.is_file()}

        self.assertIn("docker-publish.yml", {f.name for f in files})
        self.assertLessEqual(files, shipped)
