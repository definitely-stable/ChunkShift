using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using static System.Buffers.Binary.BinaryPrimitives;

namespace ChunkShift.Repository.Tests.Indexes;

public sealed class SegmentAdversarialTests
{
    // Independent wire coordinates: N=3, C=2, L=5, P=2. The physical order
    // of pack A differs from key order. Frame 2 belongs to another segment.
    private const int Parents = 160, Packs = 168, Frames = 188, Offsets = 208;
    private const int Raw = 248, Stored = 268, Encodings = 308, Table = 318;

    private static Hash256 Id(byte first, byte second = 0)
    {
        byte[] bytes = new byte[32];
        bytes[0] = first;
        bytes[1] = second;
        return Hash256.FromBytes(bytes);
    }

    private static (RebuiltLocation[] Rows, Dictionary<PackId, PackDescriptor> Table) Input(bool blake = false)
    {
        var suite = blake ? HashSuiteIds.Blake3256V1 : HashSuiteIds.Sha256V1;
        var a = new PackId(Id(0, 255));
        var b = new PackId(Id(128));
        var empty = new ChunkObjectKey(suite, new(Id(0, 255)));
        var shared = new ChunkObjectKey(suite, new(Id(127)));
        var single = new ChunkObjectKey(suite, new(Id(128)));
        RebuiltLocation[] rows =
        [
            new(a, new(empty, 0, 64, 0, 0, 0, PackEncoding.Raw)),
            new(b, new(empty, 0, 64, 0, 0, 0, PackEncoding.Raw)),
            new(a, new(shared, 3, 70, 3, 3, 0x80000000, PackEncoding.Raw)),
            new(b, new(shared, 1, 64, 3, 9, 1, PackEncoding.ZstdSingleChunk)),
            new(a, new(single, 1, 64, 4, 4, uint.MaxValue, PackEncoding.Raw))
        ];
        return (rows, new()
        {
            [b] = new(b, new(Id(2)), suite, 297, 2),
            [a] = new(a, new(Id(1)), suite, 417, 4)
        });
    }

    private static IndexSegment Fixture()
    {
        var (rows, table) = Input();
        return IndexSegment.Create(rows, table, new());
    }

    private static byte[] Serialize(Action<Stream> write)
    {
        using var target = new MemoryStream();
        write(target);
        return target.ToArray();
    }

    private static Hash256 Reseal(byte[] image)
    {
        var digest = SHA256.HashData(image.AsSpan(..^32));
        digest.CopyTo(image.AsSpan(^32));
        return Hash256.FromBytes(digest);
    }

    private static IndexSegment Open(byte[] image, SegmentId id, IndexLimits? limits = null)
    {
        using var input = new MemoryStream(image);
        return IndexSegment.Open(input, id, limits ?? new());
    }

    [Fact]
    public void EverySingleByteMutationNeedsANewPinAndResealedImagesStayBounded()
    {
        var segment = Fixture();
        var limits = new IndexLimits { MaxSegmentBytes = 512, MaxSegments = 2, MaxSegmentLocations = 8 };
        var catalog = IndexCatalog.Create([new(1, segment.Descriptor)], null, limits);
        Sweep(Serialize(segment.WriteTo), segment.Descriptor.Id.Value, (data, pin) =>
        {
            var parsed = Open(data, new(pin), limits);
            for (int i = 0; i < parsed.Descriptor.Keys; i++)
            {
                var matches = parsed.Locate(parsed.Key(i));
                for (int j = 0; j < matches.Count; j++) _ = parsed.Location(matches.Row(j));
            }
            return Serialize(parsed.WriteTo);
        });
        Sweep(Serialize(catalog.WriteTo), catalog.Id.Value, (data, pin) =>
        {
            using var input = new MemoryStream(data);
            var parsed = IndexCatalog.Open(input, new(pin), limits);
            return Serialize(parsed.WriteTo);
        });

        static void Sweep(byte[] original, Hash256 pin, Func<byte[], Hash256, byte[]> parse)
        {
            for (int i = 0; i < original.Length; i++)
            {
                byte[] changed = original.ToArray();
                changed[i] ^= 0x80;
                var error = Record.Exception(() => { _ = parse(changed, pin); });
                Assert.True(error is InvalidDataException or NotSupportedException or IndexLimitException,
                    $"Mutation at {i} did not fail cleanly under the original pin.");
                if (i >= changed.Length - 32) continue;
                // A fresh pin may describe a different, valid image. Even then
                // the parser must consume it exactly and bound all cursors.
                var replacement = Reseal(changed);
                try { Assert.Equal(changed, parse(changed, replacement)); }
                catch (Exception e) when (e is InvalidDataException or NotSupportedException or IndexLimitException) { }
            }
        }
    }

