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
TFMS = ("net8.0", "net10.0")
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


def check_restore(assets, cache):
    restore = assets["project"]["restore"]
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


def stage(feed, directory, key):
    filename = key.lower().replace("/", ".") + ".nupkg"
    matches = [p for p in feed.iterdir() if p.name.lower() == filename]
    require(len(matches) == 1, f"need one {filename} in {feed}")
    path = directory / filename
    shutil.copyfile(matches[0], path)
    if key in PINNED:
        require(sha(path) == PINNED[key], f"{key} archive differs from nuget.org control")
    return path


def build(root, feed, pair_feed, version, blake, zstd, *,
          sources=(SOURCE / "Program.cs", SOURCE / "ApplyChecks.cs")):
    """Both transitive dependencies must resolve exactly as declared."""
    source = root / "feed"
    app = root / "app"
    cache = root / "cache"
    source.mkdir(parents=True)
    app.mkdir()
    for path in (SOURCE / "Consumer.csproj", *sources):
        shutil.copyfile(path, app / path.name)
    # The .NET 10 SDK can require 8.x targeting packs when restoring offline.
    for pattern in ("microsoft.netcore.app.ref.8.*.nupkg", "microsoft.aspnetcore.app.ref.8.*.nupkg",
                    "microsoft.windowsdesktop.app.ref.8.*.nupkg"):
        for package in feed.glob(pattern):
            shutil.copyfile(package, source / package.name)
    versions = {"ChunkShift": version, "ChunkShift.Patching": version,
                "Blake3": blake, "ZstdSharp.Port": zstd}
    packages = {}
    for package_id, number in versions.items():
        key = f"{package_id}/{number}"
        package = stage(pair_feed if package_id.startswith("ChunkShift") else feed, source, key)
        packages[key] = package
    write(root / "packages.json", {k: sha(v) for k, v in packages.items()})

    common = [app / "Consumer.csproj", "-m:1", f"-p:PairVersion={version}",
              "-p:ImportDirectoryBuildProps=false", "-p:ImportDirectoryBuildTargets=false",
              "-p:ImportDirectoryPackagesProps=false"]
    dotnet(root / "restore.log", "restore", *common, "--configfile", CONFIG, "--packages", cache,
           "--source", source, "--no-http-cache")
    dotnet(root / "build.log", "build", *common, "--no-restore", "-c", "Release",
           "-p:UseSharedCompilation=false")
    assets = json.loads((app / "obj/project.assets.json").read_bytes())
    lock = json.loads((app / "packages.lock.json").read_bytes())["dependencies"]
    check_restore(assets, cache)
    require(set(assets["libraries"]) == set(packages), "package graph differs")
    expected = {}
    for tfm in TFMS:
        graph = assets["targets"][tfm]
        names = {"ChunkShift", "Blake3"} if tfm == "net8.0" else set(versions)
        require(set(graph) == {f"{i}/{versions[i]}" for i in names}, f"unexpected graph for {tfm}")
        expected[tfm] = {}
        for key, entry in graph.items():
            package_id, number = key.split("/")
            require(entry["type"] == "package", f"{key} is not a package")
            require(lock[tfm][package_id]["resolved"] == number, f"{key} lock differs")
            if package_id == "ChunkShift":
                require(entry["dependencies"] == {"Blake3": blake}, f"{key} dependencies differ")
            if package_id == "ChunkShift.Patching":
                require(entry["dependencies"] == {"Blake3": blake, "ChunkShift": version,
                                                  "ZstdSharp.Port": zstd}, f"{key} dependencies differ")
            cached = cache / assets["libraries"][key]["path"] / packages[key].name
            require(sha(cached) == sha(packages[key]), f"stale {key} in cache")
            member, = entry["runtime"].keys()
            with zipfile.ZipFile(packages[key]) as archive:
                expected[tfm][Path(member).stem] = hashlib.sha256(archive.read(member)).hexdigest()
    return expected


def check_runtime(tfm, binary, runtime, expected):
    require(runtime["tfm"] == ".NETCoreApp,Version=v" + tfm[3:], "wrong TFM")
    observed = {}
    for assembly in runtime["assemblies"]:
        name = assembly["name"]
        require(Path(assembly["path"]) == binary.with_name(name + ".dll"), f"unexpected path for {name}")
        observed[name] = assembly["sha256"]
    require(observed == expected and len(observed) == len(runtime["assemblies"]),
            f"loaded DLLs differ from {tfm} package assets")
