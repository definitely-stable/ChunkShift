using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using static System.Buffers.Binary.BinaryPrimitives;

namespace ChunkShift.Repository.Tests.Catalogs;

public sealed class CatalogWireTests
{
    // Independent Python struct.pack / hashlib.sha256 images. Pack order crosses
    // suites, and two manifests have the same ID in different suites.
    private static byte[] Root() => Convert.FromHexString(
        "4353524f4f543031010040000000000002000000030000000000000000000000" +
        "0000000000000000000000000000000000000000000000000000000000000000" +
        "020000007f00000000000000000000000000000000000000000000000000000000000000" +
        "2100000000000000000000000000000000000000000000000000000000000000f50100000000000002000000" +
        "010000008000000000000000000000000000000000000000000000000000000000000000" +
        "2200000000000000000000000000000000000000000000000000000000000000310100000000000001000000" +
        "010000004000000000000000000000000000000000000000000000000000000000000000" +
        "51000000000000000000000000000000000000000000000000000000000000000601000000000000" +
        "010000004200000000000000000000000000000000000000000000000000000000000000" +
        "52000000000000000000000000000000000000000000000000000000000000000c00000000000000" +
        "020000004000000000000000000000000000000000000000000000000000000000000000" +
        "53000000000000000000000000000000000000000000000000000000000000001500000000000000" +
        "cb3824c88512fa5a5855eec7e0cac103a3f179311fc99049aae193c790924f96");

    private static byte[] Generation() => Convert.FromHexString(
        "43535245504730310100a0000100000008070605040302010000000000000000" +
        "2800000000000000000000000000000000000000000000000000000000000000" +
        "cb3824c88512fa5a5855eec7e0cac103a3f179311fc99049aae193c790924f96" +
        "3300000000000000000000000000000000000000000000000000000000000000" +
        "4400000000000000000000000000000000000000000000000000000000000000" +
        "b1b092388b1de371f6edac90d94bffe5bef93981159a15cf5e3dccf9888de3d0");

    private const string Name = "main-2";
    private const long Sequence = 0x0102030405060708;
    private static byte[] Ref() => Convert.FromHexString(
        "4353524546303031010060000000000008070605040302010000000000000000" +
        "040264644dd55339c009263b1a7860f6680863e83b8113b623cb954cb4529147" +
        "b1b092388b1de371f6edac90d94bffe5bef93981159a15cf5e3dccf9888de3d0" +
        "19923836b48e3b6237c8a4a050582622b0cdaee6ff38dd8f223fc0b6f071ab41");

    private static Hash256 Id(byte first)
    {
        var bytes = new byte[32];
        bytes[0] = first;
        return Hash256.FromBytes(bytes);
    }

    private static Hash256 Pin(byte[] data) => Hash256.FromBytes(data.AsSpan(^32));

    private static byte[] Reseal(byte[] data)
    {
        SHA256.HashData(data.AsSpan(..^32), data.AsSpan(^32));
        return data;
    }

    private static RepositoryRoot OpenRoot(byte[] data, RepositoryLimits? limits = null, Hash256? pin = null)
    {
        using var file = new MemoryStream(data);
        return RepositoryRoot.Open(file, new(pin ?? Pin(data)), limits ?? new(), default);
    }

    private static CatalogGeneration OpenGeneration(byte[] data, Hash256? pin = null)
    {
        using var file = new MemoryStream(data);
        return CatalogGeneration.Open(file, new(pin ?? Pin(data)));
    }

    private static RepositoryHead OpenRef(byte[] data, string name = Name)
    {
        using var file = new MemoryStream(data);
        return CatalogGeneration.ReadRef(file, name);
    }

