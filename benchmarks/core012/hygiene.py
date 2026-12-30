"""Generate raw-buffer return controls only in the reviewed package snapshot."""
from pathlib import Path
import re

from pack import variants

VERIFIER = Path("src/ChunkShift/Manifest/CsmIntegrityVerifier.cs")
RELEASE = re.compile(r"^( +)(_?buffers)\.Return\((buffer|previous|probe)\);$", re.MULTILINE)


def verifier(source, policy):
    if policy not in ("full", "touched"):
        raise ValueError("unrecognized return policy")
    expected = [("buffers", "buffer"), ("buffers", "previous"),
                ("buffers", "probe"), ("_buffers", "buffer")]
    if [(owner, name) for _, owner, name in RELEASE.findall(source)] != expected:
        raise ValueError("unexpected verifier buffer owners")
    if policy == "full":
        return RELEASE.sub(r"\1\2.Return(\3, clearArray: true);", source)

    def wipe(match):
        indent, _, name = match.groups()
        bound = "1" if name == "probe" else "touched"
        reset = f"{indent}touched = 0;\n" if name == "previous" else ""
        return f"{indent}{name}.AsSpan(0, {bound}).Clear();\n{reset}{match[0]}"

    source = RELEASE.sub(wipe, source)
    replace = variants.replace_once
    for spaces in (8, 12):
        line = " " * spaces + "byte[]? buffer = null;"
        source = replace(source, "\n" + line, "\n" + line + "\n" + " " * spaces + "int touched = 0;")

    # The upper bound must cover every possible write, even if a partial
    # read, cancellation or exception prevents a complete range from arriving.
    owner = "[NotNull] ref byte[]? current,"
    source = replace(source, owner, owner + "\n        ref int touched,")
    for item in ("completed", "last"):
        before = f"EnsureBuffer(ref buffer, {item}, buffers);"
        source = replace(source, before, f"EnsureBuffer(ref buffer, ref touched, {item}, buffers);\n"
                         f"                    touched = Math.Max(touched, {item}.Bytes > RangeBytes\n"
                         f"                        ? PieceBytes : checked((int){item}.Bytes));")

    # Positional reads choose their branch using the actual array length.
    # An oversized array can admit a long record in a single ReadRangeAsync.
    branch = "                        if (range.Bytes > buffer.Length)"
    return replace(source, branch,
                   "                        touched = Math.Max(touched, range.Bytes > buffer.Length\n"
                   "                            ? Math.Min(PieceBytes, buffer.Length) : checked((int)range.Bytes));\n"
                   + branch)


def apply(root, policy):
    kernel = root / variants.KERNEL
    check = root / VERIFIER
    scan = kernel.read_text(encoding="utf-8")
    if variants.sha(scan) != variants.OLD_IO:
        raise ValueError("expected original I/O")
    verify = verifier(check.read_text(encoding="utf-8"), policy)
    kernel.write_bytes(variants.clearing(scan, policy).encode("utf-8"))
    check.write_bytes(verify.encode("utf-8"))
