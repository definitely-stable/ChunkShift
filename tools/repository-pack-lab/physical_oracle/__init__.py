"""Independent, read-only qualification of a completed repo-physical fixture."""

import json
import os
from hashlib import sha256
from pathlib import Path
from time import perf_counter, process_time

from .index import history, main_ref, verify_index
from .packs import Plan, read, require, verify_packs


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"Duplicate JSON field {key!r}")
        result[key] = value
    return result


def _parse(data):
    record = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
    require(isinstance(record, dict), "Expected a JSON record")
    return record


def _match(record, expected):
    require(isinstance(record, dict), "Missing record")
    for field, value in expected.items():
        require(field in record and type(record[field]) is type(value) and record[field] == value,
                f"Report mismatch: {field}")


def _summary(seq, head, slots, members):
    tables = sum(s.packs for s in slots)
    return dict(sequence=seq, generation=head.generation.hex(), root=head.root.hex(), catalog=head.catalog.hex(),
                locations=sum(m.frames for m in members), packs=len(members), packBytes=sum(m.descriptor[2] for m in members),
                space=head.space.hex(), index=dict(catalogBytes=96 + 112 * len(slots), segments=len(slots),
                                                  deltas=sum(s.level == 0 for s in slots), keys=sum(s.keys for s in slots),
                                                  extras=sum(s.copies for s in slots), indexBytes=sum(s.size for s in slots),
                                                  packTableRows=tables, packTableBytes=76 * tables))


def _phases(report, states, split):
    expected = [("resume", 0), ("queries", 5)] if split else [
        ("create", 0), ("publish", 1), ("appendRace", 3), ("priorReaders", 1), ("compact", 4), ("baseline", 4),
        ("recover", 5), ("verifyProjection", 5), ("verifyPacks", 5), ("history", 5), ("queries", 5)]
    for phase, (name, seq) in zip(report["phases"], expected, strict=True):
        _match(phase, {"phase": name})
        if not seq:
            require(phase.get("generation") is None, "Unexpected phase pin")
            continue
        state = states[seq - 1]
        _match(phase, {k: v for k, v in state.items() if k not in ("space", "index")})
        if name in ("recover", "publish"):
            _match(phase["detail"], state["index"])
        if name in ("appendRace", "compact"):
            _match(phase["detail"]["index"], state["index"])
        if name == "appendRace":
            _match(phase["detail"], {"rebases": 1})
        if name == "baseline":
            _match(phase["detail"], {"projection": report["projection"]})


def _queries(report, plan):
    expected = [dict(operation="open")]
    for value in (0, 0, plan.distinct):
        expected.append(dict(operation="point", value=value, matches=0 if value else 2))
    for count in (1000, 10_000, 1_000_000):
        if count <= plan.distinct:
            expected.append(dict(operation="batch", count=count, matches=count + 1 - (count - 1) // 17))
    for actual, query in zip(report["queries"], expected, strict=True):
        _match(actual, query)


def _receipt(directory, report, plan, states, blocks):
    data = read(directory / ".physical.json", 512 << 10, exact=False)
    _match(report, dict(stage="queries", next="done", checkpoint=sha256(data).hexdigest(), prepared=plan.count))
    receipt = _parse(data)
    _match(receipt, dict(Directory=str(directory.absolute()), Distinct=plan.distinct, Capacity=plan.capacity,
                         Next="done", Packs=[b.digest.hex() for b in blocks],
                         Generations=[s["generation"] for s in states], Projection=report["projection"],
                         Digest=report["sha256"]))
    accelerated = receipt.get("Accelerated")
    backend = report.get("crcBackend")
    # Opt-in may fall back on a host without hardware support. A portable
    # request can never have selected an accelerated implementation.
    require(type(accelerated) is bool and
            (backend == "portable" or accelerated and backend in ("sse42-x64", "sse42", "arm64-crc", "arm-crc")),
            "Invalid CRC choice")


def verify(report_path: Path, directory: Path, report_sha256=None):
    """Check all selected physical images, using only the two profile integers for the expected source."""
    start, cpu = perf_counter(), process_time()
    raw = read(report_path, 512 << 10, exact=False)
    digest = sha256(raw).hexdigest()
    require(report_sha256 is None or digest == report_sha256, "Report SHA-256")
    report = _parse(raw)
    budget = report["budget"]
    plan = Plan(budget["distinct"], budget["framesPerPack"])
    _match(budget, dict(locations=plan.distinct + 1, packs=plan.count, packBytes=plan.pack_bytes,
                        maxSegmentLocations=plan.rows))
    split = report.get("stage") is not None
    if split:
        _match(report, dict(stage="queries", next="done"))
    else:
        require(report.get("next", "done") == "done" and report.get("checkpoint") is None and
                not (directory / ".physical.json").exists(), "Incomplete or mismatched fixture")
    # Inventory is an extra rejection check. It never selects any pins or pack identities.
    with os.scandir(directory) as entries:
        require(sum(entry.name.endswith(".pack") for entry in entries) == plan.count, "Physical pack inventory")
    heads = history(directory)
    require(heads[-1].generation.hex() == report["phases"][-1]["generation"], "Reported G5")
    blocks, logical = verify_packs(directory, plan)
    _match(report, dict(restoredBytes=4 * plan.distinct, sha256=logical))
    pack_cpu = process_time() - cpu
    witness, catalogs = verify_index(directory, heads, plan, blocks)
    _match(report, dict(projection=witness))
    states = [_summary(i, h, slots, blocks[:plan.count - max(0, 3-i)])
              for i, (h, slots) in enumerate(zip(heads, catalogs, strict=True), 1)]
    _phases(report, states, split)
    _queries(report, plan)
    if split:
        _receipt(directory, report, plan, states, blocks)
    require(main_ref(directory) == heads[-1].generation, "Head changed during replay")
    selected = [s for group in catalogs[2:] for s in group]
    read_bytes = sum(s.size for s in selected)
    bounds = plan.bounds()
    require(read_bytes <= bounds["segmentReadUpperBytes"], "Exceeded planned GIX reads")
    return dict(validation="physical-oracle-v1", sourceReportSha256=digest, checkpoint=report.get("checkpoint"),
                sha256=logical, projection=witness, generation=states[-1]["generation"], root=states[-1]["root"],
                catalogSha256=states[-1]["catalog"], rows=plan.distinct + 1, locations=plan.distinct + 1,
                segments=len(catalogs[-1]), segmentsDecoded=len(selected), segmentBytesRead=read_bytes,
                maxSegmentBytesRead=max(s.size for s in selected), history=states, bounds=bounds,
                packCpuSeconds=pack_cpu, cpuSeconds=process_time() - cpu, elapsedSeconds=perf_counter() - start)