    // Digests from an independent struct.pack encoding of the five rows.
    [Theory]
    [InlineData(true, "77483ca8f19e3e8faf2cdb794a077977f4d6f255a65e3ca56f6e1c11538ed479")]
    [InlineData(false, "245e2687f2ddf9a514ee74e455231939de9df45884b9775d6cdfebe5b277a0ad")]
    public void ImagesAreCanonicalAndPrivate(bool blake, string expected)
    {
        var (rows, table) = Input(blake);
        var segment = IndexSegment.Create(rows, table, new());
        Assert.Equal(expected, segment.Descriptor.Id.Value.ToHexLower());
        var bytes = Serialize(segment.WriteTo);
        Assert.Equal(502, bytes.Length);
        using var source = new ShortReads(bytes);
        var copy = IndexSegment.Open(source, segment.Descriptor.Id, new());
        Array.Clear(bytes);
        table.Clear();
        Assert.Equal(Serialize(segment.WriteTo), Serialize(copy.WriteTo));
        Assert.Equal(segment.Descriptor, copy.Descriptor);
        int next = 0;
        for (int i = 0; i < 3; i++)
        {
            var key = copy.Key(i);
            var matches = copy.Locate(key);
            Assert.Equal(i == 2 ? 1 : 2, matches.Count);
            for (int j = 0; j < matches.Count; j++)
                Assert.Equal(rows[next++], copy.Location(matches.Row(j)));
            Assert.Throws<ArgumentOutOfRangeException>(() => matches.Row(matches.Count));
            Assert.Throws<ArgumentOutOfRangeException>(() => matches.Row(-1));
            var other = blake ? HashSuiteIds.Sha256V1 : HashSuiteIds.Blake3256V1;
            Assert.Equal(0, copy.Locate(new(other, key.ChunkId)).Count);
        }
    }

    private sealed class ChangingLength(byte[] bytes, long initial) : MemoryStream(bytes)
    {
        private bool _first = true;

        public override long Length
        {
            get
            {
                if (!_first) return base.Length;
                _first = false;
                return initial;
            }
        }
    }

    [Fact]
    public void PinnedReaderChecksGeometryBeforeReadingAnUnexpectedlyLargerBody()
    {
        var image = Fixture();
        var expected = image.Descriptor with { Keys = 1, Extras = 0, Packs = 1 };
        using var stream = new ChangingLength(Serialize(image.WriteTo), expected.Bytes);
        Assert.Throws<InvalidDataException>(() => IndexSegment.OpenPinned(stream, expected, new(), default));
        Assert.Equal(64, stream.Position);
    }

