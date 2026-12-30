"""Consume a reduced, locally packed pair with the matching JIT and AOT clients."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from compose import BEFORE_IO, blob
from hosts import REPO, require, sha, write, packages

sys.path.insert(0, str(REPO / "tools/reference"))
from run_scanner_fuzz import RESOLVER, STATE


def report_isa(data):
    # Older clients predate the optional verification members and the
    # console diagnostic. Only stdout changes. Preserve all evidence lines.
    before = b"string? evidencePath = ParseEvidencePath(args);"
    diagnostic = b'''Console.WriteLine(Invariant(
    $"scanner arch={System.Runtime.InteropServices.RuntimeInformation.ProcessArchitecture} dynamic-code={System.Runtime.CompilerServices.RuntimeFeature.IsDynamicCodeSupported} avx2={System.Runtime.Intrinsics.X86.Avx2.IsSupported}"));

'''
    require(data.count(before) == 1, "unrecognized pre-API client")
    return data.replace(before, diagnostic + before)


def run(args):
    out = args.out
    out.mkdir(parents=True)
    env = dict(os.environ, NUGET_PACKAGES=str(out / "nuget"), DOTNET_NOLOGO="1")
    pair = json.loads((args.pack / "pair.json").read_bytes())
    version = pair["version"]
    expected = {"ChunkShift": version, "Blake3": pair["blake"]}
    portable = {}
    files = {}

    def invoke(log, *cmd, extra=None):
        print(*cmd, flush=True)
        with (out / "commands.jsonl").open("a", encoding="utf-8") as commands:
            print(json.dumps({"command": list(map(str, cmd)), "env": extra}), file=commands)
        with (out / (log + ".log")).open("xb") as stream:
            subprocess.run(cmd, check=True, cwd=out, env=env | (extra or {}),
                           stdout=stream, stderr=subprocess.STDOUT)

    def check_mode(log, dynamic, avx):
        arch = "X64" if args.rid.endswith("-x64") else "Arm64"
        line = f"scanner arch={arch} dynamic-code={dynamic} avx2={avx}"
        require(line in (out / f"{log}.log").read_text(encoding="utf-8").splitlines(),
                f"expected {line} in {log}")

    for name in ("global.json", "Directory.Build.props", ".editorconfig"):
        shutil.copyfile(REPO / name, out / name)
    shutil.copyfile(args.pack / "source/Directory.Packages.props", out / "Directory.Packages.props")
    invoke("sdk", "dotnet", "--info")
    for library, label in (("ChunkShift", "core"), ("ChunkShift.Patching", "patching")):
        if label == "patching":
            expected.update({"ChunkShift.Patching": version, "ZstdSharp.Port": pair["zstd"]})
        client = library + ".PackageSmoke"
        source = out / "tests" / client
        source.mkdir(parents=True)
        project = source / f"{client}.csproj"
        # The older client uses only members available in both package versions.
        revision = (BEFORE_IO if label == "core" and not pair["integrity"] else pair["revision"])
        for path in (REPO / "tests" / client).iterdir():
            if path.suffix in (".csproj", ".cs"):
                rel = path.relative_to(REPO).as_posix()
                data = blob(revision, rel)
                probe = revision == BEFORE_IO and path.name == "Program.cs"
                (source / path.name).write_bytes(report_isa(data) if probe else data)
                files[rel] = {"revision": revision, "probe": probe, "sha256": sha(source / path.name)}
        options = [project, "-m:1", "--disable-build-servers", "-p:ChunkShiftPackageVersion=" + version]
        sources = ["--source", args.pack / "feed", "--source", args.feed]

        def check_assets(mode, project_dir=source):
            assets = json.loads((project_dir / "obj/project.assets.json").read_bytes())
            compiler = {} if mode == "jit" else {
                "Microsoft.DotNet.ILCompiler": "10.0.16",
                "Microsoft.NET.ILLink.Tasks": "10.0.16",
                f"runtime.{args.rid}.Microsoft.DotNet.ILCompiler": "10.0.16",
            }
            resolved = set(assets["libraries"])
            require(resolved == {f"{name}/{v}" for name, v in (expected | compiler).items()}
                    and all(lib["type"] == "package" for lib in assets["libraries"].values()),
                    f"wrong {mode} dependencies: {resolved}")
            require({Path(p) for p in assets["packageFolders"]} == {out / "nuget"}, "unexpected smoke cache")
            write(out / f"{label}-{mode}-assets.json", assets)
            archives = {}
            for name, value in expected.items():
                key = f"{name}/{value}"
                file = f"{name}.{value}.nupkg".lower()
                path = out / "nuget" / assets["libraries"][key]["path"] / file
                digest = pair["packages"][name]["sha256"] if name in pair["packages"] else packages.PINNED[key]
                require(sha(path) == digest, f"wrong cached archive: {file}")
                archives[key] = digest
            write(out / f"{label}-{mode}-graph.json", archives)

        invoke(label + "-restore", "dotnet", "restore", *options, *sources)
        check_assets("jit")
        invoke(label + "-build", "dotnet", "build", *options, "-c", "Release", "--no-restore")
        dll = source / f"bin/Release/net10.0/{client}.dll"
        vanilla = out / (label + "-jit.txt")
        x64 = args.rid.endswith("-x64")
        for mode in (["jit", "fallback"] if x64 else ["jit"]):
            report = out / f"{label}-{mode}.txt"
            extra = {"DOTNET_EnableAVX2": "0"} if mode == "fallback" else {}
            disasm = out / f"{label}-{mode}-methods.log"
            if label == "core" and pair["dispatch"]:
                extra.update(DOTNET_JitDisasm=f"{STATE} {RESOLVER}", DOTNET_JitStdOutFile=str(disasm))
            invoke(label + "-" + mode, "dotnet", dll, "--evidence", report, extra=extra)
            require(len(report.read_bytes().splitlines()) == (8 if label == "core" else 46),
                    f"incomplete {mode} evidence")
            require(vanilla.read_bytes() == report.read_bytes(), "x64 fallback mismatch")
            if label == "core":
                expected_avx = x64 and mode == "jit"
                check_mode(label + "-" + mode, True, expected_avx)
                if pair["dispatch"]:
                    methods = disasm.read_text(encoding="utf-8")
                    require(f"Assembly listing for method {STATE}(" in methods and
                            (f"Assembly listing for method {RESOLVER}(" in methods) == expected_avx,
                            "unexpected scanner dispatch")
        if args.rid.startswith("linux-"):
            native = ["-r", args.rid, "-p:SelfContained=true", "-p:PublishTrimmed=true", "-p:PublishAot=true"]
            if args.online_compiler:
                sources += ["--source", "https://api.nuget.org/v3/index.json"]
            if args.compiler_feed:
                sources += ["--source", args.compiler_feed.resolve()]
            invoke(label + "-aot-restore", "dotnet", "restore", *options, *sources, *native)
            check_assets("aot")
            binary = out / (label + "-native")
            invoke(label + "-aot-build", "dotnet", "publish", *options, "-c", "Release",
                   "--no-restore", *native, "-o", binary)
            aot = out / (label + "-aot.txt")
            invoke(label + "-aot", binary / client, "--evidence", aot)
            require(vanilla.read_bytes() == aot.read_bytes(), "JIT/AOT mismatch")
            if label == "core":
                check_mode("core-aot", False, False)
            if label == "core" and x64 and pair["dispatch"]:
                # Build in a fresh directory to prevent incremental reuse of the
                # portable NativeAOT object after changing the instruction set.
                copy = out / "isa" / client
                copy.mkdir(parents=True)
                for path in source.iterdir():
                    if path.is_file():
                        shutil.copyfile(path, copy / path.name)
                isa = [copy / project.name, *options[1:], *native, "-p:IlcInstructionSet=avx2"]
                invoke("isa-restore", "dotnet", "restore", *isa, *sources)
                check_assets("isa", copy)
                invoke("isa-build", "dotnet", "publish", *isa, "-c", "Release", "--no-restore",
                       "-o", out / "isa-publish")
                invoke("isa", out / "isa-publish" / client, "--evidence", out / "isa.txt")
                check_mode("isa", False, True)
                require(vanilla.read_bytes() == (out / "isa.txt").read_bytes(), "AOT AVX2 mismatch")
        portable[label] = vanilla.read_text(encoding="utf-8").splitlines()
    write(out / "clients.json", files)
    write(out / "portable.json", portable)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("pack", "feed", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--rid", required=True, choices=["linux-x64", "linux-arm64", "win-x64"])
    compiler = parser.add_mutually_exclusive_group()
    compiler.add_argument("--compiler-feed", type=Path)
    compiler.add_argument("--online-compiler", action="store_true", help="allow NuGet for runtime and compiler packs")
    args = parser.parse_args()
    args.pack, args.feed, args.out = args.pack.resolve(), args.feed.resolve(), args.out.resolve()
    run(args)
