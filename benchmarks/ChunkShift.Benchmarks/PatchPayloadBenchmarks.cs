using BenchmarkDotNet.Attributes;
using ChunkShift.Benchmarks.Lab;
using ChunkShift.Patching;
using ChunkShift.Patching.Encoding;
using ChunkShift.Patching.Format;

namespace ChunkShift.Benchmarks;

/// <summary>SDK012-ALLOC-001. Decode into a reused, exact-length destination.</summary>
[MemoryDiagnoser]
public class PatchDecodeBenchmarks : IDisposable
{
    private readonly byte[] _destination = new byte[64 * 1024];
    private CspPayloadDecoder _decoder = null!;
    private byte[] _dictionary = null!;
    private byte[] _frame = null!;

    [Params(0, 1024 * 1024)]
    public int DictionaryBytes { get; set; }

    [GlobalSetup]
    public void Setup()
    {
        _dictionary = new byte[DictionaryBytes];
        new DeterministicPrng(0x5EED_012UL).Fill(_dictionary);
        var target = new byte[_destination.Length];
        if (DictionaryBytes > 0)
        {
            _dictionary.AsSpan(128 * 1024, target.Length).CopyTo(target);
            target[1024] ^= 0x5a;
        }

        using var encoder = new CspPayloadEncoder(3, CspDictionaryLoad.Prefix, 20, 20);
        _frame = encoder.EncodeZstd(target, _dictionary).ToArray();
        _decoder = new CspPayloadDecoder();
        Decode();
        if (!_destination.AsSpan().SequenceEqual(target) || _frame.Length >= target.Length)
        {
            throw new InvalidDataException("The zstd benchmark fixture failed to round-trip.");
        }
    }

    [Benchmark]
    public void Decode() =>
        _decoder.Decode(CspFormat.EncodingZstd, _frame, _dictionary, _destination);

    [GlobalCleanup]
    public void Cleanup() => Dispose();

    public void Dispose()
    {
        _decoder?.Dispose();
        GC.SuppressFinalize(this);
    }
}

/// <summary>SDK012-ALLOC-001. Full BLAKE3 patch application including publication.</summary>
[MemoryDiagnoser]
public class PatchApplyBenchmarks
{
    private byte[] _patch = null!;
    private byte[] _baseManifest = null!;
    private byte[] _baseContent = null!;
    private string _output = null!;

    [Params("raw", "zstd", "dictionary")]
    public string Payload { get; set; } = "raw";

    [GlobalSetup]
    public async Task Setup()
    {
        var target = new byte[2 * 1024 * 1024];
        new DeterministicPrng(0x5EED_012UL).Fill(target);
        bool withBase = Payload == "dictionary";
        _baseContent = withBase ? (byte[])target.Clone() : [];
        for (int offset = 0; offset < target.Length; offset += 4096)
        {
            if (withBase)
            {
                target[offset] ^= 0x5a;
            }
            else if (Payload == "zstd")
            {
                target.AsSpan(offset, 2048).Clear();
            }
        }

        using var source = new MemoryStream(_baseContent, writable: false);
        using var manifest = new MemoryStream();
        using var content = new MemoryStream(target, writable: false);
        using var targetManifest = new MemoryStream();
        using var patch = new MemoryStream();
        await ChunkManifest.CreateAsync(content, targetManifest).ConfigureAwait(false);
        content.Position = targetManifest.Position = 0;
        if (withBase)
        {
            await ChunkManifest.CreateAsync(source, manifest).ConfigureAwait(false);
            source.Position = manifest.Position = 0;
            await ChunkPatch.CreateAsync(manifest, source, targetManifest, content, patch).ConfigureAwait(false);
        }
        else
        {
            await ChunkPatch.CreateAsync(targetManifest, content, patch).ConfigureAwait(false);
        }

        _baseManifest = manifest.ToArray();
        _patch = patch.ToArray();
        patch.Position = 0;
        CspReader reader = await CspReader.OpenAsync(patch).ConfigureAwait(false);
        if (!reader.Index.Any(entry => Payload switch
            {
                "raw" => entry.Encoding == CspFormat.EncodingRaw,
                "zstd" => entry.Encoding == CspFormat.EncodingZstd && entry.DictionaryCount == 0,
                "dictionary" => entry.DictionaryCount > 0,
                _ => false,
            }))
        {
            throw new InvalidDataException("The intended encoding was absent from the patch.");
        }

        _output = Path.Combine(Path.GetTempPath(), Path.GetRandomFileName());
        await Apply().ConfigureAwait(false);
        if (!File.ReadAllBytes(_output).AsSpan().SequenceEqual(target))
        {
            throw new InvalidDataException("The benchmark fixture reconstructed the wrong bytes.");
        }
    }

    [Benchmark]
    public async Task Apply()
    {
        using var patch = new MemoryStream(_patch, writable: false);
        using var manifest = new MemoryStream(_baseManifest, writable: false);
        using var source = new MemoryStream(_baseContent, writable: false);
        PatchApplyResult result = _baseManifest.Length == 0
            ? await ChunkPatch.ApplyAsync(patch, _output).ConfigureAwait(false)
            : await ChunkPatch.ApplyAsync(patch, manifest, source, _output).ConfigureAwait(false);
        if (!result.IsApplied)
        {
            throw new InvalidDataException($"Apply failed with {result.Failures}.");
        }
    }

    [Benchmark]
    public async Task ApplyForwardOnly()
    {
        using var patch = new ForwardOnlyMemoryStream(_patch);
        using var manifest = new ForwardOnlyMemoryStream(_baseManifest);
        using var source = new MemoryStream(_baseContent, writable: false);
        PatchApplyResult result = _baseManifest.Length == 0
            ? await ChunkPatch.ApplyAsync(patch, _output).ConfigureAwait(false)
            : await ChunkPatch.ApplyAsync(patch, manifest, source, _output).ConfigureAwait(false);
        if (!result.IsApplied)
        {
            throw new InvalidDataException($"Forward-only apply failed with {result.Failures}.");
        }
    }

    [GlobalCleanup]
    public void Cleanup() => File.Delete(_output);

    private sealed class ForwardOnlyMemoryStream(byte[] data) : Stream
    {
        private int _position;

        public override bool CanRead => true;
        public override bool CanSeek => false;
        public override bool CanWrite => false;
        public override long Length => throw new NotSupportedException();
        public override long Position
        {
            get => throw new NotSupportedException();
            set => throw new NotSupportedException();
        }

        public override void Flush()
        {
        }

        public override int Read(byte[] buffer, int offset, int count) =>
            Read(buffer.AsSpan(offset, count));

        public override int Read(Span<byte> buffer)
        {
            int count = Math.Min(buffer.Length, data.Length - _position);
            data.AsSpan(_position, count).CopyTo(buffer);
            _position += count;
            return count;
        }

        public override ValueTask<int> ReadAsync(
            Memory<byte> buffer,
            CancellationToken cancellationToken = default)
        {
            cancellationToken.ThrowIfCancellationRequested();
            return ValueTask.FromResult(Read(buffer.Span));
        }

        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
        public override void SetLength(long value) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    }
}
