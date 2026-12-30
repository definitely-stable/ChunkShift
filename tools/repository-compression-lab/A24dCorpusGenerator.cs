using System.Buffers.Binary;
using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using ChunkShift.Primitives;

namespace ChunkShift.Repository.CompressionLab;

// Deterministic multi-version corpus generator for REPO-COMP-001 A2.4d and REPO-COMP-002.
// All logical chunks are produced by the real Core ChunkScanner (fastcdc.gear.chunkshift.v1.64k)
// without modifying ChunkId, HashSuiteId, or profile semantics.
internal static class A24dCorpusGenerator
{
    internal const int DefaultVersionBytes = 4 * 1024 * 1024; // 4 MiB per version

    internal static readonly string[] Families =
    [
        "code-text",
        "managed-binary",
        "game-asset-mixed",
        "incompressible-ctrl",
    ];

    internal sealed record ChunkRecord(string KeyHex, byte[] Bytes);

    internal sealed record VersionScan(
        string Family,
        int Version,
        string SuiteName,
        string StreamSha256,
        int StreamLength,
        ChunkRecord[] Occurrences);

    internal static HashSuiteId ParseSuite(string name) => name switch
    {
        "blake3" => HashSuiteIds.Blake3256V1,
        "sha256" => HashSuiteIds.Sha256V1,
        _ => throw new InvalidDataException($"Unsupported suite: {name}"),
    };

    internal static byte[] GenerateVersionBytes(string family, int version, int totalBytes = DefaultVersionBytes)
    {
        if (version is < 1 or > 32)
        {
            throw new ArgumentOutOfRangeException(nameof(version));
        }

        if (totalBytes is < 65536 or > 32 * 1024 * 1024)
        {
            throw new ArgumentOutOfRangeException(nameof(totalBytes));
        }

        return family switch
        {
            "code-text" => GenerateCodeText(version, totalBytes),
            "managed-binary" => GenerateManagedBinary(version, totalBytes),
            "game-asset-mixed" => GenerateGameAssetMixed(version, totalBytes),
            "incompressible-ctrl" => GenerateIncompressible(version, totalBytes),
            _ => throw new InvalidDataException($"Unknown corpus family: {family}"),
        };
    }

    internal static async Task<VersionScan> ScanVersionAsync(string family, int version, string suiteName, int totalBytes = DefaultVersionBytes)
    {
        byte[] streamBytes = GenerateVersionBytes(family, version, totalBytes);
        return await ScanRawBytesAsync(family, version, suiteName, streamBytes).ConfigureAwait(false);
    }

    internal static async Task<VersionScan> ScanRawBytesAsync(string family, int version, string suiteName, byte[] streamBytes)
    {
        HashSuiteId suite = ParseSuite(suiteName);
        string streamSha = Convert.ToHexStringLower(SHA256.HashData(streamBytes));
        var occurrences = new List<ChunkRecord>();
        using var ms = new MemoryStream(streamBytes, writable: false);
        long expectedOffset = 0;
        long expectedIndex = 0;
        await ChunkScanner.ScanAsync(ms, (info, memory, _) =>
        {
            if (info.Index != expectedIndex || info.Offset != expectedOffset || info.Length != memory.Length || memory.IsEmpty)
            {
                throw new InvalidDataException("Core scanner invariant violation.");
            }

            occurrences.Add(new ChunkRecord(info.Id.Value.ToHexLower(), memory.ToArray()));
            expectedIndex = checked(expectedIndex + 1);
            expectedOffset = checked(expectedOffset + info.Length);
            return ValueTask.CompletedTask;
        }, new ChunkScanOptions { HashSuite = suite }).ConfigureAwait(false);

        if (expectedOffset != streamBytes.Length)
        {
            throw new InvalidDataException("Core scanner did not cover full stream.");
        }

        return new VersionScan(family, version, suiteName, streamSha, streamBytes.Length, occurrences.ToArray());
    }

    internal static ChunkRecord[] DeduplicateWindow(IEnumerable<VersionScan> scans, HashSet<string>? excludeKeys = null)
    {
        var seen = new HashSet<string>(StringComparer.Ordinal);
        var unique = new List<ChunkRecord>();
        foreach (VersionScan scan in scans)
        {
            foreach (ChunkRecord chunk in scan.Occurrences)
            {
                if (excludeKeys is not null && excludeKeys.Contains(chunk.KeyHex))
                {
                    continue;
                }

                if (seen.Add(chunk.KeyHex))
                {
                    unique.Add(chunk);
                }
            }
        }

        return unique.ToArray();
    }

