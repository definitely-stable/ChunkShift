"""Restore from isolated flat sources and trace every loaded package DLL."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import zipfile

SOURCE = Path(__file__).resolve().parent
REPO = SOURCE.parents[1]
CONFIG = SOURCE / "NuGet.Isolated.config"
BASELINE = "0.1.1"
TFMS = ("net8.0", "net10.0", "net11.0")
# Exact nupkg archives, including signatures. Only the local build is variable.
PINNED = {
    "ChunkShift/0.1.1": "7075f2f58b88bfbe58517c26afd6a5cc195ec95849824ef156da54353264a00b",
    "ChunkShift.Patching/0.1.1": "4351f251a00602c9cf5c8f2b793e828ca850db86e61a7791b499817c777ef978",
    "Blake3/3.0.2": "64382975941d1639a3c9dd7b31474537b5b5c8bfd30a2ba535c8e79fe3d44b86",
    "Blake3/3.1.0": "1c112424135c4edf8bb77dea655ac65d60ab0d635b3fd056c778c57b5aafa0d5",
    "ZstdSharp.Port/0.8.8": "f6797192deebf4535f0601c2273e750da0c02062e30a3e4a3c4011b9ac22403a",
    "ZstdSharp.Port/0.9.1": "41620b6ef74e5e474cb73799081636324c668ab58fd126986a769a3b5e1479f6",
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


def check_restore(assets, cache, source):
    restore = assets["project"]["restore"]
    require({Path(p) for p in restore["sources"]} == {source}, "unexpected package source")
    require({Path(p) for p in assets["packageFolders"]} == {cache}, "unexpected package cache")
    require(not restore.get("fallbackFolders"), "unexpected fallback package folder")
    require([Path(p) for p in restore["configFilePaths"]] == [CONFIG], "unexpected NuGet configuration")


def dotnet(log, *args):
    command = ["dotnet", *map(str, args)]
    print(*command, flush=True)
    with (log.parent / "commands.jsonl").open("a", encoding="utf-8") as commands:
        print(json.dumps(command), file=commands)
    with log.open("x", encoding="utf-8") as output:
        subprocess.run(command, cwd=REPO, check=True, stdout=output, stderr=subprocess.STDOUT)


def stage(feed, directory, key, *, local=False):
    filename = key.lower().replace("/", ".") + ".nupkg"
    matches = [p for p in feed.iterdir() if p.name.lower() == filename]
    require(len(matches) == 1, f"need one {filename} in {feed}")
    path = directory / filename
    shutil.copyfile(matches[0], path)
    if local:
        require(key.split("/")[0] in {"ChunkShift", "ChunkShift.Patching"} and key not in PINNED,
                f"{key} cannot be a local candidate")
    else:
        require(key in PINNED and sha(path) == PINNED[key], f"{key} archive differs from nuget.org control")
    return path


def expected_graph(tfm, version):
    """Select the exact published fallback and current target, independently of NuGet."""
    require(tfm in TFMS, f"unsupported TFM {tfm}")
    published = version == BASELINE
    asset_tfm = "net10.0" if published and tfm == "net11.0" else tfm
    blake = "3.0.2" if published else "3.1.0"
    graph = {
        f"ChunkShift/{version}": (f"lib/{asset_tfm}/ChunkShift.dll", {"Blake3": blake}),
        f"Blake3/{blake}": ("lib/net8.0/Blake3.dll", {}),
    }
    if tfm != "net8.0":
        dependencies = {"ChunkShift": version, "Blake3": blake}
        if asset_tfm == "net10.0":
            zstd = "0.8.8" if published else "0.9.1"
            dependencies["ZstdSharp.Port"] = zstd
            graph[f"ZstdSharp.Port/{zstd}"] = ("lib/net9.0/ZstdSharp.dll", {})
        graph[f"ChunkShift.Patching/{version}"] = (f"lib/{asset_tfm}/ChunkShift.Patching.dll", dependencies)
    return graph


def check_graph(assets, lock, expected):
    require(set(assets["targets"]) == set(lock) == set(expected), "unexpected target frameworks")
    keys = {key for graph in expected.values() for key in graph}
    require(set(assets["libraries"]) == keys, "package graph differs")
    for tfm, graph in expected.items():
        target = assets["targets"][tfm]
        require(set(target) == set(graph), f"unexpected graph for {tfm}")
        require(set(lock[tfm]) == {key.split("/")[0] for key in graph}, f"unexpected lock for {tfm}")
        for key, (member, dependencies) in graph.items():
            package_id, number = key.split("/")
            entry = target[key]
            require(entry["type"] == "package", f"{key} is not a package")
            require(lock[tfm][package_id]["resolved"] == number, f"{key} lock differs")
            require(entry.get("dependencies", {}) == dependencies, f"{tfm}/{key} dependencies differ")
            require(assets["libraries"][key]["path"] == key.lower(), f"{key} cache path differs")
            for kind in ("compile", "runtime"):
                require(list(entry.get(kind, {})) == [member], f"{tfm}/{key} {kind} asset differs")


def build(root, feed, pair_feed, version, tfms):
    """Keep local candidates separate from the exact published archives."""
    source = root / "feed"
    app = root / "app"
    cache = root / "cache"
    source.mkdir(parents=True)
    app.mkdir()
    for name in ("Consumer.csproj", "Program.cs", "ApplyChecks.cs"):
        shutil.copyfile(SOURCE / name, app / name)
    # SDK 11 can require earlier targeting packs when restoring offline.
    references = {}
    for family in ("netcore", "aspnetcore", "windowsdesktop"):
        for major in (8, 10):
            for package in feed.glob(f"microsoft.{family}.app.ref.{major}.*.nupkg"):
                shutil.copyfile(package, source / package.name)
                references[package.name] = sha(source / package.name)
    write(root / "references.json", references)

    graphs = {tfm: expected_graph(tfm, version) for tfm in tfms}
    packages = {}
    for key in sorted({key for graph in graphs.values() for key in graph}):
        local = version != BASELINE and key.split("/")[0] in {"ChunkShift", "ChunkShift.Patching"}
        packages[key] = stage(pair_feed if local else feed, source, key, local=local)
    write(root / "packages.json", {k: sha(v) for k, v in packages.items()})

    common = [app / "Consumer.csproj", "-m:1", f"-p:PairVersion={version}",
              "-p:ImportDirectoryBuildProps=false", "-p:ImportDirectoryBuildTargets=false",
              "-p:ImportDirectoryPackagesProps=false", "-p:BuildInParallel=false"]
    if len(tfms) == 1:
        common.append(f"-p:TargetFrameworks={tfms[0]}")
    dotnet(root / "restore.log", "restore", *common, "--configfile", CONFIG, "--packages", cache,
           "--source", source, "--no-http-cache")
    assets = json.loads((app / "obj/project.assets.json").read_bytes())
    lock = json.loads((app / "packages.lock.json").read_bytes())["dependencies"]
    check_restore(assets, cache, source)
    check_graph(assets, lock, graphs)

    for key, package in packages.items():
        cached = cache / key.lower() / package.name
        require(sha(cached) == sha(package), f"stale {key} in cache")
    expected = {}
    selected = {}
    for tfm, graph in graphs.items():
        expected[tfm] = {}
        selected[tfm] = {}
        for key, (member, _) in graph.items():
            with zipfile.ZipFile(packages[key]) as archive:
                digest = hashlib.sha256(archive.read(member)).hexdigest()
            expected[tfm][Path(member).stem] = digest
            selected[tfm][key] = {"member": member, "sha256": digest}
        dotnet(root / f"build-{tfm}.log", "build", *common, "--no-restore", "-c", "Release", "-f", tfm,
               "-p:UseSharedCompilation=false")
    write(root / "selected-assets.json", selected)
    return expected


def check_runtime(tfm, binary, runtime, expected):
    require(runtime["tfm"] == ".NETCoreApp,Version=v" + tfm[3:], "wrong TFM")
    require(runtime["runtime"].startswith(f".NET {tfm[3:]}."), "wrong runtime")
    observed = {}
    for assembly in runtime["assemblies"]:
        name = assembly["name"]
        require(Path(assembly["path"]) == binary.with_name(name + ".dll"), f"unexpected path for {name}")
        observed[name] = assembly["sha256"]
    require(observed == expected and len(observed) == len(runtime["assemblies"]),
            f"loaded DLLs differ from {tfm} package assets")
