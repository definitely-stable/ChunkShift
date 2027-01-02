"""Independent stdlib replay of the bounded REPO-REMOTE-012 TCP trace."""

import argparse
import copy
from hashlib import sha256
import json
from pathlib import Path
from struct import pack


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def crc(data):
    value = 0xFFFFFFFF
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ ((value & 1) * 0x82F63B78)
    return value ^ 0xFFFFFFFF


def digest(data):
    return sha256(data).hexdigest()


def fixture():
    """Construct the complete one-frame wire image from the published profile."""
    check(crc(b"123456789") == 0xE3069283, "CRC32C control")
    identity = sha256(b"progress-v1").digest()
    body = bytes((37 * i + 11) & 255 for i in range(8192))
    header = pack("<8sHHHH32s16x", b"CSHPACK1", 1, 64, 2, 0, identity)
    directory = pack("<QIIIHH", 64, 8192, 8192, crc(body), 0, 0)
    index = sha256(body).digest() + bytes(4)
    footer = pack(
        "<8sIIQQQQQII", b"CSHPKFT1", 1, crc(header + directory + index), 8192, 8256, 24, 8280, 36, 0, 0
    )
    trailer = pack("<8sQIHHQ", b"CSHPKTR1", 8316, 64, 1, 0, 8420)
    image = header + body + directory + index + footer + trailer + pack("<I4x", crc(footer + trailer))
    changed = image[:64] + bytes([image[64] ^ 1]) + image[65:]
    return identity, body, image, changed


def ticks(value):
    check(type(value) is int and 0 <= value < 2**63, "invalid clock value")
    return value


def audit(rows):
    identity, body, image, corrupt = fixture()
    cases = [("baseline", 0)]
    for code in (429, 503):
        cases.extend((mode, code) for mode in ("recover", "watchdog", "cancel"))
    cases.append(("corrupt", 0))
    check(len(rows) == len(cases) + 1, "case count")
    header = rows[0]
    check(
        header["Kind"] == "fixture"
        and header["Bytes"] == len(image)
        and header["Key"] == digest(body)
        and header["Id"] == identity.hex()
        and header["Pack"] == digest(image),
        "fixture identity",
    )
    check(
        ticks(header["Frequency"]) > 0 and header["Processors"] == 1 and header["Runtime"].startswith("10."),
        "execution profile",
    )
    summary = []
    for row, (mode, code) in zip(rows[1:], cases, strict=True):
        check((row["Kind"], row["Code"]) == (mode, code), "case order")
        sent = corrupt if mode == "corrupt" else image
        check(row["Image"] == digest(sent), "served representation")
        stops = mode in ("watchdog", "cancel")
        status = [code, code if stops else 206] if code else [206]
        check(row["WatchdogSeconds"] == (4 if mode == "watchdog" else 60), "watchdog policy")
        requests, attempts = row["Requests"], row["Attempts"]
        check(
            len(requests) == len(attempts) == row["Calls"] == len(status) and row["Retries"] == len(status) - 1,
            "wire or application count",
        )
        check(row["ReceivedBytes"] == (0 if stops else len(body)), "response bytes")
        check(ticks(row["Bound"]) <= ticks(row["Entered"]), "transport entry")
        previous = row["Entered"]
        for n, (request, attempt, expected) in enumerate(zip(requests, attempts, status, strict=True), 1):
            check(request["Number"] == attempt["Number"] == n, "attempt order")
            check(
                request["Line"] == "GET /pack HTTP/1.1"
                and request["Range"] == "bytes=64-8255"
                and request["Match"] == '"progress-v1"',
                "request identity",
            )
            check(
                request["Status"] == expected and request["RetryAfter"] == (30 if stops and n == 2 else 0),
                "reply",
            )
            check(
                attempt["Outcome"] == ("Success" if expected == 206 else "Throttle")
                and attempt["Parts"] == attempt["Concurrency"] == 1
                and attempt["Limit"] == (1 if code else 2),
                "attempt classification",
            )
            check(
                previous <= ticks(request["At"]) <= ticks(attempt["At"])
                and ticks(attempt["Duration"]) <= attempt["At"] - previous + 1,
                "attempt timeline",
            )
            previous = attempt["At"]

        if mode == "cancel":
            check(previous <= ticks(row["Signal"]) <= ticks(row["TransportEnd"]), "caller signal")
        else:
            check(row["Signal"] is None, "spurious cancellation")
        check(row["TransportCancelled"] is stops, "transport cancellation")
        check(previous <= ticks(row["TransportEnd"]) <= ticks(row["End"]), "return timeline")
        outcome = {"watchdog": "timeout", "cancel": "caller", "corrupt": "integrity"}.get(mode, "ok")
        check(row["Outcome"] == outcome, "terminal outcome")
        metrics = [row[k] for k in ("Unique", "Frames", "Ranges", "VerifiedBytes")]
        if outcome == "ok":
            verified, first = ticks(row["FirstVerified"]), ticks(row["FirstWrite"])
            check(metrics == [1, 1, 1, len(body)], "verified frame counts")
            # Internal start is between outer origin and binding. Allow
            # one 100 ns tick for conversion of independent durations.
            check(
                row["TransportEnd"] <= first <= row["End"]
                and verified <= first + 1
                and verified + row["Bound"] + 1 >= row["TransportEnd"],
                "verification timeline",
            )
            output = body[17:8165]
        else:
            check(
                row["FirstVerified"] is None and row["FirstWrite"] is None and metrics == [None] * 4,
                "false progress",
            )
            first, output = row["End"], b""
        check(
            row["Writes"] == int(outcome == "ok")
            and row["Bytes"] == len(output)
            and row["Output"] == digest(output),
            "sink",
        )
        summary.append(
            dict(
                case=mode,
                code=code,
                terminal=outcome,
                firstVerified=row["FirstVerified"],
                noVisibleProgress=first,
                terminalAt=row["End"],
                fromThrottle=first - attempts[0]["At"] if code else None,
                untilRetry=requests[1]["At"] - attempts[0]["At"] if code else None,
            )
        )
    return summary