    // Load real compiled .NET assemblies from the lab's own output directory as a real-binary cross-check.
    internal static async Task<VersionScan?> TryScanRealDotnetBinariesAsync(string suiteName)
    {
        string baseDir = AppContext.BaseDirectory;
        string[] candidateNames =
        [
            "ChunkShift.dll",
            "ChunkShift.Repository.dll",
            "ChunkShift.Repository.CompressionLab.dll",
            "ZstdSharp.dll",
            "Blake3.dll",
        ];

        var parts = new List<byte[]>();
        foreach (string name in candidateNames)
        {
            string full = Path.Combine(baseDir, name);
            if (File.Exists(full))
            {
                parts.Add(File.ReadAllBytes(full));
            }
        }

        if (parts.Count == 0)
        {
            return null;
        }

        int total = checked((int)parts.Sum(p => (long)p.Length));
        byte[] combined = new byte[total];
        int offset = 0;
        foreach (byte[] part in parts)
        {
            part.CopyTo(combined, offset);
            offset += part.Length;
        }

        return await ScanRawBytesAsync("real-dotnet-bins", 1, suiteName, combined).ConfigureAwait(false);
    }

    private static uint Hash32(int a, int b, int c)
    {
        Span<byte> input = stackalloc byte[12];
        Span<byte> hash = stackalloc byte[32];
        BinaryPrimitives.WriteInt32LittleEndian(input, a);
        BinaryPrimitives.WriteInt32LittleEndian(input[4..], b);
        BinaryPrimitives.WriteInt32LittleEndian(input[8..], c);
        SHA256.HashData(input, hash);
        return BinaryPrimitives.ReadUInt32LittleEndian(hash);
    }

    private static void FillDeterministicRandom(Span<byte> dest, int familyId, int moduleId, int revision)
    {
        Span<byte> seed = stackalloc byte[16];
        Span<byte> digest = stackalloc byte[32];
        BinaryPrimitives.WriteInt32LittleEndian(seed, familyId);
        BinaryPrimitives.WriteInt32LittleEndian(seed[4..], moduleId);
        BinaryPrimitives.WriteInt32LittleEndian(seed[8..], revision);
        int pos = 0;
        int counter = 0;
        while (pos < dest.Length)
        {
            BinaryPrimitives.WriteInt32LittleEndian(seed[12..], counter++);
            SHA256.HashData(seed, digest);
            int take = Math.Min(32, dest.Length - pos);
            digest[..take].CopyTo(dest[pos..]);
            pos += take;
        }
    }

