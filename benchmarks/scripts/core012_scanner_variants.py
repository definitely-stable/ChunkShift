#!/usr/bin/env python3
"""Build a scanner-only diagnostic variant in a disposable copy of the source tree.

CORE011-SCAN-002/003/005. No ISA, hashing, API or project settings are changed.
Only the frozen LF inputs below are accepted. Run once per clean copy.
"""

import argparse
import difflib
import hashlib
import json
from pathlib import Path

CHUNKING = Path("src/ChunkShift/Chunking")
KERNEL = CHUNKING / "ChunkingKernel.cs"
STATE = CHUNKING / "ChunkBoundaryState.cs"
BASE = "4a7ffea36137d0c04a7ebb6372f7ecfded7e7b8c"
ORIGINAL = {
    KERNEL: "4f1e66a3fef59d4d2a52f52dcc79c747940ac81323727f1ab495db1505f1c391",
    STATE: "83162a37961a431fc52906f0e69cf78ea5d91f9f90650136ecdf1b701a9f4835",
    CHUNKING / "FastCdcAvx2.cs": "a7dcc42e9a9c8d12cde78d7867c110652e5a36b0af1c592e3b178b0426812d88",
}
# Independent checks against the parent of #615 and the parent of #624.
OLD_IO = "66eee2b0b053dbd3c992fa4fd1d5923c870bc52c9799542aefad774dd498824b"  # 4bdcad9
SCALAR = "10aa41da453663f018c796df45b3c1361aa88daaccb93cb109bdfcddace731a5"  # 4954d58
IOS = ("old", "new")
CUTS = ("scalar", "auto")
CLEARS = ("none", "full", "touched")


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def replace_once(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f"scanner anchor drift: {before!r}")
    return text.replace(before, after)


def old_io(kernel):
    kernel = replace_once(kernel, "IoBufferSize = 256 * 1024;", "IoBufferSize = 64 * 1024;")
    start = kernel.index("        // of space is left (A1-F05).")
    end = kernel.index("        byte[] buffer = ArrayPool<byte>.Shared.Rent(bufferCapacity);")
    result = kernel[:start] + """        // of space is left (A1-F05). A pending chunk is always shorter than the
        // profile maximum, so a buffer of at least that size always has room.
        // Small profiles get two read buffers' worth, so several chunks share a
        // buffer and reads stay at the full read size instead of shrinking to
        // the space left after each cut.
        int bufferCapacity = Math.Max(chunkCapacity, 2 * IoBufferSize);
""" + kernel[end:]
    if sha(result) != OLD_IO:
        raise ValueError("I/O baseline differs from the pre-#615 kernel")
    return result


def scalar(state):
    # Remove the AVX2-only prefix and retain the two existing scalar fallbacks,
    # leaving process-wide ISA support (in particular the hash backend) alone.
    state = replace_once(state, "using System.Runtime.Intrinsics.X86;\n\n", "")
    start = state.index("        if (Avx2.IsSupported && index < source.Length)")
    state = state[:start] + state[state.index("\n        if (chunkLength < fastCdc.Target)", start) + 1:]
    for _ in range(2):
        start = state.index("            if (Avx2.IsSupported && end - index")
        fallback = state.index("                for (int i = index; i < end; i++)", start)
        end = state.index("\n            }\n", fallback)
        body = "\n".join(line.removeprefix("    ") for line in state[fallback:end].splitlines())
        state = state[:start] + body + state[end + len("\n            }"):]
    if sha(state) != SCALAR:
        raise ValueError("scalar baseline differs from the pre-#624 state")
    return state


def clearing(kernel, policy):
    release = "            ArrayPool<byte>.Shared.Return(buffer);"
    if policy == "full":
        return replace_once(kernel, release, "            ArrayPool<byte>.Shared.Return(buffer, clearArray: true);")
    if policy == "touched":
        size = "        const int readSize = IoBufferSize;"
        kernel = replace_once(kernel, size, size + "\n        int highWater = 0;")
        # A stream may fill the entire destination, then report a short read or
        # throw. The high-water mark cannot decrease at buffer compaction.
        read = "                int read = await source"
        kernel = replace_once(kernel, read,
                              "                highWater = Math.Max(highWater, checked(filled + requested));\n" + read)
        return replace_once(kernel, release, "            buffer.AsSpan(0, highWater).Clear();\n" + release)
    if policy != "none":
        raise ValueError("unknown clearing policy")
    return kernel


def generate(root, io="new", cut="auto", clear="none"):
    if io not in IOS or cut not in CUTS or clear not in CLEARS:
        raise ValueError("unknown scanner factor")
    root = root.resolve(strict=True)
    inputs = {}
    for path, digest in ORIGINAL.items():
        target = root / path
        if target.resolve(strict=True) != target or target.stat().st_nlink != 1:
            raise ValueError(f"expected a private, unlinked copy of {path}")
        data = target.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"frozen scanner source SHA drift: {path}")
        inputs[path] = data.decode("utf-8")

    # Complete all guards and transformations before writing either target.
    outputs = dict(inputs)
    if io == "old":
        outputs[KERNEL] = old_io(inputs[KERNEL])
    if cut == "scalar":
        outputs[STATE] = scalar(inputs[STATE])
    outputs[KERNEL] = clearing(outputs[KERNEL], clear)
    diff = []
    for path, text in outputs.items():
        if text != inputs[path]:
            name = path.as_posix()
            diff.extend(difflib.unified_diff(inputs[path].splitlines(True), text.splitlines(True),
                                             "a/" + name, "b/" + name))
            (root / path).write_bytes(text.encode("utf-8"))
    return {
        "schema": "chunkshift.core012.scanner-variants.v1",
        "sourcePin": BASE,
        "factors": {"io": io, "cut": cut, "clear": clear},
        "files": {p.as_posix(): {"originalSha256": ORIGINAL[p], "variantSha256": sha(outputs[p])}
                  for p in ORIGINAL},
        "diff": "".join(diff),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--io", choices=IOS, default="new")
    parser.add_argument("--cut", choices=CUTS, default="auto")
    parser.add_argument("--clear", choices=CLEARS, default="none")
    args = parser.parse_args()
    print(json.dumps(generate(args.root, args.io, args.cut, args.clear), sort_keys=True))
