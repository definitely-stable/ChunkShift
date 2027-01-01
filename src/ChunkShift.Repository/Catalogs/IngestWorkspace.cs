using System.Security.Cryptography;
using System.Text;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Catalogs;

// A group is either the producer's original set or a single CAS basis'
// filtered replacements. Every public installation has its own receipt.
internal sealed partial class IngestWorkspace
{
    private const string Active = "ingest-work-";
    private const string Finished = "ingest-done-";
    private const string Owner = "owner";
    private const string Intent = "intent";
    private const string Members = "members";
    private const string Private = "stage";
    private readonly PublicationFiles _live;
    private readonly string _path;
    private readonly string _done;
    private readonly byte[] _stamp;
    private readonly ManagedIngest? _job;
    private readonly List<PackDescriptor> _packs = [];
    private long _physical;
    private bool _exporting;
    private PublicationFiles? _stage;

    internal PublicationFiles Stage => _stage ??= new(Path.Combine(_path, Private), _live.Limits, _live.Signal);
    internal bool IsFinished => _path == _done;

    private IngestWorkspace(PublicationFiles live, Hash256 domain, string id, string path, ManagedIngest? job)
    {
        _live = live;
        _path = path;
        _done = Path.Combine(live.DirectoryPath, Finished + id);
        _stamp = SHA256.HashData(Encoding.ASCII.GetBytes("CSINGW01" + domain.ToHexLower() + id));
        _job = job;
    }

    internal static IngestWorkspace Create(PublicationFiles live, Hash256 domain, string id,
        ManagedIngest job, CancellationToken ct)
    {
        string path = Path.Combine(live.DirectoryPath, Active + id);
        var group = new IngestWorkspace(live, domain, id, path, job);
        if (RepackWorkspace.Exists(path) || RepackWorkspace.Exists(group._done))
            throw new IOException("Ingest workspace name in use.");
        if (OperatingSystem.IsWindows()) Directory.CreateDirectory(path);
        else Directory.CreateDirectory(path, UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute);
        Write(Path.Combine(path, Owner), f => f.Write(group._stamp));
        Directory.CreateDirectory(Path.Combine(path, Private));
        try
        {
            group.Barrier(ct);
            live.Barrier(ct);
            return group;
        }
        catch
        {
            group.DiscardPrivate(domain);
            throw;
        }
    }

    private void Barrier(CancellationToken ct) => new NativeDirectoryBarrier().Execute(_path, ct);

    private static void Write(string path, Action<Stream> write)
    {
        using var output = PublicationFiles.Create(path);
        write(output);
        LocalObjectFile.Flush(output);
    }

    // One root image, one 64-byte intent and one 32-byte success proof per
    // pack. The owner was charged before directory creation. Use subtraction
    // for arithmetic involving caller-controlled Int64 budgets.
    private long Metadata(int count) => _live.Limits.Size(count, 0) + 64L + 32L * count;

    internal void CheckNext(long bytes)
    {
        if (bytes < 0 || bytes > _job!.Remaining - _physical - Metadata(_packs.Count + 1))
            throw new PackLimitException("Managed ingest disk budget exceeded.");
    }

    internal void Add(PackDescriptor pack)
    {
        CheckNext(pack.PhysicalBytes);
        _physical += pack.PhysicalBytes;
        _packs.Add(pack);
    }

    private byte[] Seal(RootId root, string suffix) => SHA256.HashData(Encoding.ASCII.GetBytes(
        "CSINGR01" + Convert.ToHexString(_stamp) + root.Value.ToHexLower() + suffix));

    // Native identity is an additional rejection check only. The authority
    // comes from the post-install receipt under the closed writer protocol.
    private byte[] Proof(RootId root, PackId id, NativeHandleIdentity handle) => Seal(root, FormattableString.Invariant(
        $"{id.Value.ToHexLower()}/{(int)handle.Platform}/{(int)handle.Kind}/{handle.MountOrVolumeSerial}/{handle.DeviceMajor}/{handle.DeviceMinor}/{handle.VolumeGuid:N}/{handle.ObjectLow}/{handle.ObjectHigh}"));

    private string Receipt(PackId id, bool spent = false) =>
        Path.Combine(_path, id.Value.ToHexLower() + (spent ? ".spent" : ".ack"));

