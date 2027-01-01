using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Indexes.Experimental;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.NativeAotProbe;

internal static partial class Program
{
    private static async Task<string> CandidateAsync(string parent, string name, bool blake, bool accelerated)
    {
        var suite = blake ? HashSuiteIds.Blake3256V1 : HashSuiteIds.Sha256V1;
        string crc = accelerated ? RawPackCrc32C.AcceleratedBackend : "portable";
        Require(~RawPackCrc32C.Append(uint.MaxValue, "123456789"u8, accelerated) == 0xe3069283,
            "CRC32C check vector failed.");
        var activity = new PackCodecActivity();
        var limits = new PackLimits { Activity = activity, AcceleratedCrc = accelerated };
        byte[] first = Payload(), second = [1, 2, 3];
        var a = Key(first, suite);
        var b = Key(second, suite);
        using var session = new PackIngest(parent, new() { Pack = limits, CompressionLevel = 3 });
        await session.AppendAsync(first, a);
        await session.AppendAsync(second, b);
        await session.AppendAsync(first, a);
        var written = await session.CompleteAsync();
        Require(written.Packs.Count == 1 && written.Sequence.Count == 3 && written.Sequence.UniqueChunks == 2 &&
            written.Locations.Count == 2 && session.ReservedBytes == 0 && activity.EncoderCalls == 2,
            "Candidate admission or deduplication differs.");

        string path = written.Paths[0];
        var expected = written.Packs[0];
        using var source = File.OpenRead(path);
        var tail = await PackReader.DiscoverTailAsync(source, limits);
        var index = await PackReader.OpenIndexAsync(source, limits);
        Require(tail.IndexBytes == 120 && tail.HasZstd && index.HashSuite == suite &&
            index.TryLocate(a, out var zstd) && zstd.Encoding == PackEncoding.ZstdSingleChunk &&
            index.TryLocate(b, out var raw) && raw.Encoding == PackEncoding.Raw, "Mixed candidate index differs.");
        byte[] restoredFirst = await index.ReadVerifiedFrameAsync(a, first.Length);
        byte[] restoredSecond = await index.ReadVerifiedFrameAsync(b, second.Length);
        Require(first.AsSpan().SequenceEqual(restoredFirst) && second.AsSpan().SequenceEqual(restoredSecond),
            "Candidate decode differs.");

        var verified = await PackReader.VerifyAsync(source, limits, expected, prepareCopy: true);
        byte[] image = File.ReadAllBytes(path);
        Require(verified.MatchedExpected && verified.Descriptor == expected && Digest(image) == expected.PackDigest.Value,
            "Physical digest differs.");
        var calls = (activity.EncoderCalls, activity.DecoderCalls);
        string replacement = Path.Combine(parent, "copy.pack");
        PackDescriptor fresh;
        using (var output = File.Create(replacement))
        using (var writer = new PackWriter(output, suite, limits, 1 << 20))
        {
            await verified.CopyFrameAsync(1, writer);
            await verified.CopyFrameAsync(0, writer);
            fresh = await writer.CompleteAsync();
        }
        byte[] copied = File.ReadAllBytes(replacement);
        Require(calls == (activity.EncoderCalls, activity.DecoderCalls) && calls.DecoderCalls > 0 &&
            verified.CopiedFrames == 2 && fresh.PackId != expected.PackId && fresh.PackDigest != expected.PackDigest &&
            Digest(copied) == fresh.PackDigest.Value, "Encoded copy differed or called a codec.");
        var rebuilt = await PackRebuilder.RebuildAsync([replacement, path], limits, new());
        Require(rebuilt.Packs.Count == 2 && rebuilt.Packs.Contains(expected) && rebuilt.Packs.Contains(fresh) &&
            rebuilt.Locations.Count == 4 && rebuilt.IndexBytes == 240, "Rebuild lost a candidate.");
        foreach (var item in written.Locations)
        {
            Require(rebuilt.Locations.Contains(item), "Rebuild lost an original location.");
            var moved = rebuilt.Locations.Single(x => x.PackId == fresh.PackId && x.Frame.Key == item.Frame.Key).Frame;
            Require(moved.Ordinal == 1 - item.Frame.Ordinal &&
                moved == item.Frame with { Ordinal = moved.Ordinal, Offset = moved.Offset } &&
                image.AsSpan(checked((int)item.Frame.Offset), item.Frame.StoredLength)
                    .SequenceEqual(copied.AsSpan(checked((int)moved.Offset), moved.StoredLength)), "Copy bytes differ.");
        }

        await ExpectAsync<PackDescriptorMismatchException>(() =>
            PackReader.VerifyAsync(source, limits, expected with { PackDigest = default }));
        await ExpectAsync<PackLimitException>(() =>
            PackReader.VerifyAsync(source, limits with { MaxDecodedBytes = first.Length }));
        var store = new IndexStore(Path.Combine(parent, "segments"),
            new() { SortRows = 1, MergeFanIn = 2, MaxSegmentLocations = 4 });
        var generation = await IndexRebuilder.RebuildAsync(store, [new(path, expected), new(replacement, fresh)]);
        Require(generation.Catalog.Entries.Length == 1 && generation.Runs > 2 &&
            store.TryAdvance(generation.Catalog.Id) && store.HeadId() == generation.Catalog.Id,
            "Segmented rebuild or ref selection differs.");
        var target = new IndexStore(store.DirectoryPath, store.Limits with { StableTargetBytes = 344 });
        var split = IndexRebuilder.Partition(target, generation.Catalog.Id);
        Require(split.Outputs == 2 && split.Catalog.Parent == generation.Catalog.Id &&
            store.TryAdvance(split.Catalog.Id), "Stable partition or ref selection differs.");
        var window = new IndexSegment.Window();
        store.LoadSegment(window, generation.Catalog.Entries[0].Segment, default);
        int capacity = window.Capacity;
        var smaller = split.Catalog.Entries[0].Segment;
        store.LoadSegment(window, smaller, default);
        Require(window.Descriptor == smaller && capacity > smaller.Bytes && window.Capacity == capacity,
            "Refilling a larger window changed a pinned image.");
        var global = new GlobalIndex(store, store.OpenCatalog(split.Catalog.Id), reuseImages: true);
        ChunkObjectKey[] keys = [a, b];
        Array.Sort(keys, IndexOrder.Compare);
        var locations = new List<RebuiltLocation>();
        global.BatchLocate(keys, (i, hit) =>
        {
            Require(hit.Frame.Key == keys[i], "Segment query position differs.");
            locations.Add(new(hit.Pack.PackId, hit.Frame));
        });
        Require(locations.Count == 4 && rebuilt.Locations.All(locations.Contains) &&
            global.Locate(a).Length == 2 && global.Locate(b).Length == 2 &&
            global.SegmentsOpened == 2 && global.SpareHits > 0 && global.ResidentImageBytes <= global.MaximumResidentBytes,
            "Segmented A lookup lost or changed a location.");
        var once = new GlobalIndex(store, split.Catalog);
        int seen = 0;
        once.BatchLocate(keys, (i, hit) => Require(hit.Frame.Key == keys[i] && seen < locations.Count &&
            locations[seen++] == new RebuiltLocation(hit.Pack.PackId, hit.Frame), "Single-window lookup differs."));
        Require(seen == locations.Count && once.SegmentsOpened == 2 && once.BytesOpened == 688,
            "Unexpected first read.");
        var pin = SectionFile.Create(store, split.Catalog.Id, store.DirectoryPath);
        using (var sections = SectionFile.Open(store, pin, split.Catalog.Id))
        {
            seen = 0;
            var sectionView = sections.View();
            sectionView.BatchLocate(keys, (i, hit) => Require(hit.Frame.Key == keys[i] && seen < locations.Count &&
                locations[seen++] == new RebuiltLocation(hit.Pack.PackId, hit.Frame), "E2 location differs."));
            Require(seen == locations.Count && sectionView.BytesOpened == once.BytesOpened &&
                sections.Validate().Locations == seen && store.HeadId() == split.Catalog.Id, "E2 coverage differs.");
            var requests = new List<SectionRange>();
            var ranges = new SectionFile.RangeReader(sections, 688, 2, trace: requests.Add);
            seen = 0;
            ranges.BatchLocate(keys, (i, hit) => Require(hit.Frame.Key == keys[i] && seen < locations.Count &&
                locations[seen++] == new RebuiltLocation(hit.Pack.PackId, hit.Frame), "E2 range location differs."));
            Require(seen == locations.Count && requests.Count == 1 &&
                requests[0] == new SectionRange(0, 2, sections.DirectoryBytes, 688), "E2 ranges differ.");
        }
        var baseline = await SectionFile.RebuildAsync(target, [new(path, expected)]);
        var additional = await SectionFile.RebuildAsync(target, [new(replacement, fresh)]);
        using (var left = SectionFile.Open(target, baseline.Pin, baseline.Build.Catalog.Id))
        using (var right = SectionFile.Open(target, additional.Pin, additional.Build.Catalog.Id))
        {
            var (merge, compactPin) = left.Compact(right, target) ??
                throw new InvalidDataException("E2 compaction skipped the additional pack.");
            using var result = SectionFile.Open(target, compactPin, merge.Catalog.Id);
            Require(result.Catalog.Entries.SequenceEqual(split.Catalog.Entries) &&
                result.Validate().Locations == locations.Count && store.HeadId() == split.Catalog.Id,
                "E2 rebuild or compaction changed a location or the local head.");
        }
        // Include generation selection, CSM binding and post-compaction recovery
        // in the actual trimmed binary. Keep randomized storage IDs out of the evidence.
        var repository = new RepositoryStore(parent, new() { Index = store.Limits });
        File.Copy(replacement, Path.Combine(parent, fresh.PackId.Value.ToHexLower() + ".pack"));
        string csm = Path.Combine(parent, "input.csm");
        using (var output = File.Create(csm))
        using (var content = new MemoryStream(second))
            await ChunkManifest.CreateAsync(content, output, new() { HashSuite = suite, IncludeBlockIndex = accelerated });
        var accepted = await repository.PublishAsync("main", null, [expected], [csm]);
        var old = repository.Open("main");
        var appended = await repository.PublishAsync("main", accepted.Head, [fresh]);
        var compacted = await repository.CompactAsync("main", appended.Head);
        var recovered = await repository.RebuildAsync("main", compacted.Head);
        var active = repository.Open("main");
        await active.VerifyAsync();
        using (var windows = await ManifestWindows.OpenAsync(old, 0))
        {
            int callsToSink = 0;
            await windows.ReadAsync(1, 1, (window, _) =>
            {
                Require(window.Head == accepted.Head && window.FirstChunkIndex == 0 &&
                    window.OutputOffset == 0 && window.Slices.Length == 1 &&
                    window.Slices.Span[0] == new ChunkSlice(b, 3, 1, 1, 0),
                    "Pinned logical CSM window differs.");
                callsToSink++;
                return ValueTask.CompletedTask;
            });
            Require(callsToSink == 1 && windows.Manifest.HasBlockIndex == accelerated,
                "Unexpected manifest range path.");
        }
        var originalBytes = await old.ReadAsync(a, first.Length);
        Require(originalBytes.AsSpan().SequenceEqual(first) && old.Locate(a).Length == 1 &&
            active.Locate(a).Length == 2 && active.Root.Manifests.Count == 1 &&
            active.Generation.Head == recovered.Head && recovered.Head.Sequence == 4 &&
            repository.Reconcile("main", accepted.Head) == PublicationStatus.Historical,
            "Named repository publication or pinned reader differs.");
        Console.WriteLine($"{name} index segments=2 locations={locations.Count} runs={generation.Runs} repository-sequence=4");
        using var bad = new MemoryStream(image, writable: false);
        string physical = Hex(image);
        image[64] ^= 1;
        await ExpectAsync<InvalidDataException>(() => PackReader.VerifyAsync(bad, limits));
        byte[] concatenated = Convert.FromHexString("28b52ffd200319000001020328b52ffd2000010000");
        await ExpectAsync<InvalidDataException>(() =>
        {
            PackInput.ImportZstd(b, second.Length, concatenated,
                ~RawPackCrc32C.Append(uint.MaxValue, concatenated, accelerated), limits);
            return Task.CompletedTask;
        });
        // The backend can admit a distance greater than the advertised
        // window. Check inclusive equality and the adjacent invalid value.
        var repeated = Enumerable.Repeat((byte)'A', 1088).ToArray();
        byte[] history = Convert.FromHexString("28B52FFD4000400302200041EA010041450000000154000A000304");
        var repeatedKey = Key(repeated, suite);
        _ = ImportHistory();
        history[^2]++;
        await ExpectAsync<InvalidDataException>(() =>
        {
            _ = ImportHistory();
            return Task.CompletedTask;
        });

        history[^2]--;
        history[5] = 8; // Whole frame fits. Reserved mode bits still must be zero.
        history[21] |= 1;
        await ExpectAsync<InvalidDataException>(() =>
        {
            _ = ImportHistory();
            return Task.CompletedTask;
        });

        PackInput ImportHistory() => PackInput.ImportZstd(repeatedKey, repeated.Length, history,
            ~RawPackCrc32C.Append(uint.MaxValue, history, accelerated), limits);

        // Preserve the short-frame FSE checks in trimmed native code too.
        await RejectTableAsync("AAAAAAAAAAAAA"u8.ToArray(), "28B52FFD200D52000041450000000194F003020080");
        await RejectTableAsync(new byte[32], "28B52FFD2020A5000002020406107D3F03630400000000000000000100");

        Task RejectTableAsync(byte[] rawBytes, string hex)
        {
            byte[] frame = Convert.FromHexString(hex);
            return ExpectAsync<InvalidDataException>(() =>
            {
                _ = PackInput.ImportZstd(Key(rawBytes, suite), rawBytes.Length, frame,
                    ~RawPackCrc32C.Append(uint.MaxValue, frame, accelerated), limits);
                return Task.CompletedTask;
            });
        }

        Console.WriteLine($"{name}; crc={crc}; physical-sha256={physical}; copy-sha256={Hex(copied)}");
        return $"{name}|raw+zstd|{Hex(restoredFirst)}|{Hex(restoredSecond)}|copy={verified.CopiedFrames}|locations={rebuilt.Locations.Count}|reject=8";
    }
}
