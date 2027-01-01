using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using static System.Buffers.Binary.BinaryPrimitives;

namespace ChunkShift.Repository.PackLab;

internal static partial class V1Segments
{
    internal static object Replay(string directory, string pin, string queryFile, string policy)
    {
        bool cache = policy switch
        {
            "single" => false, "spares" => true,
            _ => throw new ArgumentException("Expected single or spares.", nameof(policy))
        };
        var start = Memory.Read();
        Check(Hash256.TryParseHexLower(pin, out var identity), "Invalid replay catalog.");
        var store = new IndexStore(directory, Policy);
        var catalog = store.OpenCatalog(new(identity));
        var view = new GlobalIndex(store, catalog, reuseImages: cache);
        var queries = new ChunkObjectKey[1000];
        var answers = new IndexHit?[queries.Length];
        using var source = File.OpenRead(queryFile);
        var keys = new byte[queries.Length * 32];
        Check(source.Length == keys.Length, "Wrong query file length.");
        source.ReadExactly(keys);
        for (int i = 0; i < queries.Length; ++i)
            queries[i] = new(Suite, new(Hash256.FromBytes(keys.AsSpan(i * 32, 32))));

        var samples = new List<object>();
        for (int i = 0; i < 6; ++i)
        {
            Array.Clear(answers);
            long images = view.SegmentsOpened, bytes = view.BytesOpened, hits = view.SpareHits;
            var timer = new Timer();
            view.BatchLocate(queries, Record);
            var cost = timer.Stop();
            Check(view.ResidentImageBytes <= view.MaximumResidentBytes, "Image budget exceeded.");
            samples.Add(new
            {
                round = i, cost, opens = view.SegmentsOpened - images, bytes = view.BytesOpened - bytes,
                reused = view.SpareHits - hits, resident = view.ResidentImageBytes, digest = Witness(queries, answers),
                memory = Memory.Read()
            });
        }
        return new
        {
            catalog = pin, policy, budget = Policy.MaxViewBytes, view.MaximumResidentBytes, start,
            keys = Convert.ToHexStringLower(SHA256.HashData(keys)), samples, finish = Memory.Read()
        };

        void Record(int index, IndexHit hit)
        {
            Check(!answers[index].HasValue && hit.Frame.Key == queries[index] && hit.Pack.HashSuite == Suite,
                "Unexpected duplicate or key mismatch.");
            answers[index] = hit;
        }
    }

    private static string Witness(ChunkObjectKey[] queries, IndexHit?[] answers)
    {
        using var digest = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        Span<byte> row = stackalloc byte[135];
        for (int i = 0; i < queries.Length; ++i)
        {
            queries[i].ChunkId.Value.CopyTo(row);
            if (answers[i] is not { } hit)
            {
                row[32] = 0;
                digest.AppendData(row[..33]);
                continue;
            }
            row[32] = 1;
            IndexWire.PackRow(row[33..], hit.Pack);
            var frame = hit.Frame;
            WriteInt32LittleEndian(row[109..], frame.Ordinal);
            WriteInt64LittleEndian(row[113..], frame.Offset);
            WriteInt32LittleEndian(row[121..], frame.RawLength);
            WriteInt32LittleEndian(row[125..], frame.StoredLength);
            WriteUInt32LittleEndian(row[129..], frame.Crc32C);
            WriteUInt16LittleEndian(row[133..], (ushort)frame.Encoding);
            digest.AppendData(row);
        }
        return Convert.ToHexStringLower(digest.GetHashAndReset());
    }
}
