"""Synthetic schedule controls over retained 009 response shapes. No service or .NET."""

import asyncio
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import struct
import unittest
from unittest.mock import AsyncMock, Mock, patch

import audit
import shaped
import shaped_audit as review


def synthetic():
    base = review.reference()
    fixture = base["fixture"]
    payload = audit.logical()
    wire = review.pack_bytes(fixture, payload)
    meta = {Path(r["key"]).suffix: "0" * 64 for r in base["cells"][0]["direct"][:7]}
    head = (struct.pack("<8sHH4xQ8x", b"CSREF001", 1, 96, 1) + sha256(b"main").digest() +
            bytes.fromhex(fixture["head"]))
    meta[".head"] = sha256(head + sha256(head).digest()).hexdigest()
    files = ("SHAPED.md Program.cs shaped.py shaped_audit.py origin.py audit.py run.py "
             "ChunkShift.Repository.StaticLab.csproj ChunkShift.Repository.PackLab.dll "
             "ChunkShift.Repository.dll ChunkShift.dll").split()
    data = dict(fixture=fixture, metadata=meta, inputs=dict.fromkeys(files, "1" * 64), dirty=False,
                machine="x86_64", delayNs=20_000_000, bodyRate=8 << 20, quantum=32768, cells=[],
                nginx=base["nginx"], version=base["version"], issues=[13, 148], revision="a" * 40,
                run="REPO-REMOTE-014/RUN-20270101-001-aaaaaaa-linux-x64", origin=[])
    now = 0
    for ix, src in enumerate((0, 1, 2, 2, 1, 0)):
        prototype = deepcopy(base["cells"][src])
        client = prototype["client"]
        count = client["reads"][0]["requests"]
        row = dict(mode=client["mode"], start=now, gets=[], charges=[], client=client, files=[])
        for read in client["reads"]:
            read.update(firstVerifiedTicks=3_000_000, longestWaitTicks=3_100_000, restoreTicks=12000000)
            row["files"].append(read["digest"])
        for i, orig in enumerate(prototype["direct"]):
            if i == 7 + count:
                now += 1_500_000_000
            key = Path(orig["key"]).suffix
            # The first pair is simultaneous. All body writes share one serial resource.
            simultaneous = count > 1 and i in (8, 10 + count)
            start = row["gets"][-1]["arrival"] if simultaneous else now
            g = dict(connection=orig["connection"], key=key, size=orig["size"], code=orig["code"],
                     ranges=orig["ranges"], match="e" * 64 if orig["conditional"] else "",
                     tag="e" * 64, span="", content=orig["content"], arrival=start,
                     forward=start + 20000000, headers=start + 20010000)
            if key == ".pack":
                parts = audit.intervals(g)
                if len(parts) == 1:
                    a, b = parts[0]
                    g["span"] = f"bytes {a}-{b}/{fixture['physical']}"
                else:
                    g["content"] += "; boundary=00000000000000000001"
                g["body"] = sha256(review.pack_body(g, wire, fixture["physical"])).hexdigest()
            else:
                g["body"] = meta[key]
            row["gets"].append(g)
            now = max(now, g["headers"])
            left = g["size"]
            while left:
                size = min(32768, left)
                end = now + (size * 10**9 + 8388607) // 8388608
                row["charges"].append([i, size, now, now, end, end])
                now = end
                left -= size
            orig["connection"] += 4 * ix
            data["origin"].append(orig)
        now += 3_000_000_000
        row["end"] = now
        data["cells"].append(row)
    data["elapsedNs"] = now
    return data


