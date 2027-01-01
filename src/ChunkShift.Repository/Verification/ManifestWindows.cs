using ChunkShift.Manifest;
using ChunkShift.Repository.Catalogs;

namespace ChunkShift.Repository;

/// <summary>A borrowed, contiguous window. Targets within the window start at zero.</summary>
internal readonly record struct ManifestWindow(RepositoryHead Head, long FirstChunkIndex,
    long OutputOffset, ReadOnlyMemory<ChunkSlice> Slices);

internal delegate ValueTask ManifestWindowHandler(ManifestWindow window, CancellationToken ct);

/// <summary>
/// Projects logical CSM slices into the bounded requests accepted by verified
/// range readers. The caller owns the pinned view for this session's lifetime.
/// The handler must use the same head and discard all staged output on failure.
/// </summary>
internal sealed class ManifestWindows : IDisposable
{
    private readonly FileStream _stream;
    private readonly CsmRangeIndex? _index;
    private readonly RepositoryHead _head;
    private int _busy;

    private ManifestWindows(RepositoryHead head, FileStream stream, ManifestInfo manifest, CsmRangeIndex? index)
    {
        _head = head;
        _stream = stream;
        Manifest = manifest;
        _index = index;
    }

    internal ManifestInfo Manifest { get; }
    internal RepositoryHead Head => _head;

    internal static async Task<ManifestWindows> OpenAsync(RepositoryReadView view, int ordinal,
        CancellationToken ct = default)
    {
        ArgumentNullException.ThrowIfNull(view);
        if ((uint)ordinal >= (uint)view.Root.Manifests.Count)
            throw new ArgumentOutOfRangeException(nameof(ordinal));
        var descriptor = view.Root.Manifests[ordinal];
        var stream = await view.OpenManifestAsync(ordinal, ct).ConfigureAwait(false);
        try
        {
            var (result, index) = await CsmRangeIndex.PrepareAsync(stream, ct).ConfigureAwait(false);
            if (!result.IsValid || result.Manifest.ManifestId != descriptor.Id ||
                result.Manifest.HashSuite != descriptor.Suite || result.Manifest.PhysicalLength != descriptor.Bytes)
                throw new InvalidDataException("Manifest differs from the pinned root.");
            return new(view.Generation.Head, stream, result.Manifest, index);
        }
        catch
        {
            stream.Dispose();
            throw;
        }
    }

    public void Dispose()
    {
        if (Interlocked.Exchange(ref _busy, 2) == 0) _stream.Dispose();
    }

    // A structural CSM and matching per-frame digests do not prove that
    // this profile cut the file at the recorded boundaries. A complete
    // staged file allows one strict forward check before installation.
    internal async Task VerifyCompleteAsync(Stream staged, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        int state = Interlocked.CompareExchange(ref _busy, 1, 0);
        ObjectDisposedException.ThrowIf(state == 2, this);
        if (state != 0) throw new InvalidOperationException("Use one consumer per manifest session.");
        try
        {
            _stream.Position = 0;
            var result = await ChunkManifest.VerifyAsync(staged, _stream, ct).ConfigureAwait(false);
            if (!result.IsValid || !result.ContentBoundariesVerified ||
                result.Manifest.ManifestId != Manifest.ManifestId || result.Manifest.FileDigest != Manifest.FileDigest ||
                result.Manifest.PhysicalLength != Manifest.PhysicalLength)
                throw new InvalidDataException("Staged content differs from the admitted profile or manifest.");
            Check(ct);
        }
        finally
        {
            if (Interlocked.CompareExchange(ref _busy, 0, 1) == 2) _stream.Dispose();
        }
    }

    internal async Task ReadAsync(long start, long length, ManifestWindowHandler accept,
        CancellationToken ct = default)
    {
        ArgumentNullException.ThrowIfNull(accept);
        ct.ThrowIfCancellationRequested();
        int state = Interlocked.CompareExchange(ref _busy, 1, 0);
        ObjectDisposedException.ThrowIf(state == 2, this);
        if (state != 0) throw new InvalidOperationException("Use one consumer per manifest session.");
        try
        {
            var range = new CsmRanges.Window(start, length);
            range.CheckBounds(Manifest.ContentLength);
            var slices = new ChunkSlice[VerifiedPackSession.WindowRequests];
            var unique = new Dictionary<ChunkObjectKey, int>();
            int count = 0, output = 0, decoded = 0;
            long ordinal = 0, delivered = 0;

            if (_index != null)
            {
                await _index.ReadAsync(start, length, AddAsync, ct).ConfigureAwait(false);
            }
            else
            {
                _stream.Position = 0;
                var result = await CsmRanges.ReadForwardAsync(_stream, start, length, AddAsync, ct)
                    .ConfigureAwait(false);
                if (!result.IsValid || result.Manifest.ManifestId != Manifest.ManifestId ||
                    result.Manifest.FileDigest != Manifest.FileDigest ||
                    result.Manifest.PhysicalLength != Manifest.PhysicalLength)
                    throw new InvalidDataException("Manifest changed during forward planning.");
            }
            if (count != 0) await FlushAsync(ct).ConfigureAwait(false);
            if (delivered != length) throw new InvalidDataException("Incomplete manifest windows.");
            Check(ct);

            async ValueTask AddAsync(CsmSlice part, CancellationToken token)
            {
                var chunk = part.Chunk;
                var key = new ChunkObjectKey(part.HashSuite, chunk.Id);
                const int limit = VerifiedPackSession.WindowBytes;
                if (chunk.Length > limit) throw new InvalidDataException("Frame exceeds the decode window.");
                if (count == slices.Length || part.Length > limit - output ||
                    (chunk.Length > limit - decoded && !unique.ContainsKey(key)))
                    await FlushAsync(token).ConfigureAwait(false);

                if (count == 0) ordinal = chunk.Index;
                if (unique.TryAdd(key, chunk.Length)) decoded += chunk.Length;
                else if (unique[key] != chunk.Length)
                    throw new InvalidDataException("Conflicting lengths for one logical key.");
                slices[count++] = new(key, chunk.Length, part.Offset, part.Length, output);
                output += part.Length;
            }

            async ValueTask FlushAsync(CancellationToken token)
            {
                Check(token);
                await accept(new(_head, ordinal, delivered, slices.AsMemory(0, count)), token)
                    .ConfigureAwait(false);
                Check(token);
                delivered = checked(delivered + output);
                count = output = decoded = 0;
                unique.Clear();
            }
        }
        finally
        {
            if (Interlocked.CompareExchange(ref _busy, 0, 1) == 2) _stream.Dispose();
        }
    }

    private void Check(CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        ObjectDisposedException.ThrowIf(Volatile.Read(ref _busy) == 2, this);
    }
}