    // Realistic structured C#/JSON/config source code with progressive version-to-version drift:
    // - ~64 logical modules (~64 KiB each).
    // - Each version mutates ~18% of modules AND introduces gradual vocabulary/schema drift
    //   so v4 (vN+1), v5 (vN+2), and v8 (vN+5) realistically age against a v1..v3 dictionary.
    private static byte[] GenerateCodeText(int version, int totalBytes)
    {
        const int moduleCount = 64;
        var sb = new StringBuilder(totalBytes + 4096);
        string[] baseNamespaces = ["ChunkShift.Storage", "ChunkShift.Indexing", "ChunkShift.Catalog", "ChunkShift.Verification"];
        string[] baseTypes = ["PackSegment", "FrameHeader", "IndexCursor", "DigestSpan", "ManifestEntry", "RetentionLease"];
        string[] baseOps = ["ValidateBounds", "AppendVerified", "LocateExact", "ReadFrameChecked", "RebuildSnapshot", "CommitGeneration"];

        // Drift vocabulary introduced progressively across versions
        string schemaTag = version <= 3 ? "v1_alpha" : version <= 5 ? $"v2_rev{version}" : $"v3_gen{version}_ext";
        string codecPrefix = version <= 3 ? "FrameCodec" : version <= 5 ? "SegmentedCodec" : "AdaptivePipelineCodec";

        for (int m = 0; m < moduleCount && sb.Length < totalBytes; m++)
        {
            // Determine effective revision of module m at this version (localized churn + occasional rewrite)
            int modRev = 1;
            for (int v = 2; v <= version; v++)
            {
                if ((Hash32(101, m, v) % 100) < 22)
                {
                    modRev = v;
                }
            }

            string ns = baseNamespaces[m % baseNamespaces.Length];
            string cls = $"{baseTypes[m % baseTypes.Length]}_{m:D3}_R{modRev}";
            sb.Append("// Module ").Append(m).Append(" rev=").Append(modRev).Append(" schema=").Append(schemaTag).Append('\n');
            sb.Append("namespace ").Append(ns).Append(";\n");
            sb.Append("public sealed class ").Append(cls).Append('\n');
            sb.Append("{\n");

            int targetModuleEnd = Math.Min(totalBytes, (int)((long)(m + 1) * totalBytes / moduleCount));
            int stmt = 0;
            while (sb.Length < targetModuleEnd)
            {
                uint r = Hash32(102, m * 10000 + stmt, modRev);
                string op = baseOps[r % (uint)baseOps.Length];
                int limit = 1024 + (int)((r >> 8) % 65536);
                if (stmt % 4 == 0)
                {
                    sb.Append("    // JSON policy config block for ").Append(codecPrefix).Append('\n');
                    sb.Append("    private const string Policy_").Append(stmt).Append(" = \"{\\\"module\\\":\\\"")
                      .Append(cls).Append("\\\",\\\"op\\\":\\\"").Append(op).Append("\\\",\\\"maxBytes\\\":")
                      .Append(limit).Append(",\\\"schema\\\":\\\"").Append(schemaTag).Append("\\\",\\\"hash\\\":\\\"")
                      .Append(r.ToString("x8", CultureInfo.InvariantCulture)).Append("\\\"}\";\n");
                }
                else
                {
                    sb.Append("    public static long ").Append(op).Append('_').Append(stmt)
                      .Append("(ReadOnlySpan<byte> payload, long offset, int declaredLength)\n")
                      .Append("    {\n")
                      .Append("        if (declaredLength < 0 || declaredLength > ").Append(limit)
                      .Append(" || offset < 0) throw new InvalidDataException(\"Bounds failure ")
                      .Append(codecPrefix).Append('_').Append(r.ToString("x8", CultureInfo.InvariantCulture)).Append("\");\n")
                      .Append("        long checksum = offset ^ ((long)declaredLength << 17) ^ 0x")
                      .Append((r ^ (uint)(modRev * 0x9e3779b9)).ToString("x8", CultureInfo.InvariantCulture)).Append("L;\n")
                      .Append("        return checked(checksum + payload.Length);\n")
                      .Append("    }\n");
                }

                stmt++;
            }

            sb.Append("}\n");
        }

        byte[] utf8 = Encoding.UTF8.GetBytes(sb.ToString());
        if (utf8.Length == totalBytes)
        {
            return utf8;
        }

        byte[] result = new byte[totalBytes];
        Array.Copy(utf8, result, Math.Min(utf8.Length, totalBytes));
        return result;
    }

    // Realistic structured PE/IL-like binary corpus:
    // - Structured 64 KiB sections with header tables, repeated opcode templates, metadata records,
    //   RVA/token shifts on updated versions, and pseudo-random literal pools.
    private static byte[] GenerateManagedBinary(int version, int totalBytes)
    {
        const int sectionSize = 65536;
        byte[] result = new byte[totalBytes];
        int sections = (totalBytes + sectionSize - 1) / sectionSize;

        // Pre-build structured opcode/metadata templates that drift across versions
        byte[] opTemplate = new byte[64];
        for (int i = 0; i < opTemplate.Length; i++)
        {
            opTemplate[i] = (byte)((i * 7 + (version <= 3 ? 0x48 : 0x4C + version)) & 0xFF);
        }

        for (int s = 0; s < sections; s++)
        {
            int modRev = 1;
            for (int v = 2; v <= version; v++)
            {
                if ((Hash32(201, s, v) % 100) < 25)
                {
                    modRev = v;
                }
            }

            int start = s * sectionSize;
            int len = Math.Min(sectionSize, totalBytes - start);
            Span<byte> span = result.AsSpan(start, len);

            // Section header + RVA table (structured 16-byte records)
            int pos = 0;
            int tableBytes = Math.Min(len, 16384);
            uint baseRva = 0x00401000u + (uint)(s * 0x10000) + (uint)(modRev * 0x120);
            while (pos + 16 <= tableBytes)
            {
                uint h = Hash32(202, s * 4096 + pos, modRev);
                BinaryPrimitives.WriteUInt32LittleEndian(span[pos..], baseRva + (uint)pos);
                BinaryPrimitives.WriteUInt32LittleEndian(span[(pos + 4)..], 0x06000000u | ((h & 0x0FFF) + (uint)(modRev * 31)));
                BinaryPrimitives.WriteUInt16LittleEndian(span[(pos + 8)..], (ushort)(0x0010 | (h & 0x03)));
                BinaryPrimitives.WriteUInt16LittleEndian(span[(pos + 10)..], (ushort)(pos & 0x03FF));
                BinaryPrimitives.WriteUInt32LittleEndian(span[(pos + 12)..], (h & 0x0000FFFFu) | ((uint)(modRev & 0xF) << 24));
                pos += 16;
            }

            // IL/x64 instruction-like body (mix of repeated prologue/epilogue + varied immediates)
            int codeEnd = Math.Min(len, 49152);
            while (pos < codeEnd)
            {
                uint h = Hash32(203, s * 8192 + pos, modRev);
                int blockLen = Math.Min(64, codeEnd - pos);
                if ((h & 3) != 0)
                {
                    opTemplate.AsSpan(0, blockLen).CopyTo(span[pos..]);
                    // Patch immediate/displacement bytes (simulates register/offset variations)
                    for (int k = 3; k < blockLen; k += 8)
                    {
                        span[pos + k] = (byte)((h >> ((k % 4) * 8)) ^ (byte)(modRev * 13));
                    }
                }
                else
                {
                    // String/token metadata fragment
                    string sym = $"System.Runtime.Method_{s:D2}_{pos:X4}_V{modRev}\0";
                    byte[] symBytes = Encoding.ASCII.GetBytes(sym);
                    int copy = Math.Min(symBytes.Length, blockLen);
                    symBytes.AsSpan(0, copy).CopyTo(span[pos..]);
                }

                pos += blockLen;
            }

            // Tail literal/constant pool (moderate-to-high entropy)
            if (pos < len)
            {
                FillDeterministicRandom(span[pos..], 204, s, modRev);
            }
        }

        return result;
    }