def mutations(rows):
    # Recheck semantics directly, bypassing any archive digest guard.
    edits = {
        "pack": (0, lambda r: r.update(Pack=r["Key"])),
        "wire": (1, lambda r: r["Requests"][0].update(Range="bytes=81-8228")),
        "body": (1, lambda r: r.update(ReceivedBytes=8148)),
        "output": (2, lambda r: r.update(Output=r["Image"])),
        "pin": (2, lambda r: r["Requests"][1].update(Match='"other"')),
        "status": (2, lambda r: r["Requests"][0].update(Status=503)),
        "early": (2, lambda r: r.update(FirstWrite=r["TransportEnd"] - 1)),
        "verified": (2, lambda r: r.update(FirstVerified=r["End"] + 2)),
        "retry": (3, lambda r: r.update(Retries=0)),
        "extra": (3, lambda r: r["Requests"].append(r["Requests"][1])),
        "watchdog": (3, lambda r: r.update(WatchdogSeconds=60)),
        "timer": (3, lambda r: r.update(Outcome="caller")),
        "signal": (4, lambda r: r.update(Signal=None)),
        "late": (4, lambda r: r.update(TransportEnd=r["End"] + 1)),
        "order": (5, lambda r: r["Requests"][1].update(At=r["Attempts"][0]["At"] - 1)),
        "classifier": (5, lambda r: r["Attempts"][0].update(Outcome="Transient")),
        "slots": (5, lambda r: r["Attempts"][1].update(Limit=2)),
        "delay": (6, lambda r: r["Requests"][1].update(RetryAfter=0)),
        "cancel": (7, lambda r: r.update(TransportCancelled=False)),
        "success": (8, lambda r: r.update(Outcome="ok")),
        "leak": (8, lambda r: r.update(Writes=1)),
        "unchanged": (8, lambda r: r.update(Image=rows[0]["Pack"])),
    }
    for label, (index, edit) in edits.items():
        broken = copy.deepcopy(rows)
        edit(broken[index])
        try:
            audit(broken)
        except ValueError:
            continue
        raise ValueError(f"missed control {label}")
    return list(edits)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--mutate", action="store_true")
    args = parser.parse_args()
    with args.trace.open("rb") as stream:
        raw = stream.read(65537)
    check(len(raw) <= 65536, "trace size")
    rows = [json.loads(line) for line in raw.splitlines()]
    result = dict(traceSha256=digest(raw), ticksPerSecond=10_000_000, rows=audit(rows))
    if args.mutate:
        result["rejected"] = mutations(rows)
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
