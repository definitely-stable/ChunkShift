using System.Threading.Channels;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;

namespace ChunkShift.Repository.Remote;

// Local admission checks membership and exact decoded bytes. Before
// publishing, also require that the selected profile cuts those bytes at
// the declared boundaries. Feed the ordinary streaming Core verifier from
// the local range reader without creating a decoded file on disk.
internal sealed class PublicationContent : Stream
{
    private readonly Channel<byte[]> _windows = Channel.CreateBounded<byte[]>(
        new BoundedChannelOptions(1) { SingleReader = true, SingleWriter = true });
    private ReadOnlyMemory<byte> _current;

    private PublicationContent() { }

    internal static async Task CheckAsync(RepositoryReadView view, string directory, string name,
        RepositoryLimits limits, long remaining, CancellationToken ct)
    {
        if (view.Root.Manifests.Count == 0) return;
        using var snapshot = new VerifiedRepositorySnapshot(directory, name, limits, ct);
        if (snapshot.Head != view.Generation.Head)
            throw new InvalidDataException("Local ref changed before profile verification.");
        using var ranges = snapshot.LocalRanges(ct: ct);
        for (int i = 0; i < view.Root.Manifests.Count; ++i)
        {
            using var manifest = await ManifestWindows.OpenAsync(view, i, ct).ConfigureAwait(false);
            long length = manifest.Manifest.ContentLength;
            if (length > remaining)
                throw new IndexLimitException("Publication logical byte budget exceeded.");
            remaining -= length;
            using var verifier = await ManifestWindows.OpenAsync(view, i, ct).ConfigureAwait(false);
            using var content = new PublicationContent();
            using var stop = CancellationTokenSource.CreateLinkedTokenSource(ct);
            var copying = content.ProduceAsync(manifest, ranges, length, stop.Token);
            try
            {
                await verifier.VerifyCompleteAsync(content, ct).ConfigureAwait(false);
                await copying.ConfigureAwait(false);
            }
            finally
            {
                // A verifier can fail before asking for the next window.
                // Stop any blocked writer and retain the original failure.
                stop.Cancel();
                await copying.ConfigureAwait(ConfigureAwaitOptions.SuppressThrowing);
            }
        }
    }

    private async Task ProduceAsync(ManifestWindows manifest, VerifiedRangeReader ranges, long length,
        CancellationToken ct)
    {
        try
        {
            await ManifestRestore.ToStreamAsync(manifest, ranges, 0, length, this, ct: ct).ConfigureAwait(false);
            _windows.Writer.Complete();
        }
        catch (Exception error)
        {
            _windows.Writer.TryComplete(error);
            throw;
        }
    }

    public override async ValueTask WriteAsync(ReadOnlyMemory<byte> buffer, CancellationToken cancellationToken = default)
    {
        if (buffer.IsEmpty) return;
        if (buffer.Length > VerifiedPackSession.WindowBytes)
            throw new InvalidDataException("Unbounded publication window.");
        // Wait for space before taking a private copy. At most one queued
        // and one partially consumed snapshot can be live here.
        if (!await _windows.Writer.WaitToWriteAsync(cancellationToken).ConfigureAwait(false) ||
            !_windows.Writer.TryWrite(buffer.ToArray()))
            throw new IOException("Publication verifier stopped.");
    }

    public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
    {
        cancellationToken.ThrowIfCancellationRequested();
        if (buffer.IsEmpty) return 0;
        if (_current.IsEmpty)
        {
            if (!await _windows.Reader.WaitToReadAsync(cancellationToken).ConfigureAwait(false)) return 0;
            if (!_windows.Reader.TryRead(out var next)) throw new IOException("Publication window lost.");
            _current = next;
        }
        int take = Math.Min(buffer.Length, _current.Length);
        _current[..take].CopyTo(buffer);
        _current = take == _current.Length ? default : _current[take..];
        return take;
    }

    public override bool CanRead => true;
    public override bool CanWrite => true;
    public override bool CanSeek => false;
    public override long Length => throw new NotSupportedException();
    public override long Position { get => throw new NotSupportedException(); set => throw new NotSupportedException(); }
    public override void Flush() { }
    public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
    public override void SetLength(long value) => throw new NotSupportedException();
}