    // Realistic mixed asset archive (~45% structured headers/meshes/shaders, ~55% pre-compressed payloads).
    private static byte[] GenerateGameAssetMixed(int version, int totalBytes)
    {
        const int assetSize = 65536;
        byte[] result = new byte[totalBytes];
        int assets = (totalBytes + assetSize - 1) / assetSize;

        for (int a = 0; a < assets; a++)
        {
            int modRev = 1;
            for (int v = 2; v <= version; v++)
            {
                if ((Hash32(301, a, v) % 100) < 20)
                {
                    modRev = v;
                }
            }

            int start = a * assetSize;
            int len = Math.Min(assetSize, totalBytes - start);
            Span<byte> span = result.AsSpan(start, len);

            if ((a % 5) < 2)
            {
                // Structured mesh/shader/manifest asset (compressible)
                var sb = new StringBuilder(len);
                sb.Append("{\"assetId\":").Append(a).Append(",\"rev\":").Append(modRev)
                  .Append(",\"format\":\"mesh_v").Append(modRev <= 3 ? 1 : 2).Append("\",\"vertices\":[");
                int idx = 0;
                while (sb.Length < len - 64)
                {
                    uint h = Hash32(302, a * 4096 + idx, modRev);
                    sb.Append('[').Append((int)(h & 0xFF) - 128).Append(',')
                      .Append((int)((h >> 8) & 0xFF) - 128).Append(',')
                      .Append((int)((h >> 16) & 0x3F)).Append("],");
                    idx++;
                }

                sb.Append("[0,0,0]]}");
                byte[] bytes = Encoding.ASCII.GetBytes(sb.ToString());
                Array.Copy(bytes, 0, result, start, Math.Min(bytes.Length, len));
            }
            else
            {
                // Pre-compressed texture/audio payload (incompressible except small 128-byte header)
                string hdr = $"ASSET_BLOB_ID={a:D4};REV={modRev:D2};CODEC=BC7_ZSTD;LEN={len:D6};";
                byte[] hdrBytes = Encoding.ASCII.GetBytes(hdr);
                int hdrCopy = Math.Min(hdrBytes.Length, len);
                hdrBytes.AsSpan(0, hdrCopy).CopyTo(span);
                if (hdrCopy < len)
                {
                    FillDeterministicRandom(span[hdrCopy..], 303, a, modRev);
                }
            }
        }

        return result;
    }

    // Pure high-entropy negative control (already compressed / encrypted blobs).
    private static byte[] GenerateIncompressible(int version, int totalBytes)
    {
        const int blockSize = 65536;
        byte[] result = new byte[totalBytes];
        int blocks = (totalBytes + blockSize - 1) / blockSize;
        for (int b = 0; b < blocks; b++)
        {
            int modRev = 1;
            for (int v = 2; v <= version; v++)
            {
                if ((Hash32(401, b, v) % 100) < 20)
                {
                    modRev = v;
                }
            }

            int start = b * blockSize;
            int len = Math.Min(blockSize, totalBytes - start);
            FillDeterministicRandom(result.AsSpan(start, len), 402, b, modRev);
        }

        return result;
    }
}