    [Fact]
    public void IndependentImagesBindEveryDescriptorAndTheNamedRef()
    {
        var root = OpenRoot(Root());
        var sha = HashSuiteIds.Sha256V1;
        var blake = HashSuiteIds.Blake3256V1;
        Assert.Equal(3, root.Locations);
        Assert.Equal(new PackDescriptor(new(Id(127)), new(Id(0x21)), sha, 501, 2), root.Packs[0]);
        Assert.Equal(new PackDescriptor(new(Id(128)), new(Id(0x22)), blake, 305, 1), root.Packs[1]);
        Assert.Equal(new ManifestDescriptor(blake, new(Id(64)), Id(0x51), 262), root.Manifests[0]);
        Assert.Equal(new ManifestDescriptor(blake, new(Id(66)), Id(0x52), 12), root.Manifests[1]);
        Assert.Equal(new ManifestDescriptor(sha, new(Id(64)), Id(0x53), 21), root.Manifests[2]);
        using var copy = new MemoryStream();
        RepositoryRoot.Create(root.Packs, root.Manifests, new(), default).WriteTo(copy);
        Assert.Equal(Root(), copy.ToArray());

        var generation = OpenGeneration(Generation());
        var predecessor = new RepositoryHead(new(Id(0x28)), Sequence - 1);
        Assert.Equal(predecessor.Id, generation.Parent);
        Assert.Equal(root.Id, generation.Root);
        Assert.Equal(new CatalogId(Id(0x33)), generation.Catalog);
        Assert.Equal(Id(0x44), generation.IndexSpace);
        Assert.Equal(Sequence, generation.Head.Sequence);
        Assert.Equal(generation.Head, OpenRef(Ref()));
        Assert.Equal(Generation(), CatalogGeneration.Encode(predecessor, root.Id, Id(0x44), new(Id(0x33))));
        Assert.Equal(Ref(), CatalogGeneration.EncodeRef(Name, generation.Head));
    }

    [Fact]
    public void RejectEveryPrefixTrailingDataAndCorruptFooter()
    {
        Sweep(Root(), (data, pin) => OpenRoot(data, pin: pin));
        Sweep(Generation(), (data, pin) => OpenGeneration(data, pin));
        Sweep(Ref(), (data, _) => OpenRef(data));

        static void Sweep(byte[] image, Action<byte[], Hash256> open)
        {
            var pin = Pin(image);
            for (int n = 0; n < image.Length; n++)
                Assert.Throws<InvalidDataException>(() => open(image[..n], pin));
            Assert.Throws<InvalidDataException>(() => open([.. image, 0], pin));
            image[^1] ^= 1;
            Assert.Throws<InvalidDataException>(() => open(image, pin));
        }
    }

    [Fact]
    public void ResealedSubstitutionsCannotSatisfyExistingPinsOrAnotherRefName()
    {
        var root = Root();
        root[100] ^= 1; // PackDigest
        Assert.Throws<InvalidDataException>(() => OpenRoot(Reseal(root), pin: Pin(Root())));
        var generation = Generation();
        generation[64] ^= 1; // RootId
        Assert.Throws<InvalidDataException>(() => OpenGeneration(Reseal(generation), Pin(Generation())));
        var pointer = Ref();
        Assert.Throws<InvalidDataException>(() => OpenRef(pointer, "main-3"));
        pointer[32] ^= 1;
        Assert.Throws<InvalidDataException>(() => OpenRef(Reseal(pointer)));
        pointer = Ref();
        pointer[64] ^= 1;
        Assert.Throws<InvalidDataException>(() => OpenRef(pointer));
    }

    [Fact]
    public void ResealedHeadersRejectUnknownVersionsFlagsAndNonzeroReservedBytes()
    {
        Check(Root, data => OpenRoot(data), 64);
        Check(Generation, data => OpenGeneration(data), 32);
        Check(Ref, data => OpenRef(data), 32);

        static void Check(Func<byte[]> make, Action<byte[]> open, int end)
        {
            for (int i = 0; i < end; i++)
            {
                if (i is >= 16 and < 24) continue; // dimensions or sequence
                var image = make();
                image[i] ^= 0x80;
                Reseal(image);
                if (i is 8 or 9) Assert.Throws<NotSupportedException>(() => open(image));
                else Assert.Throws<InvalidDataException>(() => open(image));
            }
        }
    }

