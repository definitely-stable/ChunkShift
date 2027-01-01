"""Run destructive negative controls only on a fresh copy of the small worker fixture."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from struct import pack_into, unpack_from
from tempfile import TemporaryDirectory

from . import _parse, verify
from .index import catalog, history
from .packs import Plan, crc32c, read, require


SMALL = Plan(4096, 1024)


def _copy(source, target, limit):
    target.write_bytes(read(source, limit))


def _clone(source, target, heads):
    """Select only validated pins. Never traverse or copy arbitrary fixture contents."""
    _copy(source / "ref-main.head", target / "ref-main.head", 128)
    for identity, _, _, frames in SMALL.shapes():
        name = identity.hex() + ".pack"
        _copy(source / name, target / name, 168 + 64 * frames)
    for seq, h in enumerate(heads, 1):
        parent = heads[seq - 2].catalog if 2 <= seq <= 4 else None
        packs = SMALL.count - max(0, 3 - seq)
        frames = sum(shape[-1] for shape in list(SMALL.shapes())[:packs])
        base, entries = catalog(source, h, parent, SMALL, seq, packs, frames)
        namespace = target / base.name
        namespace.mkdir(exist_ok=True)
        for name, size in [(h.generation.hex() + ".gen", 192), (h.root.hex() + ".root", 96 + 80 * packs)]:
            _copy(source / name, target / name, size)
        name = h.catalog.hex() + ".gic"
        _copy(base / name, namespace / name, 96 + 112 * len(entries))
        for entry in entries:
            name = entry.identity.hex() + ".gix"
            _copy(base / name, namespace / name, entry.size)


def _seal(data):
    data[-32:] = sha256(data[:-32]).digest()
    return bytes(data[-32:])


def run(report, fixture):
    original = read(report, 512 << 10, exact=False)
    data = _parse(original)
    require(data["budget"]["distinct"] == SMALL.distinct and data["budget"]["framesPerPack"] == SMALL.capacity
            and data.get("stage") is None, "Use the uninterrupted 4096/1024 fixture")
    verified = verify(report, fixture)
    heads = history(fixture)
    rejected = []
    with TemporaryDirectory() as temp:
        repo = Path(temp)
        _clone(fixture, repo, heads)
        report = repo / "run.json"
        report.write_bytes(original)
        head = repo / "ref-main.head"
        selected = head.read_bytes()
        require(verify(report, repo)["history"] == verified["history"], "Copy changed history")

        def reject(label, expected):
            try:
                verify(report, repo)
            except ValueError as exc:
                if expected not in str(exc):
                    raise RuntimeError(f"{label} failed for an unexpected reason: {exc}") from exc
                rejected.append(label)
            else:
                raise RuntimeError("Accepted " + label)
            finally:
                head.write_bytes(selected)
                report.write_bytes(original)

        def rebind(seq, offset, pin):
            # Propagate replacement through every generation hash, the ref and
            # external report. A stale SHA-256 must not mask a structural bug.
            changed = _parse(original)
            for i in range(seq, 6):
                gen = bytearray((repo / (heads[i - 1].generation.hex() + ".gen")).read_bytes())
                gen[offset:offset + 32] = pin
                pin = _seal(gen)
                (repo / (pin.hex() + ".gen")).write_bytes(gen)
                for phase in changed["phases"]:
                    if phase["sequence"] == i:
                        phase.update(generation=pin.hex(), root=gen[64:96].hex(), catalog=gen[96:128].hex())
                offset = 32
            ref = bytearray(selected)
            ref[64:96] = pin
            _seal(ref)
            head.write_bytes(ref)
            report.write_text(json.dumps(changed), encoding="utf-8")

        rebind(4, 32, heads[1].generation)
        reject("wrong G4 predecessor", "Generation sequence")
        rebind(5, 128, heads[3].space)
        reject("reused rebuild namespace", "new namespace")
        wrong = bytearray(selected)
        wrong[32:64] = sha256(b"archive").digest()
        _seal(wrong)
        head.write_bytes(wrong)
        reject("different ref name", "Expected main")
        root = bytearray((repo / (heads[1].root.hex() + ".root")).read_bytes())
        root[100] ^= 1
        pin = _seal(root)
        (repo / (pin.hex() + ".root")).write_bytes(root)
        rebind(2, 64, pin)
        reject("resealed G2 root digest", "Retained pack descriptor")

        # G2 must reuse the exact G1 slots. Change a stable fence inside
        # otherwise valid bounds and rebind all selected generation pins.
        namespace = repo / ("idx-" + heads[1].space.hex())
        stale = bytearray((namespace / (heads[1].catalog.hex() + ".gic")).read_bytes())
        stale[64 + 112 + 16 + 31] ^= 1
        pin = _seal(stale)
        (namespace / (pin.hex() + ".gic")).write_bytes(stale)
        rebind(2, 96, pin)
        reject("changed G2 stable suffix", "Append history")

        identity, _, _, frames = next(SMALL.shapes())
        path = repo / (identity.hex() + ".pack")
        pack = path.read_bytes()
        for label, pos, failure in [
            ("payload", 64, "logical body"), ("frame crc", 64 + 4 * frames + 16, "Fixed24"),
            ("reserved flag", 64 + 4 * frames + 22, "Fixed24"),
            ("hash binding", 64 + 28 * frames + 31, "HashIndex key"),
            ("tail crc", len(pack) - 8, "trailer")]:
            altered = bytearray(pack)
            altered[pos] ^= 1
            if label != "tail crc":
                pack_into("<I", altered, len(pack) - 92, crc32c(altered[:64], altered[64 + 4 * frames:-104]))
                pack_into("<I", altered, len(pack) - 8, crc32c(altered[-104:-8]))
            path.write_bytes(altered)
            reject(label, failure)
        ordinal = 64 + 28 * frames + 32
        for duplicate in (True, False):
            altered = bytearray(pack)
            altered[ordinal + 36:ordinal + 40] = pack[ordinal:ordinal + 4]
            if not duplicate:
                altered[ordinal:ordinal + 4] = pack[ordinal + 36:ordinal + 40]
            pack_into("<I", altered, len(pack) - 92, crc32c(altered[:64], altered[64 + 4 * frames:-104]))
            pack_into("<I", altered, len(pack) - 8, crc32c(altered[-104:-8]))
            path.write_bytes(altered)
            if duplicate:
                reject("repeated HashIndex ordinal", "Repeated physical coordinate")
            else:
                reject("swapped HashIndex ordinals", "HashIndex key")
        path.write_bytes(pack + b"\x00")
        reject("pack extension", "file type or size")
        path.write_bytes(pack)

        current = heads[-1]
        base = repo / ("idx-" + current.space.hex())
        gic = (base / (current.catalog.hex() + ".gic")).read_bytes()
        # At 4096 one segment contains the two zero locations, the other one key.
        first = 64
        n, copies, _ = unpack_from("<III", gic, first + 4)
        require(copies == 1, "Expected the fixture alternate in the first segment")
        segment_id = gic[first + 80:first + 112]
        image = (base / (segment_id.hex() + ".gix")).read_bytes()
        parent_offset = 64 + 32 * n
        owner = parent_offset + 4
        parent = unpack_from("<I", image, parent_offset)[0]
        rows = n + 1
        frame = owner + 4 * rows
        offset = frame + 4 * rows
        lanes = [(owner, 4), (frame, 4), (offset, 8), (offset + 8 * rows, 4),
                 (offset + 12 * rows, 4), (offset + 16 * rows, 4), (offset + 20 * rows, 2)]

        def bad_catalog(candidate, label, expected):
            pin = _seal(candidate)
            (base / (pin.hex() + ".gic")).write_bytes(candidate)
            rebind(5, 96, pin)
            reject(label, expected)

        def bad_segment(candidate, label, expected):
            pin = _seal(candidate)
            (base / (pin.hex() + ".gix")).write_bytes(candidate)
            updated = bytearray(gic)
            updated[first + 80:first + 112] = pin
            bad_catalog(updated, label, expected)

        changed = bytearray(gic)
        changed[32] ^= 1
        bad_catalog(changed, "catalog parent", "Catalog parent")
        changed = bytearray(gic)
        pack_into("<I", changed, first + 4, 0xFFFFFFFF)
        bad_catalog(changed, "oversized slot", "Segment budget")
        for (start, width), name in zip(lanes, ("owner", "ordinal", "offset", "raw", "stored", "crc", "codec"),
                                        strict=True):
            changed = bytearray(image)
            changed[start:start + width] = bytes([255]) * width
            bad_segment(changed, name, {"owner": "PackOrdinal", "ordinal": "FrameOrdinal"}.get(name, "Location fields"))
        changed = bytearray(image)
        changed[96:128] = image[64:96]
        bad_segment(changed, "repeated primary", "key order")
        changed = bytearray(image)
        changed[owner + 30 * rows + 32] ^= 1
        bad_segment(changed, "PackTable digest", "PackTable")
        changed = bytearray(image)
        pack_into("<I", changed, parent_offset, n)
        bad_segment(changed, "out-of-range parent", "Alternate parent")
        for swap in (False, True):
            changed = bytearray(image)
            for start, width in lanes:
                a = slice(start + width * parent, start + width * (parent + 1))
                b = slice(start + width * n, start + width * (n + 1))
                changed[b] = image[a]
                if swap:
                    changed[a] = image[b]
            bad_segment(changed, "reversed copies" if swap else "same zero owner twice", "Noncanonical alternate")
        changed = bytearray(image)
        for start, width in lanes:
            changed[start + width:start + 2 * width] = image[start:start + width]
        bad_segment(changed, "repeated coordinate", "Repeated physical coordinate")
        for name in ("sha256", "projection"):
            report.write_text(json.dumps({**data, name: "0" * 64}), encoding="utf-8")
            reject("reported " + name, "Report mismatch")
        # Synthesize a terminal receipt for this private copy to test the
        # digest and all five pins separately from generation-chain checks.
        receipt = repo / ".physical.json"
        state = dict(Directory=str(repo.absolute()), Distinct=4096, Capacity=1024, Accelerated=False,
                     Next="done", Generations=[h.generation.hex() for h in heads],
                     Packs=[sha256((repo / (key.hex() + ".pack")).read_bytes()).hexdigest()
                            for key, *_ in SMALL.shapes()], Digest=data["sha256"], Projection=data["projection"])
        terminal = dict(data, stage="queries", next="done", prepared=SMALL.count, crcBackend="portable",
                        phases=[dict(phase="resume"), data["phases"][-1]])

        def write_checkpoint():
            receipt.write_text(json.dumps(state), encoding="utf-8")
            terminal["checkpoint"] = sha256(receipt.read_bytes()).hexdigest()
            report.write_text(json.dumps(terminal), encoding="utf-8")

        write_checkpoint()
        require(verify(report, repo)["history"] == verified["history"], "Invalid synthetic receipt")
        terminal["crcBackend"] = "sse42-x64"
        write_checkpoint()
        reject("accelerated report with portable receipt", "CRC choice")
        state["Accelerated"] = True
        terminal["crcBackend"] = "unknown"
        write_checkpoint()
        reject("unknown split backend", "CRC choice")
        terminal["crcBackend"] = "portable"
        write_checkpoint()
        require(verify(report, repo)["history"] == verified["history"], "Rejected portable fallback")
        receipt.write_bytes(receipt.read_bytes() + b" ")
        reject("expired split checkpoint", "Report mismatch: checkpoint")
        state["Generations"][1] = "0" * 64
        write_checkpoint()
        reject("rebound receipt with different G2", "Report mismatch: Generations")
        receipt.unlink()
        require(verify(report, repo)["history"] == verified["history"], "Failed to restore control")
    return dict(passed=len(rejected), rejected=rejected, generation=verified["generation"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("fixture", type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.report, args.fixture), indent=2))
