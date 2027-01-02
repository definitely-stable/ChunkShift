using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;

// Export only the two complete, checked outputs of the real #148 reader.
// No filesystem timing in the sink study includes this setup.
if (args.Length != 1 || !Directory.Exists(args[0]) || Directory.EnumerateFileSystemEntries(args[0]).Any())
    throw new ArgumentException("Expected a fresh private fixture directory.");
string root = Path.GetFullPath(args[0]);
string repository = Directory.CreateDirectory(Path.Combine(root, "store")).FullName;
const int width = 64 << 10;
const int tail = 257;
const int zero = 32;
var suite = HashSuiteIds.Sha256V1;
var random = new Random(148);
var frames = new byte[35][];
for (int i = 0; i < frames.Length; ++i)
{
    frames[i] = new byte[width];
    if (i != zero) random.NextBytes(frames[i]);
}
var keys = frames.Select(frame => new ChunkObjectKey(suite, ChunkDigest.Hash(suite, frame))).ToArray();
PackDescriptor descriptor;
using (var ingest = new PackIngest(repository, new() { CompressionLevel = 3 }))
{
    for (int i = 0; i < frames.Length; ++i) await ingest.AppendAsync(frames[i], keys[i]);
    descriptor = (await ingest.CompleteAsync()).Packs.Single();
}
var limits = new RepositoryLimits();
var store = new RepositoryStore(repository, limits);
var head = (await store.PublishAsync("main", null, [descriptor])).Head;
using var pack = File.OpenRead(Path.Combine(repository, descriptor.PackId.Value.ToHexLower() + ".pack"));
var address = new RangePack(head.Id.Value, descriptor.PackId.Value, descriptor.PackDigest.Value,
    descriptor.HashSuite, descriptor.PhysicalBytes, descriptor.FrameCount);
var proof = await RangeOutboard.BuildAsync(pack, address.Id, address.Digest, address.Bytes, width);
using var reader = VerifiedRangeReader.FromCatalog(repository, head, limits,
    [RangeEndpoint.FromFile(address, pack.SafeFileHandle, proof)], new(RequireProof: true));

int[] basis = [.. Enumerable.Range(0, 31), 4, 31];
int[] target = (int[])basis.Clone();
foreach (int index in new[] { 1, 2, 8, 12, 13, 14, 23, 30, 32 }) target[index] = zero;
target[3] = 16;
target[10] = 18;
target[19] = 33;
target[26] = 34;

async Task<(string Digest, RangeResult Result)> Export(string name, int[] order, RestoreInputs? inputs)
{
    var slices = order.Select((source, i) =>
        new ChunkSlice(keys[source], width, 0, i == 32 ? tail : width, i * width)).ToArray();
    using var file = new FileStream(Path.Combine(root, name), FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None);
    var result = await reader.RestoreAsync(slices, file, inputs);
    if (file.Length != 32 * width + tail || result.OutputBytes != file.Length ||
        result.UniqueFrames != order.Distinct().Count() || result.RejectedPacks.Length != 0 ||
        result.TransferBytes <= 0 || result.TransferBytes != result.AuthenticatedBytes)
        throw new InvalidDataException("Unverified transfer.");
    file.Flush(flushToDisk: true);
    file.Position = 0;
    var check = new byte[width];
    for (int i = 0; i < slices.Length; i++)
    {
        int length = slices[i].Length;
        await file.ReadExactlyAsync(check.AsMemory(0, length));
        if (!check.AsSpan(0, length).SequenceEqual(frames[order[i]].AsSpan(0, length)))
            throw new InvalidDataException("Incorrect restored bytes.");
    }
    file.Position = 0;
    return (Convert.ToHexStringLower(SHA256.HashData(file)), result);
}

var first = await Export("base", basis, null);
using var seed = File.OpenRead(Path.Combine(root, "base"));
var entries = basis.Take(32).Select((id, i) => new SeedExtent(keys[id], i * width, width)).ToArray();
var observations = new List<InputObservation>();
var inputs = new RestoreInputs([RestoreInput.FromFile(InputKind.Seed, seed.SafeFileHandle, entries)], observations.Add);
var second = await Export("verified", target, inputs);
int hits = observations.Count(x => x.Status == InputStatus.Verified);
if (hits != target.Distinct().Intersect(basis.Take(32)).Count())
    throw new InvalidDataException("Seed occurrence count mismatch.");
Console.WriteLine(JsonSerializer.Serialize(new
{
    first = first.Digest, second = second.Digest, width, tail, seedHits = hits,
    firstBytes = first.Result.AuthenticatedBytes, secondBytes = second.Result.AuthenticatedBytes,
    generation = head.Id.Value.ToHexLower(), pack = address.Id.ToHexLower(), digest = address.Digest.ToHexLower(),
    proof = proof.Anchor.Root.ToHexLower()
}));