    [Theory]
    [InlineData(64)]
    [InlineData(144)]
    [InlineData(224)]
    [InlineData(300)]
    [InlineData(376)]
    public void EachMembershipRowChecksSuiteAndReservedFields(int offset)
    {
        var image = Root();
        image[offset] = 0;
        Assert.Throws<NotSupportedException>(() => OpenRoot(Reseal(image)));
        image = Root();
        image[offset + 3] = 1;
        Assert.Throws<InvalidDataException>(() => OpenRoot(Reseal(image)));
    }

    [Theory]
    [InlineData(16, 1)]   // missing pack row
    [InlineData(20, 4)]   // surplus manifest row
    [InlineData(148, 127)] // duplicate PackId across suites
    [InlineData(148, 126)] // reversed PackId order
    [InlineData(304, 64)]  // duplicate manifest in one suite
    [InlineData(304, 63)]  // reversed manifest order
    [InlineData(376, 1)]   // last manifest no longer follows the preceding one
    public void NoncanonicalMembershipFailsAfterResealing(int offset, int value)
    {
        var data = Root();
        data[offset] = (byte)value;
        Assert.Throws<InvalidDataException>(() => OpenRoot(Reseal(data)));
    }

    [Theory]
    [InlineData(16, 4)]   // pack count
    [InlineData(20, 4)]   // manifest count
    [InlineData(132, 8)]  // pack bytes
    [InlineData(140, 4)]  // frame count
    [InlineData(292, 8)]  // manifest bytes
    public void RootDimensionsDoNotWrapOrAcceptImpossibleGeometry(int offset, int width)
    {
        var data = Root();
        data.AsSpan(offset, width).Fill(0xff);
        Assert.Throws<IndexLimitException>(() => OpenRoot(Reseal(data)));
        data.AsSpan(offset, width).Clear();
        Assert.Throws<InvalidDataException>(() => OpenRoot(Reseal(data)));
    }

    [Fact]
    public void EnforceIndividualAndAggregateLimitsBeforeAllocationOrAddition()
    {
        var data = Root();
        var exact = new RepositoryLimits
        {
            MaxRootBytes = data.Length, MaxManifests = 3, MaxManifestBytes = 262, MaxTotalManifestBytes = 295,
            Index = new() { MaxPacks = 2, MaxPhysicalBytes = 806, MaxLocations = 3 }
        };
        Assert.Equal(3, OpenRoot(data, exact).Locations);
        Assert.Throws<IndexLimitException>(() => OpenRoot(data, exact with { MaxRootBytes = data.Length - 1 }));
        Assert.Throws<IndexLimitException>(() => OpenRoot(data, exact with { MaxManifests = 2 }));
        Assert.Throws<IndexLimitException>(() => OpenRoot(data, exact with { MaxManifestBytes = 261 }));
        Assert.Throws<IndexLimitException>(() => OpenRoot(data, exact with { MaxTotalManifestBytes = 294 }));
        Assert.Throws<IndexLimitException>(() => OpenRoot(data, exact with { Index = new() { MaxPacks = 1 } }));
        Assert.Throws<IndexLimitException>(() => OpenRoot(data, exact with { Index = new() { MaxLocations = 2 } }));
        Assert.Throws<IndexLimitException>(() => OpenRoot(data, exact with { Index = new() { MaxPhysicalBytes = 805 } }));
        WriteInt64LittleEndian(data.AsSpan(292), long.MaxValue);
        Assert.Throws<IndexLimitException>(() => OpenRoot(Reseal(data), exact with
        {
            MaxManifestBytes = long.MaxValue, MaxTotalManifestBytes = long.MaxValue
        }));
    }

