using System.Buffers.Binary;
using System.Security.Cryptography;
using ChunkShift.Primitives;

namespace ChunkShift.Repository.LocalityLab;

internal sealed record WorkloadSuiteData(
    string WorkloadId,
    string Description,
    HashSuiteId HashSuite,
    string CorpusDigestHex,
    LogicalVersionManifest[] Versions,
    Dictionary<ChunkObjectKey, byte[]> ChunkPayloads);

/// <summary>
/// Deterministic multi-version workload generator using real Core FastCDC
/// (<c>fastcdc.gear.chunkshift.v1.64k</c>) across both BLAKE3 and SHA-256.
/// </summary>
internal static class WorkloadGenerator
{
    internal static readonly string[] AllWorkloadIds =
    [
        "game-pak",
        "app-bundle",
        "db-vm-image",
        "high-churn-mix",
        "incompressible-ctrl",
    ];

    internal static async Task<WorkloadSuiteData> GenerateAsync(
        string workloadId,
        HashSuiteId hashSuite,
        int versionCount,
        int baseSizeBytes,
        CancellationToken cancellationToken = default)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(workloadId);
        ArgumentNullException.ThrowIfNull(hashSuite);
        ArgumentOutOfRangeException.ThrowIfLessThan(versionCount, 2);
        ArgumentOutOfRangeException.ThrowIfLessThan(baseSizeBytes, 256 * 1024);

        string description = workloadId switch
        {
            "game-pak" => "Game PAK/asset archive with shared assets, scattered edits, and insertions across versions",
            "app-bundle" => "Desktop application/installer bundle with structured code/resources and wave patches",
            "db-vm-image" => "Database/VM disk image with cold archival regions and hot locally mutating B-tree pages",
            "high-churn-mix" => "High-churn multi-artifact update bundle with mixed small/medium files and shifting offsets",
            "incompressible-ctrl" => "Incompressible high-entropy random negative control with partial exact block reuse",
            _ => throw new ArgumentException($"Unknown workload id: {workloadId}", nameof(workloadId)),
        };