    [Fact]
    public void PhysicalOrderingChecksHighBytesAndTheEntireUnsortedTail()
    {
        const int packs = 257;
        const int length = packs * 3;
        var rows = new RebuiltLocation[length];
        var table = new Dictionary<PackId, PackDescriptor>();
        var suite = HashSuiteIds.Sha256V1;
        for (int i = 0; i < length; ++i)
        {
            int p = (i * 13 + 19) % packs;
            int frame = (i / packs) switch { 0 => 256, 1 => 0, _ => 1 };
            var id = new PackId(Id((byte)(p >> 8), (byte)p));
            var key = new ChunkObjectKey(suite, new(Id((byte)(i >> 8), (byte)i)));
            rows[i] = new(id, new(key, frame, 64 + frame, 1, 1, (uint)i, PackEncoding.Raw));
            table[id] = new(id, new(Id(12)), suite, 168 + 257 * 61, 257);
        }
        var segment = IndexSegment.Create(rows, table, new());
        var valid = Serialize(segment.WriteTo);
        var reopened = Open(valid, segment.Descriptor.Id);
        for (int i = 0; i < length; ++i) Assert.Equal(rows[i], reopened.Location(i));
        const int lastPack = 64 + 32 * length + (length - 1) * 4;
        const int lastFrame = lastPack + length * 4;
        foreach (var (position, value) in new[] { (lastPack, packs), (lastFrame, -1), (lastFrame, 256) })
        {
            var bad = valid.ToArray();
            WriteInt32LittleEndian(bad.AsSpan(position), value);
            var pin = new SegmentId(Reseal(bad));
            Assert.Throws<InvalidDataException>(() => Open(bad, pin));
        }
    }

    [Fact]
    public void DigestIdentityAndExactLengthAreMandatory()
    {
        var segment = Fixture();
        var id = segment.Descriptor.Id;
        var bytes = Serialize(segment.WriteTo);
        for (int i = 0; i < bytes.Length; i++)
            Assert.Throws<InvalidDataException>(() => Open(bytes[..i], id));
        Assert.Throws<InvalidDataException>(() => Open([.. bytes, 0], id));
        Assert.Throws<InvalidDataException>(() => Open(bytes, new(Id(99))));
        bytes[^1] ^= 1;
        Assert.Throws<InvalidDataException>(() => Open(bytes, id));
        bytes[^1] ^= 1;
        bytes[288] ^= 1; // CRC column, no effect on structural validation.
        Assert.Throws<InvalidDataException>(() => Open(bytes, id));
        Reseal(bytes);
        Assert.Throws<InvalidDataException>(() => Open(bytes, id));
    }

    [Fact]
    public void ImpossibleDimensionsStopAtTheHeader()
    {
        var data = Serialize(Fixture().WriteTo);
        foreach (int field in new[] { 16, 20, 24 })
        {
            byte[] copy = data.ToArray();
            WriteUInt32LittleEndian(copy.AsSpan(field), uint.MaxValue);
            using var source = new MemoryStream(copy);
            var id = new SegmentId(Reseal(copy));
            Assert.Throws<IndexLimitException>(() => IndexSegment.Open(source, id, new()));
            Assert.Equal(64, source.Position);
        }

        Reject<InvalidDataException>(b => WriteInt32LittleEndian(b.AsSpan(16), 0));
        Reject<InvalidDataException>(b => WriteInt32LittleEndian(b.AsSpan(24), 6));
        Reject<InvalidDataException>(b => WriteInt32LittleEndian(b.AsSpan(20), 1));
        Reject<InvalidDataException>(b => b[0] ^= 1);
        Reject<InvalidDataException>(b => b[10] ^= 1);
        foreach (int at in new[] { 8, 12, 14, 28, 63 })
            Reject<NotSupportedException>(b => b[at] = 0xff);
    }

    private static void Reject<T>(Action<byte[]> mutate) where T : Exception
    {
        var bytes = Serialize(Fixture().WriteTo);
        mutate(bytes);
        var id = new SegmentId(Reseal(bytes));
        Assert.Throws<T>(() => Open(bytes, id));
    }

