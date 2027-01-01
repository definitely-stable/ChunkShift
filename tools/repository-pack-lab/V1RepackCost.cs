using System.Buffers.Binary;
using System.Diagnostics;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Collection;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

internal static class V1RepackCost
{
    // One warm overlap fixture. Compare transfer kernels after identical
    // verification, then time a complete publication and a separate sweep.
    internal static async Task<object> RunAsync(string directory)
    {
        const int rows = 512, size = 4096;
        PublicationFiles.CreateCollectible(directory, TimeSpan.Zero);
        var store = new RepositoryStore(directory);
        var limits = new PackLimits();
        var suite = HashSuiteIds.Sha256V1;

        var keys = new List<ChunkObjectKey>();
        var packs = new List<PackDescriptor>();
        byte[] raw = new byte[size];
        for (int n = 0; n < 2; ++n)
        {
            using var ingest = new PackIngest(directory, new() { CompressionLevel = 3 });
            var random = new Random(147);
            for (int i = 0; i < rows; ++i)
            {
                if (i % 2 == 0) random.NextBytes(raw);
                else Array.Clear(raw);
                BinaryPrimitives.WriteInt32LittleEndian(raw, i < rows / 2 ? i : i + n * rows);
                using var digest = new ChunkDigest(suite);
                digest.Append(raw);
                var key = new ChunkObjectKey(suite, digest.Finish());
                keys.Add(key);
                await ingest.AppendAsync(raw, key).ConfigureAwait(false);
            }
            packs.Add((await ingest.CompleteAsync().ConfigureAwait(false)).Packs.Single());
        }
        var basis = (await store.PublishAsync("main", null, packs).ConfigureAwait(false)).Head;
        using var marks = LiveKeySet.Create(keys, directory, 128, default);
        if (marks.Count != 768) throw new InvalidDataException("Incorrect mark count.");
        var joins = new List<double>();
        using (var view = store.Open(basis))
        {
            for (int i = 0; i <= 5; i++)
            {
                long start = Stopwatch.GetTimestamp();
                var stats = PackLiveness.Join(view, marks, true, null, default);
                if (i != 0) joins.Add(Stopwatch.GetElapsedTime(start).TotalMilliseconds);
                if (stats.Values.Sum(p => p.SelectedFrames) != marks.Count ||
                    stats.Values.Sum(p => p.LiveFrames) != 2 * rows)
                    throw new InvalidDataException("Incorrect live projection.");
            }
        }
        var samples = new List<object>();
        using (var source = File.OpenRead(Path.Combine(directory, packs[0].PackId.Value.ToHexLower() + ".pack")))
        {
            var verified = await PackVerification.VerifyAsync(source, limits, packs[0], true, default, batchReads: true)
                .ConfigureAwait(false);
            int iteration = 0;
            foreach (bool transfer in new[] { true, false, true, false, false, true })
            {
                using var destination = new MemoryStream(2 << 20);
                using var writer = new PackWriter(destination, suite, limits, limits.MaxPhysicalBytes);
                using var encoder = new PackEncoder(limits, 3);
                var cpu = Environment.CpuUsage.TotalTime;
                long start = Stopwatch.GetTimestamp();
                for (int i = rows / 2; i < rows; ++i)
                {
                    if (transfer) await verified.CopyFrameAsync(i, writer).ConfigureAwait(false);
                    else
                    {
                        var frame = verified.Index.At(i);
                        var bytes = await verified.Index.ReadVerifiedFrameAsync(frame.Key, size).ConfigureAwait(false);
                        await writer.AppendAsync(encoder.Prepare(bytes, frame.Key)).ConfigureAwait(false);
                    }
                }
                var pack = await writer.CompleteAsync().ConfigureAwait(false);
                double ms = Stopwatch.GetElapsedTime(start).TotalMilliseconds;
                double cpuMs = (Environment.CpuUsage.TotalTime - cpu).TotalMilliseconds;
                if (iteration++ >= 2) samples.Add(new { transfer, ms, cpuMs, pack.PhysicalBytes });
                destination.Position = 0;
                var check = await PackReader.VerifyAsync(destination, limits, pack).ConfigureAwait(false);
                if (pack.FrameCount != rows / 2) throw new InvalidDataException("Wrong destination count.");
                for (int i = 0; i < pack.FrameCount; ++i)
                    if (check.Index.At(i).Key != verified.Index.At(i + rows / 2).Key)
                        throw new InvalidDataException("Wrong destination key.");
            }
        }
        var clock = Stopwatch.StartNew();
        var published = await store.RepackAsync(basis, collapseAlternates: true, runKeys: 128).ConfigureAwait(false);
        double publishMs = clock.Elapsed.TotalMilliseconds;
        clock.Restart();
        var ticket = store.Retire(basis);
        int deleted = await store.SweepAsync(ticket).ConfigureAwait(false);
        double sweepMs = clock.Elapsed.TotalMilliseconds;
        using var final = store.Open("main");
        await final.VerifyAsync().ConfigureAwait(false);
        long oldBytes = packs.Sum(p => p.PhysicalBytes);
        long newBytes = final.Root.PhysicalBytes;
        if (deleted != 1 || final.Root.Locations != 768 || published.CopiedFrames != 256 ||
            oldBytes - newBytes != published.Packs.Sum(p => p.ReclaimableBytes))
            throw new InvalidDataException("Reclaim mismatch.");
        return new { joins, samples, oldBytes, newBytes, publishMs, sweepMs, deleted, published.CopiedFrames };
    }
}
