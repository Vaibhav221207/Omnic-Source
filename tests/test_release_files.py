"""Release hygiene: one version everywhere, nothing personal or secret in files."""

import json
import re
import sys
import unittest

from tests.helpers import ROOT

sys.path.insert(0, str(ROOT / "tools"))

import check_release  # noqa: E402

import omnic  # noqa: E402


class ReleaseFiles(unittest.TestCase):
    def test_one_version_everywhere(self):
        found = check_release.versions()
        self.assertGreaterEqual(len(found), 5)
        self.assertEqual(set(found.values()), {omnic.__version__}, found)

    def test_no_machine_paths_personal_details_or_secrets(self):
        self.assertEqual(check_release.forbidden_content(), [])

    def test_the_licence_is_mit_everywhere(self):
        # The owner chose MIT on 13 November 2026. Every place that states a
        # licence must agree, and both packages must carry the same text.
        text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("MIT License"))
        self.assertEqual((ROOT / "studio" / "LICENSE").read_text(encoding="utf-8"), text)
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertRegex(pyproject, r'(?m)^license = "MIT"$')
        self.assertRegex(pyproject, r'(?m)^license-files = \["LICENSE"\]$')
        manifest = json.loads((ROOT / "studio" / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["license"], "MIT")
        self.assertNotIn("--skip-license", manifest["scripts"]["package"])
        self.assertIn("MIT", (ROOT / "README.md").read_text(encoding="utf-8"))

    def test_documentation_links_point_at_existing_files(self):
        link = re.compile(r"\]\((?!https?://|#|mailto:)([^)#\s]+)(?:#[^)]*)?\)")
        missing = []
        documents = [*ROOT.glob("*.md"), *ROOT.glob("docs/*.md"), *ROOT.glob("evaluation/*.md"),
                     *ROOT.glob("studio/*.md"), *ROOT.glob("studio/media/*.md"),
                     *ROOT.glob("examples/*.md")]
        self.assertGreater(len(documents), 10)
        for document in documents:
            for target in link.findall(document.read_text(encoding="utf-8")):
                if not (document.parent / target).exists():
                    missing.append(f"{document.relative_to(ROOT)} -> {target}")
        self.assertEqual(missing, [])

    def test_required_documents_exist(self):
        for name in ["README.md", "CHANGELOG.md", "CONTRIBUTING.md", "docs/QUICKSTART.md",
                     "docs/USER_GUIDE.md", "docs/TROUBLESHOOTING.md", "docs/PRIVACY.md",
                     "docs/SECURITY.md", "docs/ADAPTERS.md", "docs/CLI_INTERFACE.md",
                     "docs/RELEASING.md", "evaluation/README.md", "evaluation/REPORT.md"]:
            self.assertTrue((ROOT / name).exists(), name)

    def test_readme_states_the_limits_plainly(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for phrase in ["not a security sandbox", "Python and JavaScript", "experimental"]:
            self.assertIn(phrase, readme)
        # Never claim more languages than have adapters.
        self.assertNotRegex(readme, r"(?i)supports (all|any|every) language")


if __name__ == "__main__":
    unittest.main()