    [Fact]
    public void RejectsResealedKeyParentAndPackCorruption()
    {
        Reject<InvalidDataException>(b => b[64] = 255);
        Reject<InvalidDataException>(b => b.AsSpan(64, 32).CopyTo(b.AsSpan(96)));
        Reject<InvalidDataException>(b => b[Parents] = 3);
        Reject<InvalidDataException>(b => b[Parents] = 2);
        Reject<InvalidDataException>(b => WriteInt32LittleEndian(b.AsSpan(Parents), -1));
        Reject<InvalidDataException>(b => b[Packs + 12] = 0);
        Reject<InvalidDataException>(b => b[Packs] = 2);
        Reject<InvalidDataException>(b => b[Raw + 16] = 4);
        Reject<InvalidDataException>(b => b.AsSpan(Table, 32).CopyTo(b.AsSpan(Table + 76)));
        Reject<InvalidDataException>(b => b[Table] = 255);
        Reject<InvalidDataException>(b => WriteInt32LittleEndian(b.AsSpan(Table + 72), 0));
        Reject<InvalidDataException>(b => WriteInt64LittleEndian(b.AsSpan(Table + 64), 407));
        Reject<IndexLimitException>(b => WriteUInt64LittleEndian(b.AsSpan(Table + 64), ulong.MaxValue));
        Reject<IndexLimitException>(b => WriteUInt32LittleEndian(b.AsSpan(Table + 72), uint.MaxValue));
    }

    [Fact]
    public void RejectsResealedFrameAliasesAndRangesInPhysicalOrder()
    {
        Reject<InvalidDataException>(b => b[Frames + 4] = 1); // ordinal reused by another key
        Reject<InvalidDataException>(b => b[Frames + 4] = 4);
        Reject<InvalidDataException>(b => WriteInt32LittleEndian(b.AsSpan(Frames), -1));
        Reject<InvalidDataException>(b => b[Offsets] = 63);
        Reject<InvalidDataException>(b => b[Offsets + 16] = 65); // gap after empty frame
        Reject<InvalidDataException>(b => b[Offsets + 8] = 69); // last end short
        Reject<InvalidDataException>(b => b[Offsets + 8] = 71); // last end long
        Reject<InvalidDataException>(b => b[Stored + 8] = 3);
        Reject<InvalidDataException>(b => b[Encodings] = 1); // zero stored zstd
        Reject<NotSupportedException>(b => b[Encodings] = 2);
        Reject<InvalidDataException>(b => WriteUInt64LittleEndian(b.AsSpan(Offsets + 8), ulong.MaxValue));
        Reject<InvalidDataException>(b =>
        {
            // Ordinals 1 and 3 overlap by one byte. Both still end within the payload.
            b[Offsets + 8] = 67;
            WriteInt64LittleEndian(b.AsSpan(Table + 64), 414);
        });
    }

    [Fact]
    public void MissingFrameCannotAccountForAnUnrepresentableGap()
    {
        var limits = new IndexLimits { Pack = new() { MaxStoredBytes = 9 } };
        IndexSegment WithGap(long gap, IndexLimits policy)
        {
            var bytes = Serialize(Fixture().WriteTo);
            WriteInt64LittleEndian(bytes.AsSpan(Offsets + 8), 68 + gap);
            WriteInt64LittleEndian(bytes.AsSpan(Table + 64), 415 + gap);
            return Open(bytes, new(Reseal(bytes)), policy);
        }

        Assert.Equal(77, WithGap(9, limits).Location(1).Frame.Offset);
        Assert.Throws<IndexLimitException>(() => WithGap(10, limits));
        // One referenced frame. Its prefix (ordinal 1) or suffix (ordinal 2)
        // has exactly one omitted frame available for a 2^32-byte gap.
        var large = new IndexLimits { Pack = new() { MaxPhysicalBytes = long.MaxValue, MaxStoredBytes = int.MaxValue } };
        var (rows, table) = Input();
        foreach (bool prefix in new[] { true, false })
        {
            var bytes = Serialize(IndexSegment.Create([rows[4]], table, new()).WriteTo);
            const long gap = 1L << 32;
            WriteInt32LittleEndian(bytes.AsSpan(100), prefix ? 1 : 2);
            WriteInt64LittleEndian(bytes.AsSpan(104), prefix ? 64 + gap : 64);
            WriteInt64LittleEndian(bytes.AsSpan(126 + 64), 412 + gap);
            var id = new SegmentId(Reseal(bytes));
            Assert.Throws<InvalidDataException>(() => Open(bytes, id, large));
        }
    }

