using System.Diagnostics;
using System.Globalization;

namespace ChunkShift.Repository.VerificationLab;

// Exact ordinal membership alone cannot certify the bytes supplied by a reader.
internal static class OrdinalTrial
{
    private const int Frames = 1_000_000;

    internal static void Run(TextWriter writer)
    {
        writer.WriteLine("sample\tworkload\tstructure\tframes\ttouched\tprobes\thits\tstructure_bytes\tallocated_bytes\tbytes_per_touched\tinsert_ns\tlookup_ns");

        int[] order = Enumerable.Range(0, Frames).ToArray();
        int[] probes = (int[])order.Clone();
        var random = new Random(139);
        random.Shuffle(order);
        random.Shuffle(probes);

        RunWorkload("sparse", order.AsSpan(0, 128), probes, writer);
        RunWorkload("dense", order.AsSpan(0, 750_000), probes, writer);
    }

    private static void RunWorkload(string workload, ReadOnlySpan<int> touched, int[] probes, TextWriter writer)
    {
        var expected = new bool[Frames];
        foreach (int ordinal in touched)
            expected[ordinal] = true;

        // Warm up each case once, then rotate the first structure for each sample.
        for (int sample = 0; sample <= 5; sample++)
        {
            for (int i = 0; i < 3; i++)
            {
                switch ((sample + i) % 3)
                {
                    case 0: Measure("bitmap", touched, static _ => new Bitmap(Frames)); break;
                    case 1: Measure("hashset", touched, static size => new SparseSet(size)); break;
                    case 2: Measure("block-bitmap", touched, static _ => new BlockBitmap(Frames)); break;
                }
            }

            void Measure<T>(string name, ReadOnlySpan<int> inserts, Func<int, T> create) where T : struct, IOrdinals
            {
                // Every allocated array is retained. The set knows the exact final count
                // (optimistic, no resizes), so build allocations estimate structure size.
                long before = GC.GetAllocatedBytesForCurrentThread();
                long start = Stopwatch.GetTimestamp();
                T set = create(inserts.Length);
                foreach (int ordinal in inserts)
                    set.Add(ordinal);
                double insertNs = Stopwatch.GetElapsedTime(start).TotalNanoseconds;
                long structureBytes = GC.GetAllocatedBytesForCurrentThread() - before;

                int hits = 0;
                start = Stopwatch.GetTimestamp();
                foreach (int ordinal in probes)
                    hits += set.Contains(ordinal) ? 1 : 0;
                double lookupNs = Stopwatch.GetElapsedTime(start).TotalNanoseconds;
                long allocated = GC.GetAllocatedBytesForCurrentThread() - before;

                if (hits != inserts.Length)
                    throw new InvalidDataException($"{name} reported {hits} hits for {inserts.Length} entries.");
                for (int ordinal = 0; ordinal < Frames; ordinal++)
                    if (set.Contains(ordinal) != expected[ordinal])
                        throw new InvalidDataException($"{name} membership mismatch at ordinal {ordinal}.");

                if (sample > 0)
                    writer.WriteLine(string.Create(CultureInfo.InvariantCulture,
                        $"{sample}\t{workload}\t{name}\t{Frames}\t{inserts.Length}\t{probes.Length}\t{hits}\t" +
                        $"{structureBytes}\t{allocated}\t{(double)structureBytes / inserts.Length:F3}\t{insertNs:F0}\t{lookupNs:F0}"));
            }
        }
    }

    private interface IOrdinals
    {
        void Add(int ordinal);
        bool Contains(int ordinal);
    }

    private readonly struct Bitmap(int frames) : IOrdinals
    {
        private readonly ulong[] _words = new ulong[(frames + 63) / 64];
        public void Add(int ordinal) => _words[ordinal / 64] |= 1UL << (ordinal % 64);
        public bool Contains(int ordinal) => (_words[ordinal / 64] & (1UL << (ordinal % 64))) != 0;
    }

    private readonly struct SparseSet(int size) : IOrdinals
    {
        private readonly HashSet<int> _set = new(size);
        public void Add(int ordinal) => _set.Add(ordinal);
        public bool Contains(int ordinal) => _set.Contains(ordinal);
    }

    private readonly struct BlockBitmap(int frames) : IOrdinals
    {
        private const int BlockBits = 4096;
        private readonly ulong[]?[] _blocks = new ulong[(frames + BlockBits - 1) / BlockBits][];

        public void Add(int ordinal)
        {
            ulong[] block = _blocks[ordinal / BlockBits] ??= new ulong[BlockBits / 64];
            block[ordinal % BlockBits / 64] |= 1UL << (ordinal % 64);
        }

        public bool Contains(int ordinal) =>
            _blocks[ordinal / BlockBits] is { } block &&
            (block[ordinal % BlockBits / 64] & (1UL << (ordinal % 64))) != 0;
    }
}
