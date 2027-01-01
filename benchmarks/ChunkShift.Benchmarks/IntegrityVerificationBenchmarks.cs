using BenchmarkDotNet.Attributes;
using ChunkShift.Benchmarks.Lab;
using ChunkShift.Primitives;

namespace ChunkShift.Benchmarks;

/// <summary>SDK012-ALLOC-002. Verify many ranges against the same issued manifest.</summary>
[MemoryDiagnoser]
public class IntegrityVerificationBenchmarks
{
    private byte[] _content = null!;
    private byte[] _manifest = null!;
    private ManifestId _id;
    private string? _file;

    [Params("blake3", "sha256")]
    public string Suite { get; set; } = null!;

    [Params(false, true)]
    public bool FileBacked { get; set; }

    [GlobalSetup]
    public async Task Setup()
    {
        _content = new byte[128 << 20];
        new DeterministicPrng(0x5EED_0186UL).Fill(_content);
        using var source = new MemoryStream(_content, writable: false);
        using var manifest = new MemoryStream();
        var options = new ManifestCreationOptions
        {
            HashSuite = Suite == "blake3" ? HashSuiteIds.Blake3256V1 : HashSuiteIds.Sha256V1,
        };
        ManifestInfo issued = await ChunkManifest.CreateAsync(source, manifest, options).ConfigureAwait(false);
        _id = issued.ManifestId;
        _manifest = manifest.ToArray();
        if (FileBacked)
        {
            _file = Path.GetTempFileName();
            await File.WriteAllBytesAsync(_file, _content).ConfigureAwait(false);
        }

        await Verify().ConfigureAwait(false);
    }

    [Benchmark]
    public async Task Verify()
    {
        using Stream content = _file is null
            ? new MemoryStream(_content, writable: false)
            : new FileStream(_file, FileMode.Open, FileAccess.Read, FileShare.Read, 0,
                FileOptions.Asynchronous | FileOptions.RandomAccess);
        using var manifest = new MemoryStream(_manifest, writable: false);
        ManifestVerificationResult result = await ChunkManifest.VerifyContentIntegrityAsync(content, manifest)
            .ConfigureAwait(false);
        if (!result.IsValid || result.ContentBoundariesVerified || result.Manifest.ManifestId != _id ||
            content.Position != _content.Length)
        {
            throw new InvalidDataException("Integrity verification did not match the issued manifest.");
        }
    }

    [GlobalCleanup]
    public void Cleanup()
    {
        if (_file is not null)
        {
            File.Delete(_file);
        }
    }
}