    [Fact]
    public void RelaxedPackPolicyCannotBypassRuntimeArrayLimits()
    {
        var large = new IndexLimits
        {
            Pack = new()
            {
                MaxFrames = int.MaxValue, MaxIndexBytes = int.MaxValue, MaxStoredBytes = int.MaxValue,
                MaxPhysicalBytes = long.MaxValue, MaxMetadataBytes = long.MaxValue
            }
        };
        var (rows, table) = Input();
        var id = rows[0].PackId;
        int maximum = Array.MaxLength / 60;
        table[id] = table[id] with { FrameCount = maximum, PhysicalBytes = 168L + maximum * 60L };
        var valid = IndexSegment.Create([rows[0]], table, large);
        var bytes = Serialize(valid.WriteTo);
        WriteInt64LittleEndian(bytes.AsSpan(126 + 64), 168L + (maximum + 1L) * 60);
        WriteInt32LittleEndian(bytes.AsSpan(126 + 72), maximum + 1);
        var pin = new SegmentId(Reseal(bytes));
        Assert.Throws<IndexLimitException>(() => Open(bytes, pin, large));
        table[id] = table[id] with { FrameCount = 2, PhysicalBytes = 288L + Array.MaxLength + 1 };
        Assert.Throws<IndexLimitException>(() => IndexSegment.Create([rows[0]], table, large));
    }

    [Fact]
    public void ExactLimitsAndCancellation()
    {
        var (rows, table) = Input();
        var exact = new IndexLimits
        {
            MaxSegmentBytes = 502, MaxSegmentLocations = 5, MaxSegmentPacks = 2, MaxCopiesPerKey = 2
        };
        var segment = IndexSegment.Create(rows, table, exact);
        var image = Serialize(segment.WriteTo);
        foreach (var cap in new[]
        {
            exact with { MaxSegmentBytes = 501 }, exact with { MaxSegmentLocations = 4 },
            exact with { MaxSegmentPacks = 1 }, exact with { MaxCopiesPerKey = 1 },
            exact with { Pack = new() { MaxDecodedBytes = 6 } }
        })
        {
            Assert.Throws<IndexLimitException>(() => Open(image, segment.Descriptor.Id, cap));
            Assert.Throws<IndexLimitException>(() => IndexSegment.Create(rows, table, cap));
        }

        using var cts = new CancellationTokenSource();
        using var slow = new ShortReads(image, cts);
        Assert.Throws<OperationCanceledException>(() => IndexSegment.Open(slow, segment.Descriptor.Id, exact, cts.Token));
        Assert.Throws<OperationCanceledException>(() => IndexSegment.Create(rows, table, exact, cts.Token));
    }

    private sealed class ShortReads(byte[] image, CancellationTokenSource? cancel = null) : MemoryStream(image)
    {
        public override int Read(Span<byte> buffer)
        {
            int read = base.Read(buffer[..Math.Min(buffer.Length, 7)]);
            if (Position > 64) cancel?.Cancel();
            return read;
        }
    }

