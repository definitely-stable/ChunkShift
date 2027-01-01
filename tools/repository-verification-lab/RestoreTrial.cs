#if HAS_REFERENCE
using System.Diagnostics;
using System.Globalization;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.VerificationLab;

// All six consumers restore to the same caller-owned windows. The previous
// reader comes from a pinned Git archive and is built only by qualify_stack.
internal static class RestoreTrial
{
    private static readonly string[] Orders = ["BFZDPW", "FDBWZP", "DWFPBZ", "WPDZFB", "PZWBDF", "ZBPFWD"];
    private static readonly VerificationBudget Budget = new(16, 2 << 20);
    private static VerificationBudget Policy(char lane) => lane switch
    {
        'P' => Budget with { ProtectRepeated = true },
        'W' => Budget,
        _ => default
    };

    private sealed record FileEntry(int[] Order, string Digest, int Length);
    private sealed record Corpus(byte[][] Unique, ChunkObjectKey[] Keys, FileEntry[] Files, string Digest);
    private sealed record Window(RestoreRequest[] Requests, int[] Order, byte[] Output);
    private sealed record Fixture(Corpus Data, int[] Stored, bool[] Compressed, string PackDigest,
        long PhysicalBytes, Func<char, Task<Reader>> Open);

    private sealed class Reader(IDisposable owner, Func<RestoreRequest, ValueTask<byte[]>>? point = null,
        bool single = false)
        : IDisposable
    {
        private readonly VerifiedPackSession? _session = owner as VerifiedPackSession;
        private readonly Reference.VerifiedPackSession? _fifo = owner as Reference.VerifiedPackSession;

        internal async ValueTask RestoreAsync(Window window)
        {
            if (_session != null && !single) await _session.RestoreWindowAsync(window.Requests, window.Output);
            else
            {
                int offset = 0;
                foreach (var request in window.Requests)
                {
                    var bytes = _fifo != null
                        ? await _fifo.ReadAsync(request.Key, request.RawLength)
                        : _session != null ? await _session.ReadAsync(request.Key, request.RawLength)
                        : await point!(request);
                    if (bytes.Length != request.RawLength) throw new InvalidDataException("Incorrect length.");
                    bytes.CopyTo(window.Output, offset);
                    offset += bytes.Length;
                }
            }
        }

        internal long Hits => _session?.Hits ?? _fifo?.Hits ?? 0;
        internal long Avoided => _session?.AvoidedBytes ?? _fifo?.AvoidedBytes ?? 0;
        internal long Verified => _session?.VerifiedBytes ?? _fifo?.VerifiedBytes ?? 0;
        internal long Retained => _session?.RetainedBytes ?? _fifo?.RetainedBytes ?? 0;
        internal long Admitted => _session?.AdmittedBytes ?? 0;
        internal long Reads => _session?.ReadOperations ?? 0;
        internal long StoredHashed => _session?.StoredHashedBytes ?? 0;
        internal int Entries => _session?.Count ?? _fifo?.Count ?? 0;
        public void Dispose() => owner.Dispose();
    }

    private static string Digest(ReadOnlySpan<byte> data) => Convert.ToHexStringLower(SHA256.HashData(data));

