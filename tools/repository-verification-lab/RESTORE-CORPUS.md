# REPO-VERIFY-002 · local restore histories

Refs #139. These two bounded histories use complete files from published
sources. The restore order is prescribed for reproducibility. It does not
represent observed user activity, a full installation or a disk-cold workload.

## Reproduce offline

Use Python 3.14 and [restore_corpus.py](restore_corpus.py) in a full checkout.
The source history needs Git with `--no-lazy-fetch` and the three commits
below. The managed history only reads files from two Linux x64 SDK roots.
Each root contains `sdk/` and `templates/` and defaults to `DOTNET_ROOT`.
No SDK executable runs during materialization.

Set `sdk10` and `sdk11` to the respective roots before running the managed
command. If SDK 10.0.405 is absent, use a local copy of Microsoft's
[Linux x64 SDK archive](https://dotnet.microsoft.com/download/dotnet/10.0)
verified against its published checksum. Extract it into an empty directory
without installing it or changing the active SDK.

```sh
sdk10=$(mktemp -d)
tar -xzf dotnet-sdk-10.0.405-linux-x64.tar.gz -C "$sdk10"
sdk11="$DOTNET_ROOT"
```

The same approach works for `dotnet-sdk-11.0.101-linux-x64.tar.gz`.
The runtime alone lacks the build host and template packages. Omit
`--dataset` to build both histories in one invocation. Keep the output
outside Git. Each selected dataset directory must be new.

```sh
lab=tools/repository-verification-lab
corpus=$(mktemp -d)
python3.14 -B "$lab/restore_corpus.py" "$corpus" --dataset source
python3.14 -B "$lab/restore_corpus.py" "$corpus" --dataset managed \
  --sdk10 "$sdk10" --sdk11 "$sdk11"
sha256sum "$corpus"/*/files.tsv "$corpus"/*/provenance.json
```

## Source selection

For each ChunkShift revision, select every regular `.cs` and `.md` file of
at least 24 KiB under `benchmarks/`, `docs/architecture/`, `src/`, `tests/`
and `tools/`. Read the original Git blobs with replacement objects disabled.
Working tree changes, line ending conversion and build products have no effect.
All three commits are ancestors of `868dd10` in the #139 branch.

| Git commit in restore order | Files | Bytes | Bytes identical to earlier files |
|---|---:|---:|---:|
| `da1ea6f1277ec420896241478841b79bf6d660f3` | 37 | 1,312,008 | 0 |
| `9ff88f6ef88a2b89adfda08f789badf6b8be0a03` | 46 | 1,666,358 | 1,201,534 |
| `4f73788a7a32a93c0c09a43acc4bf3155230f287` | 59 | 2,300,359 | 1,392,430 |

## Managed selection

Each SDK contributes the 12 top-level DLLs of
`sdk/<sdk>/DotnetTools/dotnet-format/BuildHost-net472/` listed in
`BUILD_HOST`, plus both `microsoft.dotnet.common.*.nupkg` template packages
in `templates/<runtime>/`. The packages remain intact, including their
compressed entries. Seven DLLs occur byte-for-byte in both versions.
The runner determines frame boundaries and actual storage encodings.

| SDK in restore order | Runtime | SDK commit from `.version` | Files | Bytes | Bytes identical to earlier files |
|---|---|---|---:|---:|---:|
| 10.0.405 | 10.0.16 | `13555f31c663b9fca05fc48a172e8be68c334d5c` | 14 | 2,321,844 | 0 |
| 11.0.101 | 11.0.1 | `d203efbcc95e6e682202de9bfe890a1bfd20a3f9` | 14 | 2,364,191 | 493,304 |

## Restore contract and fingerprints

Each dataset has a UTF-8 `files.tsv` with LF endings and a final newline.
Its four tab-separated columns are `snapshot`, `path`, `length` and `sha256`.
The snapshot is `git-<first 12 hex digits>` or `sdk-<version>`. Paths are
relative to the revision or SDK root, sorted ordinally within each snapshot.
Replay every row in order as a separate file, including duplicates. Read
`blobs/<sha256>` using the lowercase digest and validate byte length and
SHA-256 before use. Start chunking anew at every file boundary.

`provenance.json` binds the ordered origins, inventory digest and counts.
The generator checks the entire inventory digest before writing each history.
Whole-file equality determines these unique byte counts. Cache admission
and chunk reuse are separate measurements.

| Dataset | Rows | Logical bytes | Unique files | Unique bytes |
|---|---:|---:|---:|---:|
| source | 142 | 5,278,725 | 69 | 2,684,761 |
| managed | 28 | 4,686,035 | 21 | 4,192,731 |

| File | SHA-256 |
|---|---|
| `source/files.tsv` | `5fdc5a67e2a0e88fee6773f8aaa4557f353ad21ebba776e52b49a48c54cf4ba0` |
| `source/provenance.json` | `c9a376b3ff770d90fb55eed8f202420f2763c11dd43511baf4db898124c8ce4d` |
| `managed/files.tsv` | `f58f88f18d32d6d608ef69831a882d4bb5cbe54432449d7763391dcca327c8f2` |
| `managed/provenance.json` | `c7d31162d0195b55a87c3e50df5d7f67653692f6fce6c831039a72aedc0474aa` |