        byte[][] versionStreams = BuildVersionStreams(workloadId, versionCount, baseSizeBytes);
        var manifests = new LogicalVersionManifest[versionCount];
        var chunkPayloads = new Dictionary<ChunkObjectKey, byte[]>();
        using var corpusHasher = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);

        for (int v = 0; v < versionCount; v++)
        {
            cancellationToken.ThrowIfCancellationRequested();
            byte[] rawVersion = versionStreams[v];
            byte[] fileHashBytes = SHA256.HashData(rawVersion);
            var fileDigest = Hash256.FromBytes(fileHashBytes);
            corpusHasher.AppendData(fileHashBytes);

            var entries = new List<ManifestEntry>();
            using var ms = new MemoryStream(rawVersion, writable: false);
            await ChunkScanner.ScanAsync(
                ms,
                (chunk, content, ct) =>
                {
                    ct.ThrowIfCancellationRequested();
                    var key = new ChunkObjectKey(hashSuite, chunk.Id);
                    entries.Add(new ManifestEntry(key, chunk.Index, chunk.Offset, chunk.Length));
                    if (!chunkPayloads.ContainsKey(key))
                    {
                        chunkPayloads.Add(key, content.ToArray());
                    }

                    return ValueTask.CompletedTask;
                },
                new ChunkScanOptions { HashSuite = hashSuite },
                cancellationToken).ConfigureAwait(false);

            manifests[v] = new LogicalVersionManifest(
                workloadId,
                VersionIndex: v + 1,
                hashSuite,
                LogicalBytes: rawVersion.Length,
                fileDigest,
                entries.ToArray());
        }

        string corpusDigest = Convert.ToHexStringLower(corpusHasher.GetHashAndReset());
        return new WorkloadSuiteData(workloadId, description, hashSuite, corpusDigest, manifests, chunkPayloads);
    }

    private static byte[][] BuildVersionStreams(string workloadId, int versionCount, int baseSizeBytes)
    {
        return workloadId switch
        {
            "game-pak" => BuildGamePakVersions(versionCount, baseSizeBytes),
            "app-bundle" => BuildAppBundleVersions(versionCount, baseSizeBytes),
            "db-vm-image" => BuildDbVmImageVersions(versionCount, baseSizeBytes),
            "high-churn-mix" => BuildHighChurnMixVersions(versionCount, baseSizeBytes),
            "incompressible-ctrl" => BuildIncompressibleControlVersions(versionCount, baseSizeBytes),
            _ => throw new ArgumentException($"Unknown workload id: {workloadId}", nameof(workloadId)),
        };
    }

    private static byte[][] BuildGamePakVersions(int versionCount, int baseSizeBytes)
    {
        // Archive of variable-size structured assets (32 KiB .. 192 KiB).
        // Each version mutates ~12% of scattered assets, inserts 2 new assets, and updates TOC header.
        var rng = new DeterministicRng(0x146_0001_AABBCCDDUL);
        var assets = new List<byte[]>();
        int total = 0;
        int assetId = 0;
        while (total < baseSizeBytes)
        {
            int size = 32 * 1024 + (int)(rng.NextUInt32() % (160 * 1024));
            if (total + size > baseSizeBytes && total > baseSizeBytes - 64 * 1024)
            {
                size = Math.Max(32 * 1024, baseSizeBytes - total);
            }

            bool compressible = (assetId % 3) != 2;
            assets.Add(MakeStructuredBlock(rng, size, compressible, assetId, 0));
            total += size;
            assetId++;
        }

        var result = new byte[versionCount][];
        for (int v = 0; v < versionCount; v++)
        {
            if (v > 0)
            {
                // Mutate ~12% scattered assets across the full archive (classic pack scattering!).
                int mutateCount = Math.Max(3, assets.Count / 8);
                for (int m = 0; m < mutateCount; m++)
                {
                    int idx = (int)((rng.NextUInt32() + (uint)(m * 7 + v * 13)) % (uint)assets.Count);
                    byte[] oldAsset = assets[idx];
                    byte[] updated = (byte[])oldAsset.Clone();
                    // Localized edit inside asset (header + mid payload patch).
                    int patchOffset = Math.Min(updated.Length - 2048, (int)(rng.NextUInt32() % (uint)Math.Max(1, updated.Length - 2048)));
                    FillStructuredPatch(rng, updated.AsSpan(patchOffset, Math.Min(4096, updated.Length - patchOffset)), v, idx);
                    assets[idx] = updated;
                }

                // Insert 2 new small assets to test FastCDC shift resilience.
                int insertPos = (int)(rng.NextUInt32() % (uint)assets.Count);
                assets.Insert(insertPos, MakeStructuredBlock(rng, 48 * 1024, compressible: true, assetId++, v));
                if (assets.Count > 16)
                {
                    // Remove one old asset to keep archive size roughly steady.
                    int removePos = (insertPos + assets.Count / 2) % assets.Count;
                    assets.RemoveAt(removePos);
                }
            }

            result[v] = ConcatWithVersionHeader(assets, versionIndex: v + 1, magic: 0x4750414Bu);
        }

        return result;
    }

    private static byte[][] BuildAppBundleVersions(int versionCount, int baseSizeBytes)
    {
        // Application/installer bundle: structured modules (code + JSON/XML resources + localization).
        // Each version patches a rolling subset of modules plus global manifest/stamp.
        var rng = new DeterministicRng(0x146_0002_11223344UL);
        const int ModuleSize = 96 * 1024;
        int moduleCount = Math.Max(8, baseSizeBytes / ModuleSize);
        var modules = new List<byte[]>(moduleCount);
        for (int i = 0; i < moduleCount; i++)
        {
            modules.Add(MakeAppModuleBlock(rng, ModuleSize, i, version: 0));
        }

        var result = new byte[versionCount][];
        for (int v = 0; v < versionCount; v++)
        {
            if (v > 0)
            {
                // Patch 14% of modules: half in a burst (new feature), half scattered (bug fixes).
                int burstStart = (v * 5) % moduleCount;
                int burstLen = Math.Max(2, moduleCount / 14);
                for (int b = 0; b < burstLen; b++)
                {
                    int idx = (burstStart + b) % moduleCount;
                    modules[idx] = MakeAppModuleBlock(rng, ModuleSize, idx, version: v);
                }

                int scattered = Math.Max(2, moduleCount / 14);
                for (int s = 0; s < scattered; s++)
                {
                    int idx = (int)(rng.NextUInt32() % (uint)moduleCount);
                    byte[] copy = (byte[])modules[idx].Clone();
                    FillStructuredPatch(rng, copy.AsSpan(0, Math.Min(8192, copy.Length)), v, idx);
                    modules[idx] = copy;
                }
            }

            result[v] = ConcatWithVersionHeader(modules, versionIndex: v + 1, magic: 0x41505042u);
        }

        return result;
    }

    private static byte[][] BuildDbVmImageVersions(int versionCount, int baseSizeBytes)
    {
        // Fixed-page disk/DB image (16 KiB pages).
        // 70% cold archival pages; 30% hot regions mutated at scattered offsets every snapshot.
        var rng = new DeterministicRng(0x146_0003_55667788UL);
        const int PageSize = 16 * 1024;
        int pageCount = Math.Max(32, baseSizeBytes / PageSize);
        byte[] image = new byte[pageCount * PageSize];

        for (int p = 0; p < pageCount; p++)
        {
            byte[] page = MakeDbPage(rng, PageSize, p, version: 0);
            Buffer.BlockCopy(page, 0, image, p * PageSize, PageSize);
        }

        var result = new byte[versionCount][];
        for (int v = 0; v < versionCount; v++)
        {
            if (v > 0)
            {
                // Mutate ~10% of pages spread across hot bands distributed across the whole image,
                // guaranteeing that chunks from v1..v8 interleave across packs under strict dedup!
                int mutations = Math.Max(8, pageCount / 10);
                for (int m = 0; m < mutations; m++)
                {
                    // Spread hot regions at stride 5 across the disk image.
                    int band = (int)(rng.NextUInt32() % (uint)Math.Max(1, pageCount / 5));
                    int pageIdx = Math.Min(pageCount - 1, band * 5 + (int)(rng.NextUInt32() % 2));
                    byte[] page = MakeDbPage(rng, PageSize, pageIdx, version: v);
                    Buffer.BlockCopy(page, 0, image, pageIdx * PageSize, PageSize);
                }
            }

            result[v] = (byte[])image.Clone();
        }

        return result;
    }

    private static byte[][] BuildHighChurnMixVersions(int versionCount, int baseSizeBytes)
    {
        // Many small/medium related files (24 KiB .. 128 KiB) with ~28% churn per version
        // plus occasional reordering, simulating multi-file repo updates.
        var rng = new DeterministicRng(0x146_0004_99AABBCCUL);
        var files = new List<byte[]>();
        int total = 0;
        int id = 0;
        while (total < baseSizeBytes)
        {
            int size = 24 * 1024 + (int)(rng.NextUInt32() % (104 * 1024));
            files.Add(MakeStructuredBlock(rng, size, compressible: (id % 4) != 3, id, 0));
            total += size;
            id++;
        }

        var result = new byte[versionCount][];
        for (int v = 0; v < versionCount; v++)
        {
            if (v > 0)
            {
                int churnCount = Math.Max(4, (files.Count * 28) / 100);
                for (int c = 0; c < churnCount; c++)
                {
                    int idx = (int)(rng.NextUInt32() % (uint)files.Count);
                    int newSize = 24 * 1024 + (int)(rng.NextUInt32() % (104 * 1024));
                    files[idx] = MakeStructuredBlock(rng, newSize, compressible: (idx % 4) != 3, id++, v);
                }

                // Swap a few neighboring files to simulate reordered archive directory traversal.
                for (int s = 0; s < Math.Max(2, files.Count / 16); s++)
                {
                    int a = (int)(rng.NextUInt32() % (uint)files.Count);
                    int b = (int)(rng.NextUInt32() % (uint)files.Count);
                    (files[a], files[b]) = (files[b], files[a]);
                }
            }

            result[v] = ConcatWithVersionHeader(files, versionIndex: v + 1, magic: 0x4D495830u);
        }

        return result;
    }

    private static byte[][] BuildIncompressibleControlVersions(int versionCount, int baseSizeBytes)
    {
        // High-entropy random negative control: 80 KiB blocks; 75% persist across versions,
        // 25% replaced by fresh pseudo-random incompressible bytes.
        var rng = new DeterministicRng(0x146_0005_DDEEFF00UL);
        const int BlockSize = 80 * 1024;
        int blockCount = Math.Max(8, baseSizeBytes / BlockSize);
        var blocks = new List<byte[]>(blockCount);
        for (int i = 0; i < blockCount; i++)
        {
            byte[] b = new byte[BlockSize];
            rng.FillRandom(b);
            blocks.Add(b);
        }

        var result = new byte[versionCount][];
        for (int v = 0; v < versionCount; v++)
        {
            if (v > 0)
            {
                int replaceCount = Math.Max(2, blockCount / 4);
                for (int r = 0; r < replaceCount; r++)
                {
                    int idx = (int)(rng.NextUInt32() % (uint)blockCount);
                    byte[] fresh = new byte[BlockSize];
                    rng.FillRandom(fresh);
                    blocks[idx] = fresh;
                }
            }

            result[v] = ConcatWithVersionHeader(blocks, versionIndex: v + 1, magic: 0x524E4430u);
        }

        return result;
    }

    private static byte[] MakeStructuredBlock(DeterministicRng rng, int size, bool compressible, int id, int version)
    {
        byte[] data = new byte[size];
        if (!compressible)
        {
            rng.FillRandom(data);
            BinaryPrimitives.WriteInt32LittleEndian(data.AsSpan(0, 4), id);
            BinaryPrimitives.WriteInt32LittleEndian(data.AsSpan(4, 4), version);
            return data;
        }

        // Structured compressible records with local entropy so FastCDC produces realistic 64 KiB cuts
        // without collapsing into trivial periodic repetition.
        int pos = 0;
        int rec = 0;
        while (pos < size)
        {
            int take = Math.Min(256, size - pos);
            Span<byte> slice = data.AsSpan(pos, take);
            if (take >= 16)
            {
                BinaryPrimitives.WriteInt32LittleEndian(slice[..4], id);
                BinaryPrimitives.WriteInt32LittleEndian(slice[4..8], version);
                BinaryPrimitives.WriteInt32LittleEndian(slice[8..12], rec);
                BinaryPrimitives.WriteUInt32LittleEndian(slice[12..16], rng.NextUInt32());
            }

            // Fill structured repeating/low-entropy payload mixed with occasional random tags.
            byte baseVal = (byte)((id * 31 + rec * 7 + version * 13) & 0xFF);
            for (int i = 16; i < take; i++)
            {
                slice[i] = (i & 15) == 0
                    ? (byte)(rng.NextUInt32() & 0xFF)
                    : (byte)((baseVal + (i >> 2)) & 0x3F);
            }

            pos += take;
            rec++;
        }

        return data;
    }

    private static byte[] MakeAppModuleBlock(DeterministicRng rng, int size, int moduleId, int version)
    {
        byte[] data = new byte[size];
        // Simulate structured binary + metadata strings (~2.2x-3.5x compressible).
        int pos = 0;
        int line = 0;
        while (pos < size)
        {
            int take = Math.Min(128, size - pos);
            Span<byte> slice = data.AsSpan(pos, take);
            if (take >= 16)
            {
                BinaryPrimitives.WriteInt32LittleEndian(slice[..4], 0x4D4F4400 | (moduleId & 0xFF));
                BinaryPrimitives.WriteInt32LittleEndian(slice[4..8], version);
                BinaryPrimitives.WriteInt32LittleEndian(slice[8..12], line);
                BinaryPrimitives.WriteUInt32LittleEndian(slice[12..16], rng.NextUInt32() & 0x00FFFFFFu);
            }

            for (int i = 16; i < take; i++)
            {
                slice[i] = (i % 19 == 0)
                    ? (byte)(rng.NextUInt32() & 0xFF)
                    : (byte)('a' + ((moduleId + i + (line & 7)) % 26));
            }

            pos += take;
            line++;
        }

        return data;
    }

    private static byte[] MakeDbPage(DeterministicRng rng, int pageSize, int pageIdx, int version)
    {
        byte[] page = new byte[pageSize];
        // DB page header (64 bytes) + structured B-tree slot tuples.
        BinaryPrimitives.WriteInt32LittleEndian(page.AsSpan(0, 4), 0x44425047);
        BinaryPrimitives.WriteInt32LittleEndian(page.AsSpan(4, 4), pageIdx);
        BinaryPrimitives.WriteInt32LittleEndian(page.AsSpan(8, 4), version);
        BinaryPrimitives.WriteUInt64LittleEndian(page.AsSpan(12, 8), rng.NextUInt64());

        for (int off = 64; off < pageSize; off += 64)
        {
            int len = Math.Min(64, pageSize - off);
            Span<byte> tuple = page.AsSpan(off, len);
            if (len >= 16)
            {
                BinaryPrimitives.WriteInt32LittleEndian(tuple[..4], pageIdx * 256 + (off >> 6));
                BinaryPrimitives.WriteInt32LittleEndian(tuple[4..8], version);
                BinaryPrimitives.WriteUInt64LittleEndian(tuple[8..16], rng.NextUInt64());
            }

            for (int i = 16; i < len; i++)
            {
                tuple[i] = (byte)(((pageIdx + version + i) * 17) & 0x1F);
            }
        }

        return page;
    }

    private static void FillStructuredPatch(DeterministicRng rng, Span<byte> dest, int version, int itemId)
    {
        for (int i = 0; i < dest.Length; i++)
        {
            dest[i] = (i & 7) == 0
                ? (byte)(rng.NextUInt32() & 0xFF)
                : (byte)((version * 29 + itemId * 11 + (i >> 3)) & 0x7F);
        }
    }

    private static byte[] ConcatWithVersionHeader(List<byte[]> parts, int versionIndex, uint magic)
    {
        long total = 32;
        foreach (byte[] part in parts)
        {
            total += part.Length;
        }

        byte[] output = new byte[total];
        BinaryPrimitives.WriteUInt32LittleEndian(output.AsSpan(0, 4), magic);
        BinaryPrimitives.WriteInt32LittleEndian(output.AsSpan(4, 4), versionIndex);
        BinaryPrimitives.WriteInt32LittleEndian(output.AsSpan(8, 4), parts.Count);
        BinaryPrimitives.WriteInt64LittleEndian(output.AsSpan(16, 8), total);

        int offset = 32;
        foreach (byte[] part in parts)
        {
            Buffer.BlockCopy(part, 0, output, offset, part.Length);
            offset += part.Length;
        }

        return output;
    }

    private sealed class DeterministicRng
    {
        private ulong _state;

        internal DeterministicRng(ulong seed) => _state = seed;

        internal ulong NextUInt64()
        {
            ulong z = _state += 0x9E3779B97F4A7C15UL;
            z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9UL;
            z = (z ^ (z >> 27)) * 0x94D049BB133111EBUL;
            return z ^ (z >> 31);
        }

        internal uint NextUInt32() => (uint)(NextUInt64() >> 32);

        internal void FillRandom(Span<byte> destination)
        {
            int i = 0;
            while (i + 8 <= destination.Length)
            {
                BinaryPrimitives.WriteUInt64LittleEndian(destination.Slice(i, 8), NextUInt64());
                i += 8;
            }

            if (i < destination.Length)
            {
                ulong tail = NextUInt64();
                while (i < destination.Length)
                {
                    destination[i++] = (byte)(tail & 0xFF);
                    tail >>= 8;
                }
            }
        }
    }
}
