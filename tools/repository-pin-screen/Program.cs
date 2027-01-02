using System.Collections.Concurrent;
using System.Diagnostics;
using System.Net.Http.Headers;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using ChunkShift.Repository.Remote;
using ChunkShift.Repository.Tests;
using ChunkShift.Repository.Tests.Remote;

namespace ChunkShift.Repository.PinScreen;

internal static class Program
{
    private static readonly RepositoryLimits Split = new() { Index = new() { MaxSegmentLocations = 2 } };
    private sealed record Source(string Path, byte[] Bytes, int FirstCut, PackDescriptor Pack, long UniqueBytes);
    private sealed record Slice(string Name, int Ordinal, int Offset, int Length, byte[] Source);
    private readonly record struct Budget(long Bytes, int Files, long View, long Decoded, long Pack);

    private static void Check(bool success, string message)
    {
        if (!success) throw new InvalidDataException(message);
    }

    private static void Emit(object record) => Console.WriteLine(JsonSerializer.Serialize(record));

    private static async Task<Source> StageAsync(string directory, bool indexed)
    {
        byte[] data = indexed ? new byte[12 << 20] : new byte[3 << 20];
        if (indexed)
        {
            Shake256.HashData("indexed"u8, data.AsSpan(0, 4 << 20));
            Array.Copy(data, 0, data, 4 << 20, 4 << 20);
            Array.Copy(data, 0, data, 8 << 20, 4 << 20);
        }
        else Shake256.HashData("forward"u8, data);

        var suite = HashSuiteIds.Sha256V1;
        string path = Path.Combine(directory, indexed ? "indexed.input" : "forward.input");
        using var source = new MemoryStream(data);
        using (var file = File.Create(path))
            await ChunkManifest.CreateAsync(source, file, new() { HashSuite = suite, IncludeBlockIndex = indexed });
        source.Position = 0;
        using var ingest = new PackIngest(directory, new());
        int first = 0;
        await ChunkScanner.ScanAsync(source, (chunk, bytes, ct) =>
        {
            if (first == 0) first = bytes.Length;
            return ingest.AppendAsync(bytes, new ChunkObjectKey(suite, chunk.Id), ct);
        }, new ChunkScanOptions { HashSuite = suite });
        var result = await ingest.CompleteAsync();
        Check(result.StoredBytes == result.UniqueRawBytes, "Expected raw data.");
        return new(path, data, first, result.Packs.Single(), result.UniqueRawBytes);
    }

    private static async Task Main()
    {
        string work = Directory.CreateTempSubdirectory("pin-screen-").FullName;
        try
        {
            await using var target = new CommitOrigin();
            string origin = Directory.CreateDirectory(Path.Combine(work, "source")).FullName;
            var indexed = await StageAsync(origin, true);
            var forward = await StageAsync(origin, false);
            var repo = new RepositoryStore(origin, Split);
            var head = (await repo.PublishAsync("main", null, [indexed.Pack, forward.Pack],
                [indexed.Path, forward.Path])).Head;
            RemotePublication publication;
            using (var writer = new RemotePublisher(target.Origin, new(true, true), limits: Split))
                publication = await writer.PublishAsync(origin, "main", head, null);
            int i;
            using (var view = repo.Open(head))
            {
                var digest = Hash256.FromBytes(SHA256.HashData(File.ReadAllBytes(indexed.Path)));
                i = Enumerable.Range(0, 2).Single(j => view.Root.Manifests[j].Digest == digest);
            }
            Directory.Delete(origin, true);
            target.Calls.Clear();
            var slices = new Slice[]
            {
                new("byte", i, 17, 1, indexed.Bytes),
                new("cut", 1 - i, forward.FirstCut - 25, 61, forward.Bytes),
                new("repeat", i, 37, indexed.Bytes.Length - 110, indexed.Bytes)
            };
            var files = target.Files.OrderBy(f => f.Key, StringComparer.Ordinal).ToArray();
            var ids = files.Select((item, id) => (item.Key, id)).ToDictionary(x => x.Key, x => x.id);
            var images = files.Where(f => Path.GetExtension(f.Key) == ".gix").ToArray();
            Check(images.Length >= 32 && publication.Receipt != null, "Fixture coverage.");
            var budget = new Budget(files.Where(f => Path.GetExtension(f.Key) != ".pack").Sum(f => f.Value.LongLength),
                files.Length - 3, images.Max(f => f.Value.Length), indexed.UniqueBytes + forward.UniqueBytes,
                Math.Max(indexed.UniqueBytes, forward.UniqueBytes));
            Emit(new
            {
                Kind = "inventory", publication.Verified, publication.VerifiedBytes,
                Objects = files.Select(f => new
                {
                    Name = f.Key, Bytes = f.Value.Length, Image = Path.GetExtension(f.Key) == ".pack" ? null : f.Value
                })
            });
            await new Screen(work, target, publication, ids).RunAsync(slices, budget);
            using var process = Process.GetCurrentProcess();
            Emit(new { Kind = "end", Runtime = Environment.Version.ToString(), process.PeakWorkingSet64 });
        }
        finally { Directory.Delete(work, true); }
    }