    internal async Task InstallAsync(CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        if (_packs.Count == 0) return;
        _job!.Charge(checked(_physical + Metadata(_packs.Count)));
        _packs.Sort(static (a, b) => IndexOrder.Compare(a.PackId.Value, b.PackId.Value));
        var root = RepositoryRoot.Create(_packs, [], _live.Limits, ct);
        Stage.Barrier(ct);
        _live.Signal(PublicationPoint.IngestStaged);
        ct.ThrowIfCancellationRequested();
        Write(Path.Combine(_path, Members), root.WriteTo);
        // From here on even a missing or damaged file cannot prove that
        // a pack never left staging. Require explicit reconciliation.
        _exporting = true;
        Write(Path.Combine(_path, Intent), file =>
        {
            Span<byte> id = stackalloc byte[32];
            root.Id.Value.CopyTo(id);
            file.Write(id);
            file.Write(Seal(root.Id, "intent"));
        });
        Barrier(ct);
        _live.Signal(PublicationPoint.IngestIntentReady);
        long remaining = _live.Limits.Index.MaxDecodedBytes;
        foreach (var pack in root.Packs)
        {
            ct.ThrowIfCancellationRequested();
            string source = Stage.PackPath(pack.PackId);
            string destination = _live.PackPath(pack.PackId);
            NativeHandleIdentity identity;
            using (var input = PublicationFiles.Read(source))
            {
                identity = NativeHandleProvenance.Observe(input.SafeFileHandle);
                remaining -= await VerifyAsync(input, remaining, pack, ct).ConfigureAwait(false);
            }
            LocalObjectFile.SyncPack(source);
            ct.ThrowIfCancellationRequested();
            if (!LocalObjectFile.Install(source, destination)) throw new PackCollisionException(destination);
            _live.Signal(PublicationPoint.IngestMoved);
            // Once moved, finish recording the evidence before observing cancellation.
            Stage.Barrier(default);
            _live.Barrier(default);
            using (var check = PublicationFiles.Read(destination))
                if (!identity.SameObject(NativeHandleProvenance.Observe(check.SafeFileHandle)))
                    throw new IOException("Ingest destination changed.");
            Write(Receipt(pack.PackId), f => f.Write(Proof(root.Id, pack.PackId, identity)));
            Barrier(default);
            _live.Signal(PublicationPoint.IngestInstalled);
        }
    }

    private async Task<long> VerifyAsync(Stream input, long remaining, PackDescriptor pack, CancellationToken ct)
    {
        var limits = _live.Limits.Index.Pack;
        limits = limits with { MaxDecodedBytes = Math.Min(remaining, limits.MaxDecodedBytes) };
        var verified = await PackReader.VerifyAsync(input, limits, pack, ct: ct).ConfigureAwait(false);
        return verified.Index.DecodedBytes;
    }

    // Ordinary failure before intent. Never inspect a public pack or
    // traverse other groups. Cleanup failure preserves the original error
    // and leaves the closed private namespace resumable by offline repair.
    internal void DiscardPrivate(Hash256 domain)
    {
        if (_exporting) return;
        try
        {
            if (Open(_live, domain, _path) == null ||
                RepackWorkspace.Exists(Path.Combine(_path, Intent)) || !Recognized(null, default))
                return;
            Discard(null, default);
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        catch (InvalidDataException) { }
        catch (AggregateException e) when (e.InnerExceptions.All(x => x is IOException or UnauthorizedAccessException)) { }
    }

    // An ACK that retained every original can forget its own receipts
    // directly. Do not list the store or turn post-ACK I/O into a failed write.
    internal void Published()
    {
        try
        {
            Finish(default);
            foreach (var pack in _packs)
                File.Delete(Path.Combine(_done, pack.PackId.Value.ToHexLower() + ".ack"));
            RemoveMetadata();
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        catch (AggregateException e) when (e.InnerExceptions.All(x => x is IOException or UnauthorizedAccessException)) { }
    }

    private void Finish(CancellationToken ct)
    {
        if (!IsFinished) PublicationFiles.InstallDirectory(_path, _done);
        _live.Barrier(ct);
        _live.Signal(PublicationPoint.IngestFinished);
    }

    private void RemoveMetadata()
    {
        string stage = Path.Combine(_done, Private);
        if (RepackWorkspace.Exists(stage)) Directory.Delete(stage);
        File.Delete(Path.Combine(_done, Intent));
        File.Delete(Path.Combine(_done, Members));
        File.Delete(Path.Combine(_done, Owner));
        Directory.Delete(_done);
        _live.Barrier(default);
    }
}