    [Theory]
    [InlineData(3)]    // P + maxFrames == locations
    [InlineData(8190)] // P + maxFrames == 8192
    [InlineData(8191)] // first byte-radix fallback
    public void InvertedPhysicalOrderChecksEveryOrdinalBeforeAndAfterGrouping(int frames)
    {
        var suite = HashSuiteIds.Sha256V1;
        var rows = new RebuiltLocation[2 * frames - 1];
        var table = new Dictionary<PackId, PackDescriptor>();
        int i = 0;
        for (byte p = 1; p <= 2; ++p)
        {
            var id = new PackId(Id(p));
            int count = frames + p - 2;
            table.Add(id, new(id, new(Id(p)), suite, 168 + 61L * count, count));
            for (int ordinal = count - 1; ordinal >= 0; --ordinal, ++i)
            {
                var key = new ChunkObjectKey(suite, new(Id((byte)(i >> 8), (byte)i)));
                rows[i] = new(id, new(key, ordinal, 64 + ordinal, 1, 1, 0, PackEncoding.Raw));
            }
        }
        var original = IndexSegment.Create(rows, table, new());
        var bytes = Serialize(original.WriteTo);
        Assert.Equal(original.Descriptor, Open(bytes, original.Descriptor.Id).Descriptor);
        int packColumn = 64 + 32 * rows.Length, frameColumn = packColumn + 4 * rows.Length;
        int tail = (rows.Length - 1) * 4;
        void Corrupt(int offset, int value)
        {
            var damaged = (byte[])bytes.Clone();
            WriteInt32LittleEndian(damaged.AsSpan(offset), value);
            var pin = new SegmentId(Reseal(damaged));
            Assert.Throws<InvalidDataException>(() => Open(damaged, pin));
        }
        Corrupt(frameColumn, frames - 1); // in the histogram but outside pack 0
        Corrupt(frameColumn + tail, 1); // duplicate
        Corrupt(frameColumn + tail, frames);
        Corrupt(frameColumn + tail, -1);
        Corrupt(packColumn + tail, -1);
        Corrupt(packColumn + tail, 2);
    }

    [Fact]
    public void RejectsMisorderedDuplicateAndForeignRowsAtCreation()
    {
        var (rows, table) = Input();
        Assert.Throws<InvalidDataException>(() => IndexSegment.Create([rows[1], rows[0]], table, new()));
        Assert.Throws<InvalidDataException>(() => IndexSegment.Create([rows[4], rows[0]], table, new()));
        Assert.Throws<InvalidDataException>(() => IndexSegment.Create([rows[0], rows[0]], table, new()));
        var foreign = Input(true).Rows[4];
        Assert.Throws<InvalidDataException>(() => IndexSegment.Create([rows[0], foreign], table, new()));
        table.Remove(rows[0].PackId);
        Assert.Throws<InvalidDataException>(() => IndexSegment.Create(rows, table, new()));
    }

    [Fact]
    public void CatalogChecksHeaderAndCompleteRangeOrderingAfterResealing()
    {
        var descriptor = Fixture().Descriptor;
        var second = descriptor with { Id = new(Id(99)), First = Id(129), Last = Id(255) };
        var catalog = IndexCatalog.Create([new(1, descriptor), new(1, second)], null, new());
        var data = Serialize(catalog.WriteTo);
        Assert.Equal(320, data.Length);
        using var source = new MemoryStream(data);
        Assert.Throws<InvalidDataException>(() => IndexCatalog.Open(source, new(Id(99)), new()));

        void Bad<T>(Action<byte[]> mutate) where T : Exception
        {
            var copy = data.ToArray();
            mutate(copy);
            var pin = new CatalogId(Reseal(copy));
            using var stream = new ShortReads(copy);
            Assert.Throws<T>(() => IndexCatalog.Open(stream, pin, new()));
        }

        Bad<InvalidDataException>(b => b[32] = 1); // parent absent
        Bad<NotSupportedException>(b => b[12] = 2);
        Bad<NotSupportedException>(b => b[31] = 1);
        Bad<NotSupportedException>(b => b[66] = 3);
        Bad<IndexLimitException>(b => WriteUInt32LittleEndian(b.AsSpan(16), uint.MaxValue));
        Bad<IndexLimitException>(b => WriteUInt32LittleEndian(b.AsSpan(68), uint.MaxValue));
        Bad<InvalidDataException>(b => b[192] = 128); // next first equals preceding last
        Bad<InvalidDataException>(b => b[176] = 0); // L0 after L1
        Bad<InvalidDataException>(b => b.AsSpan(144, 32).CopyTo(b.AsSpan(256)));
        Bad<InvalidDataException>(b => b[76] = 1); // five locations cannot fit three keys in one pack
    }
}