    [Fact]
    public void LargeRowProductsCannotAliasSmallRootLengths()
    {
        // Adding these counts adds exactly five and nineteen multiples
        // of 2^32 bytes, respectively. Neither count exceeds its own limit.
        var limits = new RepositoryLimits
        {
            MaxManifests = (1 << 30) + 3, Index = new() { MaxPacks = (1 << 28) + 2 }
        };
        Assert.Equal(Root().Length, limits.Size(2, 3));
        Assert.Throws<IndexLimitException>(() => limits.Size(limits.Index.MaxPacks, 3));
        Assert.Throws<IndexLimitException>(() => limits.Size(2, limits.MaxManifests));
    }

    [Fact]
    public void PredecessorFlagAndSequenceAgreeEvenAtTheLimits()
    {
        var data = Generation();
        data[12] = 0;
        Assert.Throws<InvalidDataException>(() => OpenGeneration(Reseal(data)));
        WriteInt64LittleEndian(data.AsSpan(16), 1);
        Assert.Throws<InvalidDataException>(() => OpenGeneration(Reseal(data))); // stray parent
        data[32] = 0;
        Assert.Null(OpenGeneration(Reseal(data)).Parent);
        data[12] = 1;
        Assert.Throws<InvalidDataException>(() => OpenGeneration(Reseal(data)));
        WriteInt64LittleEndian(data.AsSpan(16), long.MaxValue);
        var last = OpenGeneration(Reseal(data));
        Assert.Equal(new GenerationId(default), last.Parent);
        Assert.Throws<IndexLimitException>(() => CatalogGeneration.Encode(last.Head, default, default, default));
        Assert.Throws<IndexLimitException>(() => CatalogGeneration.Encode(new RepositoryHead(), default, default, default));
        Assert.Throws<ArgumentOutOfRangeException>(() => CatalogGeneration.EncodeRef(Name, default));
        Check(Generation(), image => OpenGeneration(image));
        Check(Ref(), image => OpenRef(image));

        static void Check(byte[] image, Action<byte[]> open)
        {
            WriteInt64LittleEndian(image.AsSpan(16), 0);
            Assert.Throws<InvalidDataException>(() => open(Reseal(image)));
            WriteUInt64LittleEndian(image.AsSpan(16), 1UL << 63);
            Assert.Throws<IndexLimitException>(() => open(Reseal(image)));
        }
    }

    [Theory]
    [InlineData("")]
    [InlineData("-x")]
    [InlineData("9x")]
    [InlineData("Main")]
    [InlineData("main/../x")]
    [InlineData("a\\b")]
    [InlineData("main\0")]
    [InlineData("m\u0430in")] // Cyrillic a
    public void InvalidRefNamesFailBeforeWritingOrReading(string name)
    {
        Assert.Throws<ArgumentException>(() => CatalogGeneration.EncodeRef(name, new(default, 1)));
        Assert.Throws<ArgumentException>(() => OpenRef(Ref(), name));
    }

    [Fact]
    public void RefNameLengthIsBounded()
    {
        var name = new string('a', 48);
        var head = new RepositoryHead(default, 1);
        Assert.Equal(head, OpenRef(CatalogGeneration.EncodeRef(name, head), name));
        Assert.Throws<ArgumentException>(() => CatalogGeneration.EncodeRef(name + 'a', head));
    }

    [Fact]
    public void WholeObjectReadsResetPositionAndRejectGrowthDuringRead()
    {
        Check(Root(), (stream, pin) => RepositoryRoot.Open(stream, new(pin), new(), default));
        Check(Generation(), (stream, pin) => CatalogGeneration.Open(stream, new(pin)));
        Check(Ref(), (stream, _) => CatalogGeneration.ReadRef(stream, Name));

        static void Check(byte[] data, Action<Stream, Hash256> read)
        {
            using var offset = new MemoryStream(data) { Position = 1 };
            read(offset, Pin(data));
            Assert.Equal(data.Length, offset.Position);
            using var growing = new GrowingStream(data);
            Assert.Throws<InvalidDataException>(() => read(growing, Pin(data)));
        }
    }

    private sealed class GrowingStream(byte[] image) : MemoryStream(image)
    {
        public override long Length => base.Length + (Position == base.Length ? 1 : 0);
    }
}
