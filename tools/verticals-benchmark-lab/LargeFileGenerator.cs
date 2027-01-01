using System.Buffers.Binary;
using System.Diagnostics;
using System.Globalization;
using System.Security.Cryptography;

namespace ChunkShift.VerticalsLab;

internal static class LargeFileGenerator
{
    private const int RegionBytes = 1024 * 1024; // 1 MiB per region
    private const ulong GoldenGamma = 0x9E3779B97F4A7C15UL;

    internal sealed record GenerateLargeResult(
        string Path,
        long Bytes,
        string Sha256,
        double ElapsedMs);

    internal static async Task<GenerateLargeResult> GenerateAsync(
        string outputPath,
        ulong seed,
        int sizeMib,
        HashSet<int> mutatedRegions,
        ulong mutateSeed,
        long insertOffset,
        int insertBytes,
        CancellationToken cancellationToken)
    {
        if (sizeMib <= 0)
        {
            throw new ArgumentOutOfRangeException(nameof(sizeMib), "Size in MiB must be positive.");
        }

        if (insertBytes < 0)
        {
            throw new ArgumentOutOfRangeException(nameof(insertBytes), "Insert byte count cannot be negative.");
        }

        long baseTotalBytes = (long)sizeMib * RegionBytes;
        if (insertBytes > 0 && (insertOffset < 0 || insertOffset > baseTotalBytes))
        {
            throw new ArgumentOutOfRangeException(
                nameof(insertOffset),
                $"Insert offset {insertOffset} must be in [0, {baseTotalBytes}].");
        }

        string? parentDir = Path.GetDirectoryName(Path.GetFullPath(outputPath));
        if (!string.IsNullOrEmpty(parentDir))
        {
            Directory.CreateDirectory(parentDir);
        }

        long startTimestamp = Stopwatch.GetTimestamp();
        byte[] regionBuffer = new byte[RegionBytes];
        byte[]? insertBuffer = insertBytes > 0 ? BuildInsertBuffer(mutateSeed, insertBytes) : null;
        bool inserted = insertBytes == 0;
        long writtenBytes = 0;

        using var hasher = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);

        await using (var stream = new FileStream(
            outputPath,
            new FileStreamOptions
            {
                Mode = FileMode.Create,
                Access = FileAccess.Write,
                Share = FileShare.None,
                BufferSize = RegionBytes,
                Options = FileOptions.Asynchronous | FileOptions.SequentialScan,
            }))
        {
            long baseLogicalOffset = 0;

            for (int regionIndex = 0; regionIndex < sizeMib; regionIndex++)
            {
                cancellationToken.ThrowIfCancellationRequested();

                bool isMutated = mutatedRegions.Contains(regionIndex);
                ulong activeSeed = isMutated ? mutateSeed : seed;
                FillRegion(regionBuffer, regionIndex, activeSeed);

                if (!inserted && insertOffset >= baseLogicalOffset && insertOffset < baseLogicalOffset + RegionBytes)
                {
                    int splitOffset = checked((int)(insertOffset - baseLogicalOffset));
                    if (splitOffset > 0)
                    {
                        await WriteAndHashAsync(
                            stream,
                            hasher,
                            regionBuffer.AsMemory(0, splitOffset),
                            cancellationToken).ConfigureAwait(false);
                        writtenBytes += splitOffset;
                    }

                    await WriteAndHashAsync(
                        stream,
                        hasher,
                        insertBuffer.AsMemory(),
                        cancellationToken).ConfigureAwait(false);
                    writtenBytes += insertBuffer!.Length;
                    inserted = true;

                    int tailLength = RegionBytes - splitOffset;
                    if (tailLength > 0)
                    {
                        await WriteAndHashAsync(
                            stream,
                            hasher,
                            regionBuffer.AsMemory(splitOffset, tailLength),
                            cancellationToken).ConfigureAwait(false);
                        writtenBytes += tailLength;
                    }
                }
                else
                {
                    await WriteAndHashAsync(
                        stream,
                        hasher,
                        regionBuffer,
                        cancellationToken).ConfigureAwait(false);
                    writtenBytes += RegionBytes;
                }

                baseLogicalOffset += RegionBytes;
            }

            if (!inserted)
            {
                await WriteAndHashAsync(
                    stream,
                    hasher,
                    insertBuffer.AsMemory(),
                    cancellationToken).ConfigureAwait(false);
                writtenBytes += insertBuffer!.Length;
            }

            await stream.FlushAsync(cancellationToken).ConfigureAwait(false);
        }

