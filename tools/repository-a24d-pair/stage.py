"""Stage exact historical inputs outside either checkout. No benchmark execution."""
import hashlib
import io
from pathlib import Path
import subprocess
import sys
import tarfile

SOURCE = "73dae5419327e337089e3d747ecf3c2faa52cad5"
LAB = "tools/repository-compression-lab"
NAME = "ChunkShift.Repository.CompressionLab"
PATHS = ("Directory.Build.props", "Directory.Packages.props", "src/ChunkShift",
         "src/ChunkShift.Repository", *(LAB + "/" + name for name in (
             NAME + ".csproj", "A24dCorpusGenerator.cs", "A24dPackFormat.cs",
             "CompressionA24d.cs", "ReaderOperationProfile.cs", "audit_a24d_comp002.py")))
ARCHIVE = "6a3ab8ddb71e6e2017a6fa0a72cd57ac076fe8ed2281b86aa94df925a5f06fc2"
DRIVER = "d0b3a1847e85e6a1aff184cc2971939a01abb75588b9f63c289f6bf16d38fe9d"
ENTRY = b"return await ChunkShift.Repository.CompressionLab.CompressionA24d.RunAsync(args.Single());\n"


def require(condition, label):
    if not condition:
        raise ValueError(label)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def generate(original):
    """Select line ranges from the single SHA-pinned LF file. Preserve measured paths."""
    require(sha(original) == "3690b8e6d674f3759c16f8fc8968258d932da2de5488eeb7812673701cabc3e5",
            "A2.4d input changed")
    lines = original.decode().splitlines(keepends=True)

    def keep(first, last):
        return "".join(lines[first - 1:last])

    key = "suite = suiteName, corpus = corpusName, variant = spec.Name"
    driver = (
        keep(1, 17) + keep(20, 25) + keep(27, 27) + keep(35, 88)  # C0H, Z1-L3
        + keep(118, 128)
        + "        var builds = new List<object>();\n        var observations = new List<object>();\n"
        + keep(131, 153) + keep(155, 157) + keep(165, 182)  # holdouts only
        + "                        random_sha256 = expectedRandomSha,\n"
        + keep(183, 255)
        + "                            builds.Add(new { " + key
        + ", b, mib = encMibSamples[^1], cpuMs, lastAlloc, fileSha });\n"
        + keep(256, 265)
        + keep(268, 307).replace(".cslab3", ".pack")  # retain both formats for offline audit
        + "                            observations.Add(new { " + key + ", block, m });\n"
        + keep(308, 394)
        + '                        foreach (string attrVariant in new[] { "Z1-L3" })\n'
        + keep(396, 414) + keep(519, 531)  # skip separate sweeps and repack
        + '                phase = "REPO-COMP-005", builds, observations,\n'
        + keep(533, 542) + keep(545, 549) + keep(551, 806)
    )
    require(driver.endswith(keep(551, 806)), "timed read changed")
    return driver.encode()


PREPARED = "7e3bf2a10ee45df64c6abcb89a7109b52bae7d7eacb83a423c8b9fb3f555c561"


def source_digest(dest):
    files = sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*")
                   if p.is_file() and not {"bin", "obj"}.intersection(p.relative_to(dest).parts))
    return sha("".join(f"{sha((dest / p).read_bytes())}  {p}\n" for p in files).encode())


def stage(repo, dest):
    dest.mkdir()
    raw = subprocess.check_output(["git", "-C", repo, "--no-replace-objects", "archive",
                                   "--format=tar", SOURCE, "--", *PATHS])
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        archive.extractall(dest, filter="data")
    digest = source_digest(dest)
    driver = dest / LAB / "CompressionA24d.cs"
    selected = generate(driver.read_bytes())
    print("source set", digest, "driver", sha(selected))
    require(digest == ARCHIVE and sha(selected) == DRIVER, "unrecognized source or driver")
    driver.write_bytes(selected)
    driver.with_name("Program.cs").write_bytes(ENTRY)
    require(source_digest(dest) == PREPARED, "staged source drift")


if __name__ == "__main__":
    stage(Path(sys.argv[1]), Path(sys.argv[2]))