    private sealed class Screen(string work, CommitOrigin target, RemotePublication receipt, Dictionary<string, int> ids)
    {
        private string _directory = "";
        private Budget _budget;
        private int _run;

        private RemoteMetadataCache Empty(Budget budget)
        {
            _budget = budget;
            _directory = Directory.CreateDirectory(Path.Combine(work, $"cache-{++_run}")).FullName;
            var index = Split.Index with
            {
                MaxViewBytes = budget.View, MaxDecodedBytes = budget.Decoded,
                Pack = Split.Index.Pack with { MaxDecodedBytes = budget.Pack }
            };
            return new RemoteMetadataCache(_directory, target.Origin, budget.Bytes, budget.Files,
                limits: Split with { Index = index });
        }

        private int[] Disk()
        {
            var disk = Directory.EnumerateFiles(_directory, "*", SearchOption.AllDirectories)
                .Select(p => new FileInfo(p)).Where(f => f.Name != ".chunkshift-metadata-v1").ToArray();
            Check(disk.Length <= _budget.Files && disk.Sum(f => f.Length) + 128 <= _budget.Bytes, "Disk quota.");
            return disk.Select(f =>
            {
                var key = Path.GetRelativePath(_directory, f.FullName).Replace('\\', '/');
                Check(target.Files[key].Length == f.Length, "Cache extent.");
                return ids[key];
            }).Order().ToArray();
        }

        private int[] Gets()
        {
            var calls = target.Calls.ToArray();
            target.Calls.Clear();
            return calls.Select(c =>
            {
                Check(c.Verb == "GET" && c.Query.Length == 0 && c.Absent == null &&
                    c.Match == (c.Key == "ref-main.head" ? receipt.StrongETag : null), "Metadata GET.");
                return ids[c.Key];
            }).ToArray();
        }

        private Task<RemoteMetadataPin> Full(RemoteMetadataCache cache) =>
            cache.PinAsync("main", receipt.Head, receipt.StrongETag);

        private Task<RemoteMetadataPin> Scoped(RemoteMetadataCache cache, Slice slice) =>
            cache.PinRangeAsync("main", receipt, slice.Ordinal, slice.Offset, slice.Length);

        private async Task DeniedAsync<T>(string test, Func<Task<RemoteMetadataPin>> open) where T : Exception
        {
            try { using var unexpected = await open(); }
            catch (T ex) when (ex.GetType() == typeof(T))
            {
                Emit(new { Kind = "denied", Test = test, Error = ex.GetType().Name,
                    Cache = _run, Budget = _budget, Gets = Gets(), Disk = Disk() });
                return;
            }
            throw new InvalidDataException($"Accepted {test}.");
        }

        internal async Task RunAsync(Slice[] slices, Budget full)
        {
            var one = slices[0];
            Budget tight = default;
            string selected = "", omitted = "";
            foreach (var slice in slices)
            foreach (bool scoped in new[] { false, true })
            {
                using var cache = Empty(full);
                foreach (string phase in new[] { "cold", "warm" })
                {
                    await RestoreAsync(cache, slice, scoped, phase);
                    if (scoped && slice == one && phase == "cold")
                    {
                        var disk = Disk().ToHashSet();
                        var active = ids.Keys.Where(k => disk.Contains(ids[k])).ToArray();
                        selected = active.Single(k => Path.GetExtension(k) == ".gix");
                        omitted = ids.Keys.Single(k => Path.GetExtension(k) == ".csm" && !disk.Contains(ids[k]));
                        tight = full with { Bytes = active.Sum(k => target.Files[k].LongLength) + 128, Files = active.Length };
                    }
                }
            }

            using (var cache = Empty(tight))
            {
                await DeniedAsync<IndexLimitException>("cold-full", () => Full(cache));
                cache.Clear();
                await RestoreAsync(cache, one, true, "tight");
            }
            foreach (var (test, budget) in new[]
            {
                ("bytes", tight with { Bytes = tight.Bytes - 1 }),
                ("files", tight with { Files = tight.Files - 1 }),
                ("view", full with { View = full.View - 1 }),
                ("decoded", full with { Decoded = full.Decoded - 1 }),
                ("pack", full with { Pack = full.Pack - 1 })
            })
            {
                using var cache = Empty(budget);
                await DeniedAsync<IndexLimitException>(test, () => Scoped(cache, one));
            }
            using (var cache = Empty(full))
                await DeniedAsync<ArgumentException>("receipt", () =>
                    cache.PinRangeAsync("main", receipt with { Receipt = null }, one.Ordinal, one.Offset, one.Length));

            // Mutations affect the loopback origin only, one byte at a time.
            using (var cache = Empty(full))
            {
                target.Files[selected][^1] ^= 1;
                try { await DeniedAsync<InvalidDataException>("selected", () => Scoped(cache, one)); }
                finally { target.Files[selected][^1] ^= 1; }
            }
            using (var cache = Empty(full))
            {
                target.Files[omitted][^1] ^= 1;
                try
                {
                    await RestoreAsync(cache, one, true, "omitted");
                    await DeniedAsync<InvalidDataException>("omitted-full", () => Full(cache));
                }
                finally { target.Files[omitted][^1] ^= 1; }
            }
        }

