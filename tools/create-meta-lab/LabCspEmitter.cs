using System.Buffers.Binary;
using Blake3;
using ChunkShift.Primitives;

namespace ChunkShift.CreateMetaLab;

internal readonly record struct LabPaylEntry(
    ChunkId ChunkId,
    ulong FirstTargetIndex,
    byte Encoding,
    ChunkId[] DictionaryChunkIds,
    byte[] StoredBytes);

internal static class LabCspEmitter
{
    private const int DefaultPayloadBlockBytes = 4 * 1024 * 1024;
    private const int MaximumEntriesPerPayl = 4096;
    private static readonly uint[] Crc32CTable = BuildCrc32CTable();

    internal static async Task<long> WritePatchAsync(
        string outputPath,
        byte[] targetManifestBytes,
        ManifestId? expectedBaseId,
        IReadOnlyList<LabPaylEntry> entries,
        CancellationToken cancellationToken)
    {
        await using var output = new FileStream(
            outputPath,
            FileMode.Create,
            FileAccess.Write,
            FileShare.None,
            65536,
            FileOptions.Asynchronous);

        using var fileHasher = Hasher.New();
        ulong offset = 0;

        async ValueTask EmitAsync(ReadOnlyMemory<byte> data)
        {
            fileHasher.Update(data.Span);
            await output.WriteAsync(data, cancellationToken).ConfigureAwait(false);
            offset += (ulong)data.Length;
        }

        // PREAMBLE (32 B)
        byte[] scratch = new byte[128];
        Array.Clear(scratch, 0, 32);
        "CSP1"u8.CopyTo(scratch);
        BinaryPrimitives.WriteUInt16LittleEndian(scratch.AsSpan(4), 1);
        BinaryPrimitives.WriteUInt16LittleEndian(scratch.AsSpan(6), 32);
        await EmitAsync(scratch.AsMemory(0, 32)).ConfigureAwait(false);

        // TCSM section
        ulong tcsmOffset = offset;
        "TCSM"u8.CopyTo(scratch);
        BinaryPrimitives.WriteUInt32LittleEndian(scratch.AsSpan(4), 1);
        BinaryPrimitives.WriteUInt64LittleEndian(scratch.AsSpan(8), (ulong)targetManifestBytes.Length);
        await EmitAsync(scratch.AsMemory(0, 16)).ConfigureAwait(false);
        await EmitAsync(targetManifestBytes).ConfigureAwait(false);

        // BASE section
        ulong baseOffset = 0;
        if (expectedBaseId is { } baseId)
        {
            baseOffset = offset;
            "BASE"u8.CopyTo(scratch);
            BinaryPrimitives.WriteUInt32LittleEndian(scratch.AsSpan(4), 0);
            BinaryPrimitives.WriteUInt64LittleEndian(scratch.AsSpan(8), 32);
            baseId.Value.CopyTo(scratch.AsSpan(16));
            await EmitAsync(scratch.AsMemory(0, 48)).ConfigureAwait(false);
        }

        // PAYL blocks (exact 4 MiB / 4096-entry grouping as CspWriter)
        ulong firstPaylOffset = 0;
        ulong paylCount = 0;
        var pidx = new List<(ulong FirstTargetIndex, ulong PayloadOffset, uint StoredLength, byte Encoding, byte DictCount)>(entries.Count);
        using var blockStream = new MemoryStream(65536);
        int blockEntryCount = 0;
        ulong blockFirstOrdinal = 0;

        async ValueTask FlushBlockAsync()
        {
            if (blockEntryCount == 0)
            {
                return;
            }

            ulong sectionOffset = offset;
            if (firstPaylOffset == 0)
            {
                firstPaylOffset = sectionOffset;
            }

            paylCount++;
            int entryBytes = checked((int)blockStream.Length);
            ulong payloadLength = checked(16UL + (ulong)entryBytes + 4UL);
            byte[] record = new byte[checked(16 + 16 + entryBytes + 4)];
            "PAYL"u8.CopyTo(record);
            BinaryPrimitives.WriteUInt32LittleEndian(record.AsSpan(4), 1);
            BinaryPrimitives.WriteUInt64LittleEndian(record.AsSpan(8), payloadLength);
            BinaryPrimitives.WriteUInt32LittleEndian(record.AsSpan(16), (uint)blockEntryCount);
            BinaryPrimitives.WriteUInt32LittleEndian(record.AsSpan(20), 0);
            BinaryPrimitives.WriteUInt64LittleEndian(record.AsSpan(24), blockFirstOrdinal);
            blockStream.GetBuffer().AsSpan(0, entryBytes).CopyTo(record.AsSpan(32));
            uint crc = ComputeCrc32C(record.AsSpan(0, record.Length - 4));
            BinaryPrimitives.WriteUInt32LittleEndian(record.AsSpan(record.Length - 4), crc);

            ulong currentOffset = sectionOffset + 32UL;
            for (int i = pidx.Count - blockEntryCount; i < pidx.Count; i++)
            {
                var rec = pidx[i];
                pidx[i] = (rec.FirstTargetIndex, currentOffset, rec.StoredLength, rec.Encoding, rec.DictCount);
                currentOffset += 40UL + (ulong)(rec.DictCount * 32) + rec.StoredLength;
            }

            await EmitAsync(record).ConfigureAwait(false);
            blockStream.SetLength(0);
            blockEntryCount = 0;
        }

        byte[] entryHeader = new byte[40];
        byte[] dictIdScratch = new byte[32];

        for (int i = 0; i < entries.Count; i++)
        {
            LabPaylEntry entry = entries[i];
            long entryBytes = 40L + (entry.DictionaryChunkIds.Length * 32L) + entry.StoredBytes.Length;
            if (blockEntryCount >= MaximumEntriesPerPayl ||
                (blockEntryCount > 0 && blockStream.Length + entryBytes > DefaultPayloadBlockBytes))
            {
                await FlushBlockAsync().ConfigureAwait(false);
            }

            if (blockEntryCount == 0)
            {
                blockFirstOrdinal = (ulong)i;
            }

            entry.ChunkId.Value.CopyTo(entryHeader);
            BinaryPrimitives.WriteUInt32LittleEndian(entryHeader.AsSpan(32), (uint)entry.StoredBytes.Length);
            entryHeader[36] = entry.Encoding;
            entryHeader[37] = checked((byte)entry.DictionaryChunkIds.Length);
            entryHeader[38] = 0;
            entryHeader[39] = 0;
            blockStream.Write(entryHeader);

            for (int d = 0; d < entry.DictionaryChunkIds.Length; d++)
            {
                entry.DictionaryChunkIds[d].Value.CopyTo(dictIdScratch);
                blockStream.Write(dictIdScratch);
            }

            blockStream.Write(entry.StoredBytes);
            blockEntryCount++;
            pidx.Add((entry.FirstTargetIndex, 0, (uint)entry.StoredBytes.Length, entry.Encoding, (byte)entry.DictionaryChunkIds.Length));
        }

        await FlushBlockAsync().ConfigureAwait(false);

        // PIDX section
        ulong pidxOffset = offset;
        int pidxBytes = checked(16 + 8 + (pidx.Count * 24) + 4);
        byte[] pidxSection = new byte[pidxBytes];
        "PIDX"u8.CopyTo(pidxSection);
        BinaryPrimitives.WriteUInt32LittleEndian(pidxSection.AsSpan(4), 1);
        BinaryPrimitives.WriteUInt64LittleEndian(pidxSection.AsSpan(8), (ulong)(8 + (pidx.Count * 24) + 4));
        BinaryPrimitives.WriteUInt32LittleEndian(pidxSection.AsSpan(16), 1);
        BinaryPrimitives.WriteUInt32LittleEndian(pidxSection.AsSpan(20), (uint)pidx.Count);

        for (int i = 0; i < pidx.Count; i++)
        {
            Span<byte> slot = pidxSection.AsSpan(24 + (i * 24), 24);
            BinaryPrimitives.WriteUInt64LittleEndian(slot, pidx[i].FirstTargetIndex);
            BinaryPrimitives.WriteUInt64LittleEndian(slot[8..], pidx[i].PayloadOffset);
            BinaryPrimitives.WriteUInt32LittleEndian(slot[16..], pidx[i].StoredLength);
            slot[20] = pidx[i].Encoding;
            slot[21] = pidx[i].DictCount;
            slot[22] = 0;
            slot[23] = 0;
        }

        uint pidxCrc = ComputeCrc32C(pidxSection.AsSpan(0, pidxSection.Length - 4));
        BinaryPrimitives.WriteUInt32LittleEndian(pidxSection.AsSpan(pidxSection.Length - 4), pidxCrc);
        await EmitAsync(pidxSection).ConfigureAwait(false);

        // FOOT section
        ulong footOffset = offset;
        Array.Clear(scratch, 0, 72);
        "FOOT"u8.CopyTo(scratch);
        BinaryPrimitives.WriteUInt32LittleEndian(scratch.AsSpan(4), 1);
        BinaryPrimitives.WriteUInt64LittleEndian(scratch.AsSpan(8), 56);
        BinaryPrimitives.WriteUInt64LittleEndian(scratch.AsSpan(16), tcsmOffset);
        BinaryPrimitives.WriteUInt64LittleEndian(scratch.AsSpan(24), baseOffset);
        BinaryPrimitives.WriteUInt64LittleEndian(scratch.AsSpan(32), pidxOffset);
        BinaryPrimitives.WriteUInt64LittleEndian(scratch.AsSpan(40), firstPaylOffset);
        BinaryPrimitives.WriteUInt64LittleEndian(scratch.AsSpan(48), paylCount);
        BinaryPrimitives.WriteUInt64LittleEndian(scratch.AsSpan(56), (ulong)entries.Count);
        await EmitAsync(scratch.AsMemory(0, 72)).ConfigureAwait(false);

        // TRAILER (64 B, not hashed)
        byte[] digest = new byte[32];
        fileHasher.Finalize(digest);
        ulong physicalLength = offset + 64UL;
        Array.Clear(scratch, 0, 64);
        "CSPT"u8.CopyTo(scratch);
        BinaryPrimitives.WriteUInt16LittleEndian(scratch.AsSpan(4), 1);
        BinaryPrimitives.WriteUInt16LittleEndian(scratch.AsSpan(6), 64);
        BinaryPrimitives.WriteUInt64LittleEndian(scratch.AsSpan(8), footOffset);
        BinaryPrimitives.WriteUInt64LittleEndian(scratch.AsSpan(16), physicalLength);
        digest.CopyTo(scratch, 24);
        await output.WriteAsync(scratch.AsMemory(0, 64), cancellationToken).ConfigureAwait(false);
        await output.FlushAsync(cancellationToken).ConfigureAwait(false);

        return checked((long)physicalLength);
    }

