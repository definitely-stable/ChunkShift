"""Linux child-process cuts, two writers and independent byte checks for #145."""

from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from test_v1_section_oracle import image as envelope
from test_v1_segment_oracle import catalog, segment
from v1_scale import DLL, require
from v1_segment_oracle import compare
from v1_vectors import encode


def run(cmd, root, *args):
    return json.loads(subprocess.check_output(["dotnet", DLL, "index-" + cmd, root, *args], timeout=15))


def read_head(root):
    data = (root / "index.head").read_bytes()
    require(len(data) == 72 and data[:8] == b"CSIHED01" and data[40:] == sha256(data[:40]).digest(),
            "Invalid local ref after process exit")
    return data[8:40].hex()


def check():
    raw = encode("raw", 2, bytes(32), [(b"", None), (b"abc", None)])
    zstd = encode("zstd", 2, b"B" * 32, [(b"abc", bytes.fromhex("28b52ffd2003190000616263")),
                                        (b"", bytes.fromhex("28b52ffd2000010000"))])
    blake = encode("blake", 1, b"C" * 32, [(b"abc", None)])
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp)
        paths = [base / f"{i}.pack" for i in range(3)]
        for path, obj in zip(paths, (raw, zstd, blake), strict=True):
            path.write_bytes(bytes.fromhex(obj["packHex"]))

        # Assemble both independent images before calling the product writer.
        entry, image = segment(2, [raw, zstd])
        manifest = catalog([entry])
        pin = manifest[-32:].hex()
        other = base / "independent"
        other.mkdir()
        (other / (entry.digest.hex() + ".gix")).write_bytes(image)
        (other / (pin + ".gic")).write_bytes(manifest)
        require(run("verify", other, pin)["rows"] == 4, "C# rejected independent bytes")
        root = base / "origin"
        require(run("rebuild", root, *paths[1::-1])["catalog"] == pin, "Catalog digest")
        for path in other.iterdir():
            require((root / path.name).read_bytes() == path.read_bytes(), "Wire bytes differ")
        require(compare(root / (pin + ".gic"), paths[:2])["locations"] == 4, "Oracle projection")

        # No split files in the recovery destination. The same independently
        # constructed GIC and GIX must be embedded byte for byte.
        sections = base / "sections"
        recovered = run("e2-rebuild", sections, "4", *paths[1::-1])
        container = envelope([(entry, image)])
        name = sha256(container[:64]).hexdigest()
        require(recovered == dict(catalog=pin, pin=name, bytes=len(container), packs=2, rows=4, sections=1)
                and list(sections.iterdir()) == [sections / (name + ".e2")]
                and (sections / (name + ".e2")).read_bytes() == container, "E2 rebuild differs")

        for i, rejected in enumerate((("1", *paths[:2]), ("4", *paths), ("4", paths[0], paths[0]))):
            dest = base / f"rejected-{i}"
            failure = subprocess.run(["dotnet", DLL, "index-e2-rebuild", dest, *rejected],
                                     timeout=15, capture_output=True)
            require(failure.returncode == 1 and not failure.stdout and failure.stderr.startswith(b"index-e2-rebuild:")
                    and not list(dest.iterdir()), "Rejected E2 recovery leaked an image or failed uncleanly")

        left, right, third = [run("rebuild", root, path)["catalog"] for path in paths]
        require(run("advance", root, left)["advanced"], "Initial advance")
        parent = run("delta", root, left, right)["catalog"]
        alternative = run("delta", root, left, third)["catalog"]
        race = shutil.copytree(root, base / "race")
        writers = [subprocess.Popen(["dotnet", DLL, "index-advance", race, candidate], stdout=subprocess.PIPE)
                   for candidate in (parent, alternative)]
        replies = [json.loads(p.communicate(timeout=15)[0]) for p in writers]
        require(all(p.returncode == 0 for p in writers) and sum(r["advanced"] for r in replies) == 1, "CAS race")
        winner = read_head(race)
        require([r["catalog"] for r in replies if r["advanced"]] == [winner], "Winner mismatch")
        loser = third if winner == parent else right
        rebased = run("delta", race, winner, loser)["catalog"]
        require(run("advance", race, rebased)["advanced"], "Rebase")
        require(compare(race / (rebased + ".gic"), paths)["locations"] == 5, "Rebase projection")

        require(run("advance", root, parent)["advanced"], "Layered parent")
        control = shutil.copytree(root, base / "control")
        target = run("compact-probe", control, parent, "none")
        after = target["catalog"]
        require(target["outputs"] == 2 and after != parent and read_head(control) == after, "Control")
        cuts = []
        for obj in ("gix1", "gix2", "gic", "head"):
            for point in ("Staged", "Installed"):
                cut = obj + "-" + point
                work = shutil.copytree(root, base / cut)
                status = subprocess.run(["dotnet", DLL, "index-compact-probe", work, parent, cut], timeout=15)
                require(status.returncode == 73, f"{cut}: cut was not reached")
                visible = read_head(work)
                require(visible == (after if cut == "head-Installed" else parent), f"{cut}: torn transition")
                for identity in {parent, visible}:
                    result = compare(work / (identity + ".gic"), paths[:2])
                    require(result["locations"] == 4, f"{cut}: missing location")
                if visible == parent:
                    require(run("compact-probe", work, parent, "none")["catalog"] == after, f"{cut}: retry")
                require(read_head(work) == after and run("verify", work, after)["rows"] == 4, f"{cut}: final")
                cuts.append(cut)
        return dict(cuts=cuts, fixtureCatalog=pin, fixtureSegment=entry.digest.hex(),
                    layered=parent, compacted=after, raceWinners=1, rebasedLocations=5)


if __name__ == "__main__":
    print(json.dumps(check(), indent=2))