        private async Task RestoreAsync(RemoteMetadataCache cache, Slice slice, bool scoped, string phase)
        {
            long before = GC.GetTotalAllocatedBytes(true);
            using var pin = await (scoped ? Scoped(cache, slice) : Full(cache));
            long allocated = GC.GetTotalAllocatedBytes(true) - before;
            var gets = Gets();
            Check(pin.Head == receipt.Head && gets.Length == pin.ImmutableDownloads + 2, "Admission.");
            if (phase == "tight")
            {
                await DeniedAsync<IndexLimitException>("warm-full", () => Full(cache));
                bool rejected = false;
                try
                {
                    await pin.ToStreamAsync(slice.Ordinal, slice.Offset + 1, slice.Length, Stream.Null,
                        _ => throw new InvalidDataException("Unexpected pack bind."));
                }
                catch (InvalidOperationException) { rejected = true; }
                Check(rejected, "Scope expansion.");
                Emit(new { Kind = "denied", Test = "scope", Error = nameof(InvalidOperationException),
                    Cache = _run, Budget = _budget, Gets = Gets(), Disk = Disk() });
            }

            var ranges = new ConcurrentQueue<long[]>();
            await using var server = new RangeLoopback(async (request, stream, ct) =>
            {
                var parts = request.Line.Split(' ');
                string key = parts[1][1..];
                Check(parts[0] == "GET" && Path.GetExtension(key) == ".pack", "Expected data GET.");
                var data = target.Files[key];
                var tag = CommitOrigin.Tag(data);
                Check(!request.Headers.TryGetValue("If-Match", out var match) || match == tag, "Pack validator.");
                var range = RangeHeaderValue.Parse(request.Headers["Range"]);
                var part = range.Ranges.Single();
                long first = part.From!.Value, last = part.To!.Value;
                int length = checked((int)(last - first + 1));
                Check(range.Unit == "bytes" && first >= 0 && first <= last && last < data.Length, "Range.");
                ranges.Enqueue([ids[key], first, length]);
                string header = FormattableString.Invariant(
                    $"HTTP/1.1 206 Partial Content\r\nContent-Range: bytes {first}-{last}/{data.Length}\r\nContent-Length: {length}\r\nETag: {tag}\r\n\r\n");
                await stream.WriteAsync(Encoding.ASCII.GetBytes(header), ct);
                await stream.WriteAsync(data.AsMemory((int)first, length), ct);
            });
            using var http = HttpRangeSource.ForRepository(new Uri(server.Uri, "/"), maxConcurrency: 1, maxAttempts: 1);
            using var hash = SHA256.Create();
            using var output = new CryptoStream(Stream.Null, hash, CryptoStreamMode.Write);
            var result = await pin.ToStreamAsync(slice.Ordinal, slice.Offset, slice.Length, output,
                p => http.BindRepositoryPack(p), new(Parallelism: 1, GapBytes: 0));
            await output.FlushFinalBlockAsync();
            Check(result.OutputBytes == slice.Length &&
                SHA256.HashData(slice.Source.AsSpan(slice.Offset, slice.Length)).AsSpan().SequenceEqual(hash.Hash),
                "Restored bytes differ from input.");
            Check(target.Calls.IsEmpty && ranges.Count == http.Requests && http.Retries == 0 &&
                http.ReceivedBytes == result.Fetched, "Unaccounted HTTP.");
            Emit(new
            {
                Kind = "restore", Cache = _run, Budget = _budget, Case = slice.Name, slice.Ordinal, slice.Offset,
                slice.Length, Scoped = scoped, Phase = phase, Gets = gets, Disk = Disk(), pin.CacheHits,
                pin.ImmutableDownloads, pin.MetadataBytesDownloaded, PinAllocated = allocated,
                Ranges = ranges, http.ReceivedBytes, http.Retries, Result = result, Digest = Convert.ToHexStringLower(hash.Hash!)
            });
        }
    }
}