    internal static Hash256 HashBlake3(ReadOnlySpan<byte> data)
    {
        Span<byte> digest = stackalloc byte[32];
        using var hasher = Hasher.New();
        hasher.Update(data);
        hasher.Finalize(digest);
        return Hash256.FromBytes(digest);
    }

    private static uint[] BuildCrc32CTable()
    {
        var table = new uint[256];
        for (uint i = 0; i < 256; i++)
        {
            uint crc = i;
            for (int bit = 0; bit < 8; bit++)
            {
                crc = (crc & 1) != 0 ? 0x82F63B78u ^ (crc >> 1) : crc >> 1;
            }

            table[i] = crc;
        }

        return table;
    }

    private static uint ComputeCrc32C(ReadOnlySpan<byte> data)
    {
        uint crc = 0xFFFFFFFFu;
        for (int i = 0; i < data.Length; i++)
        {
            crc = Crc32CTable[(crc ^ data[i]) & 0xFF] ^ (crc >> 8);
        }

        return ~crc;
    }
}

/// <summary>
/// Read-only counting wrapper over a seekable <see cref="Stream"/> used to
/// observe exact read/seek counts and logical read amplification.
/// </summary>
internal sealed class CountingReadStream(Stream inner) : Stream
{
    private long _reads;
    private long _seeks;
    private long _bytesRead;