    private static async Task<Corpus> LoadAsync(string name, string root, HashSuiteId suite)
    {
        if (name is "raw" or "zstd")
        {
            var random = new Random(139);
            var bytes = new byte[64][];
            for (int i = 0; i < bytes.Length; i++)
            {
                byte[] value = bytes[i] = new byte[65536];
                random.NextBytes(value);
                if (name == "zstd")
                    for (int start = 16384; start < value.Length; start += 16384)
                        value.AsSpan(0, 16384).CopyTo(value.AsSpan(start));
            }
            return new(bytes, bytes.Select(b => new ChunkObjectKey(suite, ChunkDigest.Hash(suite, b))).ToArray(),
                [], Digest(bytes.SelectMany(b => b).ToArray()));
        }

        string directory = Path.Combine(root, name == "managed-p0" ? "managed" : name);
        string manifest = Path.Combine(directory, "files.tsv");
        var data = new List<byte[]>();
        var keys = new List<ChunkObjectKey>();
        var files = new List<FileEntry>();
        var seen = new Dictionary<ChunkObjectKey, int>();
        foreach (var row in File.ReadLines(manifest).Skip(1))
        {
            string[] columns = row.Split('\t');
            string digest = columns[3];
            if (digest.Length != 64 || !digest.All(char.IsAsciiHexDigit)) throw new InvalidDataException("Bad blob id.");
            byte[] content = await File.ReadAllBytesAsync(Path.Combine(directory, "blobs", digest));
            if (Digest(content) != digest || content.Length != int.Parse(columns[2], CultureInfo.InvariantCulture))
                throw new InvalidDataException("File digest or length changed.");
            var order = new List<int>();
            using var stream = new MemoryStream(content, false);
            await ChunkScanner.ScanAsync(stream, (info, memory, _) =>
            {
                var key = new ChunkObjectKey(suite, info.Id);
                if (!seen.TryGetValue(key, out int position))
                {
                    position = data.Count;
                    data.Add(memory.ToArray());
                    keys.Add(key);
                    seen.Add(key, position);
                }
                else if (!data[position].AsSpan().SequenceEqual(memory.Span))
                    throw new InvalidDataException("Two contents under one key.");
                order.Add(position);
                return ValueTask.CompletedTask;
            }, new ChunkScanOptions { HashSuite = suite });
            files.Add(new(order.ToArray(), digest, content.Length));
        }
        if (data.Select(b => b.Length).Distinct().Count() < 2) throw new InvalidDataException("Expected varied sizes.");
        return new(data.ToArray(), keys.ToArray(), files.ToArray(), Digest(await File.ReadAllBytesAsync(manifest)));
    }

    private static async Task<Fixture> BuildAsync(string directory, Corpus data, string name, HashSuiteId suite)
    {
        var fifo = new Reference.VerificationBudget(Budget.MaxEntries, Budget.MaxBytes);
        if (name is "raw" or "managed-p0")
        {
            string path = Path.Combine(directory, "raw.pack");
            var limits = new RawPackReadLimits(16 << 20, 4096, 4096 * 68, 1 << 20);
            var policy = new RawPackPolicy(16 << 20, 16 << 20, 4096, 4096 * 68);
            RawPackDescriptor descriptor;
            await using (var output = File.Create(path))
            using (var writer = new PrivateRawPackWriter(output, policy, suite))
            {
                for (int i = 0; i < data.Keys.Length; ++i)
                    if (await writer.AppendMemoryAsync(data.Unique[i], data.Keys[i]) != RawPackPlacement.Append)
                        throw new InvalidDataException("Unexpected split.");
                descriptor = await writer.CompleteAsync();
            }
            var generation = Hash256.FromBytes(Convert.FromHexString(data.Digest));
            async Task<Reader> OpenRawAsync(char lane)
            {
                if (lane == 'F') return new(await Reference.VerifiedPackSession.OpenLocalAsync(path, generation,
                    descriptor, limits, fifo));
                if (lane != 'B') return new(await VerifiedPackSession.OpenLocalAsync(path, generation, descriptor,
                    limits, Policy(lane)), single: lane is 'P' or 'Z');
                var file = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 1,
                    FileOptions.Asynchronous | FileOptions.RandomAccess);
                try
                {
                    var pack = await RawPackReader.VerifyWithCrcAsync(file, limits, true, descriptor);
                    return new(file, req => new(pack.ReadFrameAsync(file, req.Key, req.RawLength)));
                }
                catch { file.Dispose(); throw; }
            }
            return new(data, data.Unique.Select(d => d.Length).ToArray(), new bool[data.Keys.Length],
                descriptor.PackDigest.Value.ToHexLower(), descriptor.PhysicalBytes, OpenRawAsync);
        }

