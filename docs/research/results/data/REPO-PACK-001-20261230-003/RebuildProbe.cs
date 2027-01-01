using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository;
using ChunkShift.Repository.Packs;

if (args.Length != 3 || args[0] is not ("p0" or "v1"))
    throw new ArgumentException("Expected p0|v1, fixture directory and number of passes.");
string[] paths = Directory.GetFiles(args[1], "*.pack").OrderDescending(StringComparer.Ordinal).ToArray();
if (paths.Length == 0) throw new InvalidDataException();
var budget = new PackSetLimits();
var limits = new PackLimits();
var old = new RawPackRebuildLimits(new RawPackReadLimits(256L << 20, 65536, 8 << 20, 16 << 20), 1024, 16L << 30, 1_000_000);
int repeats = int.Parse(args[2]);
for (int i = 0; i < repeats; i++)
{
    PackRebuild result = null;
    RebuiltPhysicalIndex p0 = null;
    long alloc = GC.GetTotalAllocatedBytes(true);
    long cpu = Environment.CpuUsage.TotalTime.Ticks;
    long start = Stopwatch.GetTimestamp();
    if (args[0] == "p0") p0 = await RawPackRebuilder.RebuildAsync(paths, old);
    else result = await PackRebuilder.RebuildAsync(paths, limits, budget);
    long ticks = Stopwatch.GetTimestamp() - start;
    long cost = Environment.CpuUsage.TotalTime.Ticks - cpu;
    long bytes = GC.GetTotalAllocatedBytes(true) - alloc;
    // Compare the v1 descriptor and location sequence outside the measured interval.
    using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
    byte[] scratch = new byte[32];
    void Add(Hash256 value)
    {
        value.CopyTo(scratch);
        hash.AppendData(scratch);
    }
    void Number(long number)
    {
        System.Buffers.Binary.BinaryPrimitives.WriteInt64LittleEndian(scratch, number);
        hash.AppendData(scratch, 0, 8);
    }
    int count;
    if (result != null)
    {
        count = result.Locations.Count;
        foreach (var p in result.Packs)
        {
            Add(p.PackId.Value);
            Add(p.PackDigest.Value);
            Number(PackLayout.SuiteCode(p.HashSuite));
            Number(p.PhysicalBytes);
            Number(p.FrameCount);
        }
        foreach (var row in result.Locations)
        {
            var f = row.Frame;
            Add(row.PackId.Value);
            Add(f.Key.ChunkId.Value);
            Number(PackLayout.SuiteCode(f.Key.HashSuite));
            Number(f.Ordinal);
            Number(f.Offset);
            Number(f.RawLength);
            Number(f.StoredLength);
            Number(f.Crc32C);
            Number((ushort)f.Encoding);
        }
    }
    else
    {
        count = p0.GetLocations().Length;
        foreach (var p in p0.GetPacks()) Add(p.Descriptor.PackDigest.Value);
    }
    Console.WriteLine($"{i} {ticks} {Stopwatch.Frequency} {cost} {bytes} {count} {Convert.ToHexStringLower(hash.GetHashAndReset())}");
}
