"""Cross-check all three observations against the original G1 source."""
from hashlib import sha256
import json
import re
from pathlib import Path
import sys

import compare
import reverse
from compare import read, require


def code_shape(disassembly):
    # Diagnostic for the recorded x64 JIT. Block numbers can change across
    # runtimes. Only compare mnemonics after inspecting the branch layout.
    summary = []
    for method in disassembly.split("; Assembly listing for method "):
        if "DisplayClass" not in method.partition("\n")[0] or "<ValidateView>b__0" not in method:
            continue
        blocks = re.split(r"^G_M000_IG\d+:.*$", method, flags=re.MULTILINE)
        if len(blocks) <= 37 or "Coverage:Defer" not in blocks[20]:
            continue
        groups = {}
        for name, ids in (("throughMapAndCommonTail", [*range(1, 21), 34, 37]),
                          ("overflowBody", range(26, 34))):
            lines = (blocks[index].splitlines() for index in ids)
            mnemonics = "\n".join(" ".join(line.split()[0] for line in block
                                            if line.strip() and not line.startswith(";")) for block in lines)
            groups[name] = dict(count=len(mnemonics.split()), sha256=sha256(mnemonics.encode()).hexdigest())
        summary.append(groups)
    return summary


def capture(folder):
    warm = folder / "warm"
    order = (warm / "order.txt").read_text().splitlines()
    output = (warm / "rows.jsonl").read_bytes().splitlines()
    rows = [dict(assembly=k, warmup=i < 2, raw=json.loads(raw), rawSha256=sha256(raw).hexdigest())
            for i, (k, raw) in enumerate(zip(order, output, strict=True))]
    return dict(rows=rows, codeShape=code_shape((warm / "validation.asm").read_text()),
                driverSha256=sha256((warm / "PairedProbe.dll").read_bytes()).hexdigest(),
                disassemblySha256=sha256((warm / "validation.asm").read_bytes()).hexdigest())


def check(record):
    compare.check(record)
    reverse.check(record["reverse"], record)
    require(record["assemblies"]["worker"] != record["assemblies"]["core"])
    model = record["model"]
    warm = record["diagnostic"]["rows"]
    require("".join(row["assembly"] for row in warm) == "ABABBABAAB")
    for i, row in enumerate(warm):
        raw = row["raw"]
        r = raw["result"]
        require(row["warmup"] == (i < 2) and raw["mode"] == "admit" and raw["map"] == 16 * 1024**2 + 8)
        require(all(raw[k] == model[k] for k in ("generation", "root", "catalog")))
        require(r["decoded"] == 4 * model["locations"] and r["inherited"] == 0)
        require(r["peakRss"] <= 1 << 30 and r["imageBytes"] == r["parsedBytes"] == model["imageBytes"])
    for block in (record["runs"][:12], record["reverse"]):
        for i in range(0, len(block), 2):
            pair = block[i:i + 2]
            allocations = {r["assembly"]: r["raw"]["result"]["allocatedBytes"] for r in pair}
            savings = allocations["A"] - allocations["B"]
            if pair[0]["raw"]["map"] == 16 * 1024**2:
                require(abs(savings - 450_000 * 104) < 128 * 1024)
            else:
                require(abs(savings) < 128 * 1024)
    print("Opposite orders, diagnostic pins, coverage counters and allocation effect verified.")


if __name__ == "__main__":
    path = Path(sys.argv[1])
    if path.is_file():
        data = read(path)
    else:
        data = read(path / "comparison.json")
        data.update(reverse=read(path / "reverse.json"), diagnostic=capture(path))
    check(data)