        string sha256 = Convert.ToHexStringLower(hasher.GetHashAndReset());
        double elapsedMs = LabMetrics.ElapsedMs(startTimestamp);

        return new GenerateLargeResult(outputPath, writtenBytes, sha256, elapsedMs);
    }

    internal static HashSet<int> ParseRegionCsv(string? csv)
    {
        var set = new HashSet<int>();
        if (string.IsNullOrWhiteSpace(csv))
        {
            return set;
        }

        foreach (string part in csv.Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries))
        {
            set.Add(int.Parse(part, CultureInfo.InvariantCulture));
        }

        return set;
    }

    private static async Task WriteAndHashAsync(
        FileStream stream,
        IncrementalHash hasher,
        ReadOnlyMemory<byte> slice,
        CancellationToken cancellationToken)
    {
        hasher.AppendData(slice.Span);
        await stream.WriteAsync(slice, cancellationToken).ConfigureAwait(false);
    }

    private static byte[] BuildInsertBuffer(ulong seed, int length)
    {
        byte[] buffer = new byte[length];
        ulong state = Mix64(seed ^ 0xD1B54A32D192ED03UL);
        FillHighEntropy(buffer, ref state);
        return buffer;
    }

    private static void FillRegion(Span<byte> buffer, int regionIndex, ulong baseSeed)
    {
        ulong state = Mix64(baseSeed ^ ((ulong)(uint)regionIndex * GoldenGamma) ^ 0xA0761D6478BD642FUL);
        int bucket = regionIndex % 20;

        if (bucket < 9)
        {
            // 45%: BC7-like spatially correlated 16-byte texture blocks (~1.35x-1.5x compressible)
            FillBc7LikeTexture(buffer, regionIndex, ref state);
        }
        else if (bucket < 14)
        {
            // 25%: Structured 32-byte mesh vertex/index/table records (~1.9x compressible)
            FillMeshRecords(buffer, regionIndex, ref state);
        }
        else if (bucket < 17)
        {
            // 15%: 16-bit stereo PCM audio waveform with light dither (~1.4x compressible)
            FillPcmAudio(buffer, regionIndex, ref state);
        }
        else
        {
            // 15%: High-entropy media stream (~1.00x incompressible)
            FillHighEntropy(buffer, ref state);
        }
    }

    private static void FillBc7LikeTexture(Span<byte> buffer, int regionIndex, ref ulong state)
    {
        // 16-byte blocks; preserve spatial correlation across neighboring blocks in a tile
        ulong tilePalette = NextU64(ref state);
        uint regionTag = (uint)regionIndex;

        for (int offset = 0; offset < buffer.Length; offset += 16)
        {
            int blockIndex = offset >> 4;
            if ((blockIndex & 0x1F) == 0)
            {
                tilePalette = NextU64(ref state);
            }

            // Mode + correlated endpoints (8 bytes) + local index bits (8 bytes)
            ulong endpoints = tilePalette ^ ((ulong)((blockIndex & 0x1F) * 0x01010101U) << 32) ^ regionTag;
            ulong indices = NextU64(ref state) & 0x7777777777777777UL;
            BinaryPrimitives.WriteUInt64LittleEndian(buffer.Slice(offset, 8), endpoints);
            BinaryPrimitives.WriteUInt64LittleEndian(buffer.Slice(offset + 8, 8), indices);
        }
    }

    private static void FillMeshRecords(Span<byte> buffer, int regionIndex, ref ulong state)
    {
        // 32-byte vertex/table records with smooth coordinate deltas and structured fields
        uint baseVertex = (uint)(regionIndex * 32768);
        int x = (int)(NextU64(ref state) & 0xFFFF);
        int y = (int)(NextU64(ref state) & 0xFFFF);
        int z = (int)(NextU64(ref state) & 0xFFFF);

        for (int offset = 0; offset < buffer.Length; offset += 32)
        {
            ulong r = NextU64(ref state);
            x += (int)(r & 0x3F) - 32;
            y += (int)((r >> 6) & 0x3F) - 32;
            z += (int)((r >> 12) & 0x3F) - 32;

            uint idx = baseVertex + (uint)(offset >> 5);
            BinaryPrimitives.WriteUInt32LittleEndian(buffer.Slice(offset, 4), idx);
            BinaryPrimitives.WriteInt32LittleEndian(buffer.Slice(offset + 4, 4), x);
            BinaryPrimitives.WriteInt32LittleEndian(buffer.Slice(offset + 8, 4), y);
            BinaryPrimitives.WriteInt32LittleEndian(buffer.Slice(offset + 12, 4), z);
            BinaryPrimitives.WriteUInt32LittleEndian(buffer.Slice(offset + 16, 4), (uint)((r >> 18) & 0x00FFFFFF));
            BinaryPrimitives.WriteUInt32LittleEndian(buffer.Slice(offset + 20, 4), idx + 1);
            BinaryPrimitives.WriteUInt32LittleEndian(buffer.Slice(offset + 24, 4), idx + 2);
            BinaryPrimitives.WriteUInt32LittleEndian(buffer.Slice(offset + 28, 4), (uint)(regionIndex & 0xFF));
        }
    }

    private static void FillPcmAudio(Span<byte> buffer, int regionIndex, ref ulong state)
    {
        // Smooth piecewise-linear stereo 16-bit PCM with light PRNG dither
        int phaseStep = 17 + (regionIndex % 29);
        int left = (int)(NextU64(ref state) & 0x1FFF) - 4096;
        int right = (int)(NextU64(ref state) & 0x1FFF) - 4096;
        int dirL = 1;
        int dirR = -1;

        for (int offset = 0; offset < buffer.Length; offset += 4)
        {
            ulong r = NextU64(ref state);
            left += dirL * phaseStep + (int)(r & 0x7) - 3;
            right += dirR * (phaseStep + 3) + (int)((r >> 3) & 0x7) - 3;

            if (left > 24000 || left < -24000)
            {
                dirL = -dirL;
            }

            if (right > 24000 || right < -24000)
            {
                dirR = -dirR;
            }

            BinaryPrimitives.WriteInt16LittleEndian(buffer.Slice(offset, 2), (short)Math.Clamp(left, short.MinValue, short.MaxValue));
            BinaryPrimitives.WriteInt16LittleEndian(buffer.Slice(offset + 2, 2), (short)Math.Clamp(right, short.MinValue, short.MaxValue));
        }
    }

    private static void FillHighEntropy(Span<byte> buffer, ref ulong state)
    {
        int offset = 0;
        while (offset + 8 <= buffer.Length)
        {
            BinaryPrimitives.WriteUInt64LittleEndian(buffer.Slice(offset, 8), NextU64(ref state));
            offset += 8;
        }

        if (offset < buffer.Length)
        {
            ulong tail = NextU64(ref state);
            for (int i = offset; i < buffer.Length; i++)
            {
                buffer[i] = (byte)(tail & 0xFF);
                tail >>= 8;
            }
        }
    }

    private static ulong NextU64(ref ulong state)
    {
        state += GoldenGamma;
        return Mix64(state);
    }

    private static ulong Mix64(ulong z)
    {
        z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9UL;
        z = (z ^ (z >> 27)) * 0x94D049BB133111EBUL;
        return z ^ (z >> 31);
    }
}