        using var ingest = new PackIngest(directory, new() { CompressionLevel = 3 });
        for (int i = 0; i < data.Keys.Length; ++i) await ingest.AppendAsync(data.Unique[i], data.Keys[i]);
        var pack = (await ingest.CompleteAsync()).Packs.Single();
        var settings = new RepositoryLimits { Index = new() { Pack = new() { AcceleratedCrc = true } } };
        var store = new RepositoryStore(directory, settings);
        var head = (await store.PublishAsync("main", null, [pack])).Head;
        var inspection = store.Open(head);
        var frames = data.Keys.Select(key => inspection.Locate(key).Single().Frame).ToArray();
        bool[] compressed = frames.Select(f => f.Encoding == PackEncoding.ZstdSingleChunk).ToArray();
        if (name == "zstd" && compressed.Contains(false)) throw new InvalidDataException("Expected compressed.");
        if (name == "managed" && compressed.Distinct().Count() != 2) throw new InvalidDataException("Expected both encodings.");

        async Task<Reader> OpenCatalogAsync(char lane)
        {
            if (lane == 'F') return new(await Reference.VerifiedPackSession.OpenCatalogAsync(directory, head,
                pack.PackId, settings, fifo));
            if (lane != 'B') return new(await VerifiedPackSession.OpenCatalogAsync(directory, head,
                pack.PackId, settings, Policy(lane)), single: lane is 'P' or 'Z');
            var view = store.Open(head);
            var reader = await view.OpenPackAsync(pack.PackId);
            return new(reader, req => reader.ReadAsync(view.Locate(req.Key).Single(), req.RawLength));
        }
        return new(data, frames.Select(f => f.StoredLength).ToArray(), compressed, pack.PackDigest.Value.ToHexLower(),
            pack.PhysicalBytes, OpenCatalogAsync);
    }

    private static FileEntry[] FileOrder(Corpus data, string phase)
    {
        if (phase == "ordered") return data.Files;
        // Select two of every three files in original order. Repeat every fourth
        // selected file immediately, modeling a second request for the same file.
        return data.Files.Where((_, i) => i % 3 != 1)
            .SelectMany((file, i) => i % 4 == 0 ? new[] { file, file } : [file]).ToArray();
    }

    private static Window[] Plan(Corpus data, string phase, int worker)
    {
        int[] order = data.Files.Length == 0 ? ReaderTrial.Schedule(worker, phase)
            : FileOrder(data, phase).SelectMany(f => f.Order).ToArray();
        List<Window> windows = [];
        for (int start = 0; start < order.Length;)
        {
            int end = start, bytes = 0;
            while (end < order.Length && end - start < VerifiedPackSession.WindowRequests &&
                   data.Unique[order[end]].Length <= VerifiedPackSession.WindowBytes - bytes)
                bytes += data.Unique[order[end++]].Length;
            if (start == end) throw new InvalidDataException("Oversize fixture.");
            var slice = order[start..end];
            windows.Add(new(Array.ConvertAll(slice, i => new RestoreRequest(data.Keys[i], data.Unique[i].Length)),
                slice, new byte[bytes]));
            start = end;
        }
        return windows.ToArray();
    }

    private static void Compare(Window window, Corpus data)
    {
        int position = 0;
        foreach (int i in window.Order)
        {
            var bytes = data.Unique[i];
            if (!window.Output.AsSpan(position, bytes.Length).SequenceEqual(bytes))
                throw new InvalidDataException("Incorrect restored bytes.");
            position += bytes.Length;
        }
    }

    private static void WriteFiles(FileEntry[] files, Window[] windows, string directory)
    {
        int cursor = 0, offset = 0;
        for (int i = 0; i < files.Length; ++i)
        {
            using var output = File.Create(Path.Combine(directory, i.ToString(CultureInfo.InvariantCulture)));
            int remaining = files[i].Length;
            while (remaining > 0)
            {
                var bytes = windows[cursor].Output;
                int take = Math.Min(remaining, bytes.Length - offset);
                output.Write(bytes, offset, take);
                remaining -= take;
                offset += take;
                if (offset == bytes.Length) { ++cursor; offset = 0; }
            }
        }
        if (cursor != windows.Length || offset != 0) throw new InvalidDataException("Bad file boundary.");
    }

    private static void CheckFiles(FileEntry[] files, string directory)
    {
        for (int i = 0; i < files.Length; ++i)
        {
            var path = Path.Combine(directory, i.ToString(CultureInfo.InvariantCulture));
            using (var stream = File.OpenRead(path))
                if (stream.Length != files[i].Length ||
                    Convert.ToHexStringLower(SHA256.HashData(stream)) != files[i].Digest)
                    throw new InvalidDataException("Restored file hash mismatch.");
            File.Delete(path);
        }
    }

    private static async Task TogetherAsync(int count, Func<int, Task> work)
    {
        if (count == 1) { await work(0); return; }
        var start = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        async Task WorkerAsync(int i) { await start.Task; await work(i); }
        var workers = Enumerable.Range(0, count).Select(WorkerAsync).ToArray();
        start.SetResult();
        await Task.WhenAll(workers);
    }

    private static async Task MeasureAsync(string name, string hash, string directory, Fixture f,
        Dictionary<string, Window[][]> phases, int count, int sample, int position, char lane)
    {
        var readers = new Reader[count];
        using var process = Process.GetCurrentProcess();
        long hits = 0, avoided = 0, logical = 0, read = 0, admitted = 0, storedHash = 0;
        try
        {
            foreach (var (phase, windows) in phases)
            {
                bool opening = phase == "open";
                FileEntry[] files = opening || f.Data.Files.Length == 0 ? [] : FileOrder(f.Data, phase);
                var flattened = windows.SelectMany(w => w).ToArray();
                foreach (var w in flattened) Array.Fill(w.Output, (byte)0xab);
                int requests = flattened.Sum(w => w.Order.Length);
                long bytes = flattened.Sum(w => (long)w.Output.Length);
                long stored = opening ? f.PhysicalBytes * count
                    : flattened.Sum(w => w.Order.Sum(i => (long)f.Stored[i]));
                long before = GC.GetTotalAllocatedBytes(precise: true);
                var cpu = Environment.CpuUsage.TotalTime;
                long start = Stopwatch.GetTimestamp();
                if (opening)
                    await TogetherAsync(count, async i => readers[i] = await f.Open(lane));
                else
                    await TogetherAsync(count, async i =>
                    {
                        foreach (var window in windows[i])
                        {
                            await readers[i].RestoreAsync(window);
                            Compare(window, f.Data);
                        }
                    });

                double readerMs = Stopwatch.GetElapsedTime(start).TotalMilliseconds;
                long allocated = GC.GetTotalAllocatedBytes(precise: true) - before;
                if (files.Length != 0) WriteFiles(files, windows.Single(), directory);
                double totalMs = Stopwatch.GetElapsedTime(start).TotalMilliseconds;
                double cpuMs = (Environment.CpuUsage.TotalTime - cpu).TotalMilliseconds;
                process.Refresh();
                var rss = process.WorkingSet64;
                CheckFiles(files, directory);
                logical += bytes;
                long nowHits = readers.Sum(r => r.Hits);
                long nowAvoided = readers.Sum(r => r.Avoided);
                long nowAdmitted = readers.Sum(r => r.Admitted);
                long nowRead = readers.Sum(r => r.Reads);
                long nowStoredHash = readers.Sum(r => r.StoredHashed);
                long retained = readers.Sum(r => r.Retained);
                if (lane != 'B' && readers.Sum(r => r.Verified) + nowAvoided != logical ||
                    readers.Any(r => r.Entries > Budget.MaxEntries || r.Retained > Budget.MaxBytes))
                    throw new InvalidDataException("Reader counter mismatch.");
                var counters = lane is 'W' or 'D' or 'P' or 'Z'
                    ? string.Create(CultureInfo.InvariantCulture, $"{nowAdmitted-admitted}\t{nowRead-read}\t{nowStoredHash-storedHash}")
                    : "NA\tNA\tNA";
                if (sample > 0)
                    Console.WriteLine(string.Create(CultureInfo.InvariantCulture,
                        $"{name}\t{hash}\t{count}\t{sample}\t{position}\t{lane}\t{phase}\t{files.Length}\t{requests}\t{bytes}\t{stored}\t" +
                        $"{readerMs:F6}\t{totalMs:F6}\t{cpuMs:F6}\t{allocated}\t{rss}\t{nowHits-hits}\t{nowAvoided-avoided}\t" +
                        $"{retained}\t{counters}\t{f.Data.Digest}\t{f.PackDigest}"));
                (hits, avoided, admitted, read, storedHash) = (nowHits, nowAvoided, nowAdmitted, nowRead, nowStoredHash);
            }
        }
        finally
        {
            foreach (var reader in readers) reader?.Dispose();
        }
    }

    internal static async Task RunAsync(string name, string corpus, string tracePath)
    {
        if (name is not ("source" or "managed" or "managed-p0" or "raw" or "zstd"))
            throw new ArgumentOutOfRangeException(nameof(name));
        using var trace = new StreamWriter(new FileStream(tracePath, FileMode.CreateNew, FileAccess.Write));
        trace.WriteLine("suite\treaders\tworker\tphase\twindow\tordinal\traw\tstored\tzstd\tkey");
        Console.WriteLine("name\tsuite\treaders\tsample\tposition\tlane\tphase\tfiles\trequests\tlogical\tstored\t" +
            "reader_ms\ttotal_ms\tcpu_ms\tallocated\trss\thits\tavoided\tretained\tadmitted\treads\tstored_hash\tcorpus\tpack");
        foreach (bool blake in new[] { false, true })
        {
            var suite = blake ? HashSuiteIds.Blake3256V1 : HashSuiteIds.Sha256V1;
            var hash = blake ? "blake3" : "sha256";
            var root = Directory.CreateTempSubdirectory("restore-check-");
            try
            {
                var data = await LoadAsync(name, corpus, suite);
                var fixture = await BuildAsync(root.FullName, data, name, suite);
                Console.Error.WriteLine($"{name} {hash} unique={data.Unique.Length} " +
                    $"min={data.Unique.Min(b => b.Length)} max={data.Unique.Max(b => b.Length)} " +
                    $"zstd={fixture.Compressed.Count(c => c)}");
                var output = Directory.CreateDirectory(Path.Combine(root.FullName, "output"));
                int[] counts = data.Files.Length == 0 ? [1, 4] : [1];
                foreach (int count in counts)
                {
                    var phases = new Dictionary<string, Window[][]> { ["open"] = [] };
                    string[] names = data.Files.Length == 0 ? ["first", "hot", "mixed"] : ["ordered", "selected"];
                    foreach (string phase in names)
                    {
                        var windows = phases[phase] = Enumerable.Range(0, count).Select(i => Plan(data, phase, i)).ToArray();
                        for (int worker = 0; worker < count; ++worker)
                        for (int n = 0; n < windows[worker].Length; ++n)
                        foreach (int i in windows[worker][n].Order)
                            trace.WriteLine($"{hash}\t{count}\t{worker}\t{phase}\t{n}\t{i}\t{data.Unique[i].Length}\t" +
                                $"{fixture.Stored[i]}\t{(fixture.Compressed[i] ? 1 : 0)}\t{data.Keys[i].ChunkId.Value.ToHexLower()}");
                    }
                    foreach (char lane in Orders[0])
                        await MeasureAsync(name, hash, output.FullName, fixture, phases, count, 0, 0, lane);
                    for (int i = 0; i < Orders.Length; ++i)
                    for (int j = 0; j < Orders[i].Length; ++j)
                        await MeasureAsync(name, hash, output.FullName, fixture, phases, count, i + 1, j + 1, Orders[i][j]);
                }
            }
            finally { root.Delete(true); }
        }
    }
}
#endif
