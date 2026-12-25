"""File-backed manifest command snapshots must never affect general iterators."""
import os
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.helpers import SRC
from omnic import verify_api as api
from omnic.adapters.verify_observers import RuntimeMissing


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class ManifestCommandScope(unittest.TestCase):
    def groups(self):
        fixtures = SRC / "omnic" / "verify" / "selftest"
        return [dict(id=k, left=fixtures / "pair.py", right=fixtures / "pair.mjs",
                     cases=[dict(id="x", function="floor_div", args=[3, 2])])
                for k in ("first", "second")]

    def test_file_manifest_looks_up_commands_once_but_checks_all_paths(self):
        groups = self.groups()
        with patch.object(api, "observer_for", wraps=api.observer_for) as lookup:
            result = api._groups(api._StaticManifestGroups(groups))
            self.assertEqual(list(result), ["first", "second"])
            self.assertEqual(lookup.call_count, 2)
        groups[-1]["right"] = Path("absent-manifest-observer.mjs")
        with self.assertRaisesRegex(api.UsageError, "second.*does not exist"):
            api._groups(api._StaticManifestGroups(groups))

    def test_replay_lookup_is_fresh_between_calls(self):
        groups = api._StaticManifestGroups(self.groups())
        self.assertEqual(api.replay_case(groups, "second", "x")["status"], "same")
        with patch.dict(os.environ, {"PATH": ""}):
            with self.assertRaisesRegex(RuntimeMissing, "first.*Node.js"):
                api.replay_case(groups, "second", "x")

    def test_generic_iterable_can_change_runtime_between_yields(self):
        def changes():
            first, second = self.groups()
            yield first
            os.environ["PATH"] = ""
            yield second
        with patch.dict(os.environ, {}):
            with self.assertRaisesRegex(RuntimeMissing, "second.*Node.js"):
                api._groups(changes())
