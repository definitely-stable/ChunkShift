"""Frozen package comparisons. A job executes complete reversed blocks on one host."""
from dataclasses import dataclass
from itertools import product


@dataclass(frozen=True)
class Case:
    name: str
    repeat: int
    # (display name, package graph, operation)
    arms: tuple[tuple[str, str, str], ...]
    # (base, candidate) in observable order
    comparisons: tuple[tuple[str, str], ...]
    suites: tuple[str, ...] = ("blake",)


def same(work, count, lanes, *, sha=False, comparisons=None):
    if comparisons is None:
        comparisons = tuple((lanes[0], candidate) for candidate in lanes[1:])
    return Case(work, count, tuple((lane, lane, work) for lane in lanes), comparisons,
                ("blake", "sha") if sha else ("blake",))


def definitions(group, tfm, selected):
    if group == "hash":
        for work, count in (("create-file256", 2), ("strict-file256", 2), ("scan-file64", 8)):
            yield same(work, count, ("h0", "os"), sha=True)
    elif group == "scanner":
        for work, count in (("scan-file64", 8), ("scan-mem16", 32), ("scan-eight", 2),
                            ("create-file256", 2), ("scan-4k", 32768),
                            ("scan-file256", 2), ("create-file64", 8)):
            yield same(work, count, ("os", "oa", "ns", "na"),
                       comparisons=(("os", "ns"), ("oa", "na"), ("os", "oa"), ("ns", "na")),
                       sha=work not in ("scan-file256", "create-file64", "scan-4k"))
    elif group == "dispatch":
        for work, count in (("scan-mem16", 32), ("scan-file64", 8), ("scan-eight", 2),
                            ("create-file256", 2), ("scan-4k", 32768)):
            yield same(work, count, ("scalar", selected), sha=True)
    elif group == "clear":
        for work, count in (("scan-4k", 32768), ("scan-empty", 131072), ("scan-file64", 8)):
            yield same(work, count, ("na", "full", "touched"))
    elif group == "hygiene":
        lanes = (selected, "wipeall", "wipeprefix")
        for op in ("direct", "strict", "scan"):
            small, empty = (32768, 131072) if op == "scan" else (4096, 8192)
            for source, count in (("4k", small), ("empty", empty), ("file64", 8)):
                yield same(f"{op}-{source}", count, lanes)
        yield same("wrapped-file64", 8, lanes)
    elif group in ("writer", "small", "encoder"):
        lanes = {"writer": ("na", "b"), "small": ("b", "c"), "encoder": (selected, "b", "c")}[group]
        pairs = ((selected, "b"), ("b", "c"), (selected, "c")) if group == "encoder" else None
        for work, count in (("create-tree", 1), ("create-file256", 2), ("create-file384", 1),
                            ("create-file256-plain", 2), ("create-empty", 2048)):
            yield same(work, count, lanes, comparisons=pairs, sha=work in ("create-tree", "create-file256"))
    elif group == "verify":
        for size in ("file256", "eight"):
            yield Case(size, 2,
                       (("strict", selected, f"strict-{size}"), ("wrapped", selected, f"wrapped-{size}"),
                        ("direct", selected, f"direct-{size}")),
                       (("strict", "direct"), ("strict", "wrapped"), ("wrapped", "direct")),
                       ("blake", "sha"))
    elif group == "workers":
        for size in ("file256", "eight"):
            yield Case(size, 2,
                       (("seq", "na", f"wrapped-{size}"), ("one", "w1", f"direct-{size}"),
                        ("two", "w2", f"direct-{size}"), ("four", "na", f"direct-{size}")),
                       (("seq", "one"), ("seq", "two"), ("seq", "four"), ("one", "two"), ("two", "four")))
    elif group == "pair":
        for work, count in (("create-file256", 2), ("scan-file64", 8), ("strict-file256", 2),
                            ("create-tree", 1), ("manifest-file384", 1024), ("reader-file384", 1024)):
            yield same(work, count, ("published", selected), sha=work in ("create-file256", "strict-file256"))
    elif group == "patch" and tfm == "net10.0":
        for work, count in (("plan", 2048), ("make-delta", 1), ("make-self", 2),
                            ("apply-delta", 8), ("apply-self", 8)):
            yield same(work, count, ("published", selected))
    else:
        raise ValueError(f"unknown group / TFM: {group}/{tfm}")


def schedule(spec):
    cases = list(definitions(spec["group"], spec["tfm"], spec["selected"]))
    for case in cases:
        for suite, block in product(case.suites, range(spec["n"])):
            arms = case.arms if block % 2 == 0 else case.arms[::-1]
            for order, (label, lane, work) in enumerate(arms):
                yield dict(case=case.name, suite=suite, block=block, order=order, arm=label, lane=lane,
                           work=work, repeat=case.repeat)
