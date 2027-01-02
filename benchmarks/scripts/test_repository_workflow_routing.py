#!/usr/bin/env python3
"""Guard the dependency-scoped Repository workflow routes (no YAML dependency)."""

import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"
ROUTED = (
    "repository-anchor-capability.yml",
    "repository-anchor-lease-lifetime.yml",
    "repository-anchor-parent-eio.yml",
    "repository-anchor-postinstall.yml",
    "repository-anchor-preack.yml",
    "repository-anchor-preinstall.yml",
    "repository-anchor-temp-eio.yml",
    "repository-directory-eio.yml",
    "repository-ext4-read-eio.yml",
    "repository-integrated-crash.yml",
    "repository-integrated-directory-eio.yml",
    "repository-integrated-fsync-eio.yml",
    "repository-integrated-pack-admission.yml",
    "repository-integrated-pack-appearance.yml",
    "repository-integrated-pack-instability.yml",
    "repository-integrated-pack-live-ack-cuts.yml",
    "repository-integrated-pack-live-ack.yml",
    "repository-integrated-pack-native-eio.yml",
    "repository-integrated-pack-negatives.yml",
    "repository-integrated-pack-observation.yml",
    "repository-integrated-pack-process-cuts.yml",
    "repository-integrated-pack-retained-eio.yml",
    "repository-integrated-pack-retained-instability.yml",
    "repository-integrated-pack-retained-namespace.yml",
    "repository-integrated-pack-second-eio.yml",
    "repository-integrated-readback-eio.yml",
    "repository-ledger-fsync-eio.yml",
    "repository-ledger-process-termination.yml",
    "repository-ledger-readback-eio.yml",
    "repository-live-source-lease.yml",
    "repository-native-aot.yml",
    "repository-native-enospc.yml",
    "repository-private-ledger.yml",
    "repository-reconciliation-namespace.yml",
    "repository-reconciliation-negative.yml",
    "repository-reconciliation-process.yml",
    "repository-reconciliation-read-eio.yml",
    "repository-reconciliation-second-eio.yml",
    "repository-reconciliation-unstable.yml",
    "repository-recovery-source.yml",
)
CORE_PATH = "src/ChunkShift/**"
REPO_PATH = "src/ChunkShift.Repository/**"
SHARED_PATH = "src/*"


def pull_request_paths(path):
    # The guarded workflows use the same explicit YAML list in pull_request.
    # Fail on changes to that representation instead of silently skipping a test.
    text = path.read_text(encoding="utf-8")
    match = re.search(r"(?m)^  pull_request:\n(?:^    [^\n]*\n)*?^    paths:\n((?:^      - [^\n]+\n)+)", text)
    if match is None:
        raise ValueError(f"missing explicit pull_request paths in {path.name}")
    paths = [line.removeprefix("      - ").strip().strip("'\"") for line in match[1].splitlines()]
    if len(set(paths)) != len(paths) or any(path.startswith("!") for path in paths):
        raise ValueError(f"duplicate or negative path filter in {path.name}")
    return set(paths)


def project_closure(projects):
    """Follow literal ProjectReference entries; fail closed for unresolved inputs."""
    seen = set()
    pending = list(projects)
    while pending:
        path = pending.pop().resolve()
        path.relative_to(ROOT)
        if path in seen:
            continue
        seen.add(path)
        for item in ET.parse(path).getroot().iter("ProjectReference"):
            relative = item.attrib["Include"].replace("\\", "/")
            if "$" in relative or "*" in relative or ";" in relative:
                raise ValueError(f"review dynamic reference {relative} in {path}")
            pending.append(path.parent / relative)
    return {path.relative_to(ROOT).as_posix() for path in seen}


class RepositoryWorkflowRoutingTests(unittest.TestCase):
    def test_scoped_workflows_keep_core_repo_shared_and_manual_routes(self):
        self.assertEqual(40, len(ROUTED))
        self.assertEqual(len(ROUTED), len(set(ROUTED)))
        for name in ROUTED:
            with self.subTest(workflow=name):
                path = WORKFLOWS / name
                routes = pull_request_paths(path)
                self.assertIn(CORE_PATH, routes)
                self.assertIn(REPO_PATH, routes)
                self.assertIn(SHARED_PATH, routes)
                self.assertNotIn("src/**", routes)
                self.assertNotIn("src/ChunkShift.Cli/**", routes)
                self.assertNotIn("src/ChunkShift.Patching/**", routes)
                self.assertIn(f".github/workflows/{name}", routes)
                self.assertRegex(path.read_text(encoding="utf-8"), r"(?m)^  workflow_dispatch:")

    def test_generation_verification_covers_core_and_build_configuration(self):
        routes = pull_request_paths(WORKFLOWS / "repository-generation-verification.yml")
        self.assertTrue({CORE_PATH, REPO_PATH, SHARED_PATH, "Directory.*.props",
                         "Directory.Build.targets", "global.json", "NuGet.config",
                         "NuGet.Config", "nuget.config"} <= routes)

    def test_path_guard_rejects_missing_duplicate_or_negative_routes(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "workflow.yml"
            for body in ("", "      - 'src/ChunkShift/**'\n      - 'src/ChunkShift/**'\n",
                         "      - 'src/ChunkShift/**'\n      - '!src/ChunkShift/**'\n"):
                with self.subTest(body=body):
                    path.write_text("on:\n  pull_request:\n    paths:\n" + body, encoding="utf-8")
                    with self.assertRaises(ValueError):
                        pull_request_paths(path)

    def test_project_reference_closure_still_matches_source_scope(self):
        # If a lab gains a new production ProjectReference, update the routes
        # before narrowing the associated qualification workflow.
        projects = [ROOT / path for path in (
            "tools/repository-crash-lab/ChunkShift.Repository.CrashLab.csproj",
            "tools/repository-native-aot-probe/ChunkShift.Repository.NativeAotProbe.csproj",
            "tools/repository-pack-lab/ChunkShift.Repository.PackLab.csproj",
            "tools/repository-gap-lab/ChunkShift.Repository.GapLab.csproj",
            "tools/repository-overlap-lab/ChunkShift.Repository.OverlapLab.csproj",
            "tools/repository-verification-lab/ChunkShift.Repository.VerificationLab.csproj",
            "tests/ChunkShift.Repository.Tests/ChunkShift.Repository.Tests.csproj",
        )]
        expected = {"src/ChunkShift/ChunkShift.csproj", "src/ChunkShift.Repository/ChunkShift.Repository.csproj"}
        for project in projects:
            with self.subTest(project=project.name):
                self.assertEqual(expected | {project.relative_to(ROOT).as_posix()}, project_closure([project]))


if __name__ == "__main__":
    unittest.main()