    internal long Reads => Volatile.Read(ref _reads);

    internal long Seeks => Volatile.Read(ref _seeks);

    internal long BytesRead => Volatile.Read(ref _bytesRead);

    public override bool CanRead => inner.CanRead;

    public override bool CanSeek => inner.CanSeek;

    public override bool CanWrite => false;

    public override long Length => inner.Length;

    public override long Position
    {
        get => inner.Position;
        set
        {
            _ = Interlocked.Increment(ref _seeks);
            inner.Position = value;
        }
    }

    public override void Flush()
    {
    }

    public override int Read(byte[] buffer, int offset, int count) => Read(buffer.AsSpan(offset, count));

    public override int Read(Span<byte> buffer)
    {
        int read = inner.Read(buffer);
        _ = Interlocked.Increment(ref _reads);
        _ = Interlocked.Add(ref _bytesRead, read);
        return read;
    }

    public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
    {
        int read = await inner.ReadAsync(buffer, cancellationToken).ConfigureAwait(false);
        _ = Interlocked.Increment(ref _reads);
        _ = Interlocked.Add(ref _bytesRead, read);
        return read;
    }

    public override Task<int> ReadAsync(byte[] buffer, int offset, int count, CancellationToken cancellationToken) =>
        ReadAsync(buffer.AsMemory(offset, count), cancellationToken).AsTask();

    public override long Seek(long offset, SeekOrigin origin)
    {
        _ = Interlocked.Increment(ref _seeks);
        return inner.Seek(offset, origin);
    }

    public override void SetLength(long value) => throw new NotSupportedException();

    public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            inner.Dispose();
        }

        base.Dispose(disposing);
    }
}
