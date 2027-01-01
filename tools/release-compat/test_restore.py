"""Fail closed on stale, substituted, or incompletely qualified package graphs."""
import argparse
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from packages import BASELINE, CONFIG, TFMS, check_graph, check_restore, check_runtime, expected_graph, stage
from run import candidate_version

CANDIDATE = "0.1.2-local.1"


def restored(graphs):
    assets = {"libraries": {}, "targets": {}}
    lock = {}
    for tfm, graph in graphs.items():
        assets["targets"][tfm] = {}
        lock[tfm] = {}
        for key, (member, dependencies) in graph.items():
            package_id, number = key.split("/")
            assets["libraries"][key] = {"path": key.lower()}
            assets["targets"][tfm][key] = {
                "type": "package", "compile": {member: {}}, "runtime": {member: {}},
                "dependencies": dict(dependencies),
            }
            lock[tfm][package_id] = {"resolved": number}
    return assets, lock


class RestoreTests(unittest.TestCase):
    def test_require_the_single_declared_source_cache_and_configuration(self):
        cache = Path("isolated/cache")
        source = Path("isolated/feed")
        assets = {"packageFolders": {str(cache): {}},
                  "project": {"restore": {"configFilePaths": [str(CONFIG)], "sources": {str(source): {}}}}}
        check_restore(assets, cache, source)
        extra = deepcopy(assets)
        extra["packageFolders"]["VisualStudio/NuGetPackages"] = {}
        with self.assertRaisesRegex(ValueError, "cache"):
            check_restore(extra, cache, source)
        for key, value in (("fallbackFolders", ["VisualStudio/NuGetPackages"]),
                           ("sources", {str(source): {}, "unexpected-feed": {}}),
                           ("configFilePaths", [str(CONFIG), "user.config"]),
                           ("configFilePaths", [])):
            with self.subTest(key=key, value=value):
                bad = deepcopy(assets)
                bad["project"]["restore"][key] = value
                with self.assertRaisesRegex(ValueError, "fallback|configuration|source"):
                    check_restore(bad, cache, source)

    def test_fallback_is_exclusive_to_the_published_pair(self):
        for version in (BASELINE, CANDIDATE):
            graphs = {tfm: expected_graph(tfm, version) for tfm in TFMS}
            self.assertEqual(2, len(graphs["net8.0"]))
            self.assertEqual(4, len(graphs["net10.0"]))
            if version == BASELINE:
                self.assertEqual(graphs["net11.0"], graphs["net10.0"])
                self.assertIn("ZstdSharp.Port/0.8.8", graphs["net11.0"])
            else:
                self.assertIn("ZstdSharp.Port/0.9.1", graphs["net10.0"])
                self.assertEqual({f"ChunkShift/{version}", f"ChunkShift.Patching/{version}", "Blake3/3.1.0"},
                                 set(graphs["net11.0"]))
            assets, lock = restored(graphs)
            check_graph(assets, lock, graphs)

    def test_reject_silent_fallback_or_additional_runtime_assets(self):
        tfm = "net11.0"
        graphs = {tfm: expected_graph(tfm, CANDIDATE)}
        for field in ("compile", "runtime"):
            for name in ("ChunkShift", "ChunkShift.Patching"):
                key = f"{name}/{CANDIDATE}"
                self.assertEqual(f"lib/net11.0/{name}.dll", graphs[tfm][key][0])
                for extra in (False, True):
                    assets, lock = restored(graphs)
                    selected = assets["targets"][tfm][key][field]
                    if not extra:
                        selected.clear()
                    selected[f"lib/net10.0/{name}.dll"] = {}
                    with self.assertRaisesRegex(ValueError, f"{field} asset differs"):
                        check_graph(assets, lock, graphs)

    def test_reject_unexpected_floor_lock_or_packages(self):
        tfm = "net11.0"
        graphs = {tfm: expected_graph(tfm, CANDIDATE)}
        assets, lock = restored(graphs)
        entry = assets["targets"][tfm][f"ChunkShift.Patching/{CANDIDATE}"]
        entry["dependencies"]["ZstdSharp.Port"] = "0.9.1"
        with self.assertRaisesRegex(ValueError, "dependencies"):
            check_graph(assets, lock, graphs)
        assets, lock = restored(graphs)
        lock[tfm]["Blake3"]["resolved"] = "3.0.2"
        with self.assertRaisesRegex(ValueError, "lock"):
            check_graph(assets, lock, graphs)
        assets, lock = restored(graphs)
        assets["libraries"]["extraneous/1.0.0"] = {}
        with self.assertRaisesRegex(ValueError, "graph"):
            check_graph(assets, lock, graphs)

    def test_reject_repacked_or_substituted_archives(self):
        with tempfile.TemporaryDirectory() as work:
            feed = Path(work)
            directory = feed / "isolated"
            directory.mkdir()
            for key in ("ChunkShift/0.1.1", "ZstdSharp.Port/0.9.1", "Blake3/3.1.0"):
                (feed / (key.lower().replace("/", ".") + ".nupkg")).write_bytes(b"repacked")
                with self.assertRaisesRegex(ValueError, "archive"):
                    stage(feed, directory, key)
                with self.assertRaisesRegex(ValueError, "local candidate"):
                    stage(feed, directory, key, local=True)

    def test_reject_wrong_host_duplicate_or_stale_dll(self):
        binary = Path("bin/Consumer.dll")
        expected = {"Blake3": "digest"}
        assembly = {"name": "Blake3", "path": str(binary.with_name("Blake3.dll")), "sha256": "digest"}
        runtime = {"runtime": ".NET 11.0.1", "tfm": ".NETCoreApp,Version=v11.0", "assemblies": [assembly]}
        check_runtime("net11.0", binary, runtime, expected)
        for bad in (dict(runtime, runtime=".NET 10.0.16"),
                    dict(runtime, assemblies=[assembly, assembly]),
                    dict(runtime, assemblies=[dict(assembly, path="old/Blake3.dll")]),
                    dict(runtime, assemblies=[dict(assembly, sha256="stale")])):
            with self.assertRaises(ValueError):
                check_runtime("net11.0", binary, bad, expected)

    def test_candidate_cannot_shadow_the_control(self):
        self.assertEqual(CANDIDATE, candidate_version(CANDIDATE))
        for value in (BASELINE, "0.01.1", "0.1.1.0", "0.1.1+local", "../malformed", "1.2.3;opt=x"):
            with self.assertRaises(argparse.ArgumentTypeError):
                candidate_version(value)


if __name__ == "__main__":
    unittest.main()