class ShapedTests(unittest.TestCase):
    def test_control(self):
        review.check(synthetic())

    def test_recorded_binaries_and_replay(self):
        root = Path(__file__).resolve().parents[2] / "docs/research/results/data"
        plain = json.loads((root / "REPO-REMOTE-009-20270102-002/run-003.json").read_bytes())
        pins = [review.ORIGINAL, "9fcaa36481ee29fe6e888a8dd0e742c03cc52d2018bddeb12d388ee6a1b6aeb6"]
        for serial, pin in enumerate(pins, 1):
            path = root / "REPO-REMOTE-014-20270102-001" / f"run-{serial:03}.json"
            raw = path.read_bytes()
            self.assertEqual(sha256(raw).hexdigest(), pin)
            review.replay(path)
            data = json.loads(raw)
            self.assertEqual(len(data["inputs"]), 13)
            for name, digest in plain["inputs"].items():
                if not name.endswith("/README.md"):
                    self.assertEqual(data["inputs"][name], digest)
            if serial == 1:
                # The historical exception is restricted to the exact file.
                with self.assertRaisesRegex(ValueError, "missing audit clock"):
                    review.acquisition(data)

    def test_whole_job_precedes_first_key(self):
        data = synthetic()
        read = data["cells"][1]["client"]["reads"][0]
        # One 32 KiB slice fits, but the complete joined body does not.
        read.update(firstVerifiedTicks=500_000, longestWaitTicks=500_000)
        with self.assertRaisesRegex(ValueError, "impossible progress"):
            review.check(data)

    def test_pin_is_outside_restore(self):
        data = synthetic()
        join = data["cells"][1]
        # Long enough to include the final metadata delay, short enough for
        # the weaker envelope that starts at arrival of the last ref GET.
        span = join["gets"][8]["arrival"] - join["gets"][6]["arrival"]
        join["client"]["reads"][0]["restoreTicks"] = span // 100
        with self.assertRaisesRegex(ValueError, "reader exceeds"):
            review.check(data)

    def test_acquisition_envelope(self):
        data = dict(started="2027-01-02T00:00:00+00:00", ended="2027-01-02T00:01:40+00:00",
                    run="REPO-REMOTE-014/RUN-20270102-001-aaaaaaa-linux-x64",
                    elapsedNs=94_000_000_000, auditedNs=100_000_000_000)
        review.acquisition(data)
        for key, value in (("auditedNs", data["auditedNs"] + 1), ("auditedNs", data["elapsedNs"] - 1),
                           ("ended", "2027-01-02T00:01:40.000001+00:00"), ("ended", data["started"]),
                           ("started", "2027-01-02T00:00:00")):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                review.acquisition({**data, key: value})
        del data["auditedNs"]
        with self.assertRaises(ValueError):
            review.acquisition(data)

    def test_collection_deadline(self):
        data = synthetic()
        # Insert a pause between clients, preserving every relative interval.
        last = data["cells"][-1]
        late = 90_000_000_001 - last["end"]
        for key in ("start", "end"):
            last[key] += late
        for request in last["gets"]:
            for key in ("arrival", "forward", "headers"):
                request[key] += late
        for charge in last["charges"]:
            charge[2:] = [t + late for t in charge[2:]]
        data["elapsedNs"] = last["end"]
        with self.assertRaisesRegex(ValueError, "timeout"):
            review.check(data)

    def test_reject(self):
        data = synthetic()
        cells = data["cells"]
        first = cells[0]
        read = first["client"]["reads"][0]
        gets, charges = first["gets"], first["charges"]
        other = next(i for i, c in enumerate(charges) if c[0] == 8)
        bad = charges[other].copy()
        bad[2] -= 1
        bad[3] -= 1
        mutations = [
            ("negative", read, "firstVerifiedTicks", -1),
            ("order", read, "longestWaitTicks", read["firstVerifiedTicks"] - 1),
            ("too long", read, "longestWaitTicks", read["restoreTicks"] + 1),
            ("overlapping waits", read, "longestWaitTicks", read["restoreTicks"]),
            ("first", read, "firstVerifiedTicks", 1),
            ("finish", read, "restoreTicks", read["longestWaitTicks"]),
            ("other pass", read, "restoreTicks", 40_000_000),
            ("recharge", first, "charges", charges + [charges[-1]]),
            ("missing", first, "charges", charges[:-1]),
            ("shared", charges, other, bad),
            ("early", charges[0], 4, charges[0][4] - 1),
            ("latency", gets[0], "forward", gets[0]["forward"] - 1),
            ("credit", charges[0], 1, charges[0][1] - 1),
            ("queue", charges[0], 2, -1),
            ("clock", first, "start", -1),
            ("peak", first["client"], "PeakConcurrency", 1),
            ("overlap", cells[1], "start", cells[1]["start"] - 1),
            ("validator", gets[7], "tag", "0" * 64),
            ("span", gets[7], "span", gets[7]["span"] + "0"),
            ("body", gets[7], "body", "a" * 64),
            ("nginx", data["origin"][7], "size", gets[7]["size"] + 1),
            ("output", first["files"], 1, "0" * 64),
            ("ref", data["fixture"], "head", "f" * 64),
            ("gap", cells[1]["client"]["reads"][0], "Fetched", 2097229),
            ("conditional", gets[9], "match", "a" * 64),
            ("concurrent", gets[9], "arrival", gets[7]["arrival"]),
            ("duplicate", data, "origin", data["origin"] + [data["origin"][0]]),
            ("limit", data, "bodyRate", 16 << 20),
            ("missing cell", data, "cells", cells[:-1]),
            ("order of cells", data, "cells", cells[1:] + cells[:1]),
            ("metadata", data["metadata"], ".csm", "b" * 64),
            ("mime", cells[2]["gets"][7], "content", "multipart/byteranges; boundary=00000000000000000002"),
        ]
        for name, obj, key, replacement in mutations:
            with self.subTest(case=name):
                original = obj[key]
                obj[key] = replacement
                try:
                    with self.assertRaises(ValueError):
                        review.check(data)
                finally:
                    obj[key] = original


class RelayTest(unittest.IsolatedAsyncioTestCase):
    async def test_unmodified_keep_alive(self):
        request = b"GET /ref-main.head HTTP/1.1\r\nHost: localhost\r\n\r\n"
        reply = (b'HTTP/1.1 200 OK\r\nETag: "a"\r\nContent-Length: 3\r\n'
                 b"Content-Type: application/octet-stream\r\n\r\nabc")
        incoming, origin = asyncio.StreamReader(), asyncio.StreamReader()
        for stream, raw in ((incoming, request), (origin, reply)):
            stream.feed_data(raw * 2)
            stream.feed_eof()
        up, down = Mock(drain=AsyncMock()), Mock(drain=AsyncMock())
        row = dict(gets=[], charges=[])
        relay = shaped.Relay(1234, {"/ref-main.head": ".head"}, row, 0)
        with patch("shaped.asyncio.open_connection", return_value=(origin, up)), patch("shaped.until"):
            await relay.connection(incoming, down)
        self.assertEqual([x.args[0] for x in up.write.call_args_list], [request, request])
        self.assertEqual(b"".join(x.args[0] for x in down.write.call_args_list), reply * 2)
        self.assertEqual([x[:2] for x in row["charges"]], [[0, 3], [1, 3]])


if __name__ == "__main__":
    unittest.main()
