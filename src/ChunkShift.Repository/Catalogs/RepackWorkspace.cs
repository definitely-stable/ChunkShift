using System.Security.Cryptography;
using System.Text;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Catalogs;

// All work runs under the permanent guard. A durable, private intent
// precedes the first no-replace move out of this directory. Recovery uses
// the original staged name as the witness of a failed or unattempted move.
internal sealed class RepackWorkspace : IDisposable
{
    internal const string Active = "gc-work-";
    internal const string Finished = "gc-done-";
    private const string Owner = "owner";
    private const string Intent = "intent";
    private const string Membership = "membership";
    private readonly PublicationFiles _live;
    private readonly string _id;
    private bool _armed;
    internal PublicationFiles Stage { get; }
    internal string DirectoryPath => Stage.DirectoryPath;

    private RepackWorkspace(PublicationFiles live, string id, string path)
    {
        _live = live;
        _id = id;
        Stage = new(path, live.Limits, live.Signal);
    }

    private static byte[] Stamp(string id, RetentionPolicy policy) =>
        SHA256.HashData(Encoding.ASCII.GetBytes("CSGCWORK1" + id + policy.Digest.ToHexLower()));

    internal static RepackWorkspace Create(PublicationFiles live, RetentionPolicy policy)
    {
        string id = Guid.NewGuid().ToString("N");
        string path = Path.Combine(live.DirectoryPath, Active + id);
        // The parent is private to cooperating writers. Refuse even a
        // pre-existing empty name. A racing creator cannot replace Owner.
        if (Exists(path) || Exists(Path.Combine(live.DirectoryPath, Finished + id)))
            throw new IOException("Collection workspace name in use.");
        if (OperatingSystem.IsWindows()) Directory.CreateDirectory(path);
        else Directory.CreateDirectory(path, UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute);
        Write(Path.Combine(path, Owner), f => f.Write(Stamp(id, policy)));
        return new(live, id, path);
    }

    // Bind the receipt to this particular workspace. A copied, otherwise
    // valid generation must never turn missing staged names into evidence
    // that this job installed another writer's objects.
    private byte[] Seal(ReadOnlySpan<byte> image)
    {
        using var checksum = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        checksum.AppendData("CSGCINT1"u8);
        checksum.AppendData(Encoding.ASCII.GetBytes(_id));
        checksum.AppendData(image);
        return checksum.GetHashAndReset();
    }

    private static void Write(string path, Action<Stream> write)
    {
        using var output = PublicationFiles.Create(path);
        write(output);
        LocalObjectFile.Flush(output);
    }

    internal static bool Exists(string path)
    {
        try
        {
            if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("Unexpected link in collection workspace.");
            return true;
        }
        catch (FileNotFoundException) { return false; }
    }

    internal static RepackWorkspace? Open(PublicationFiles live, RetentionPolicy policy, string path)
    {
        string name = Path.GetFileName(path);
        if (name.Length != Active.Length + 32 || !(name.StartsWith(Active, StringComparison.Ordinal) ||
            name.StartsWith(Finished, StringComparison.Ordinal))) return null;
        string id = name[Active.Length..];
        if (!Guid.TryParseExact(id, "N", out var guid) || guid.ToString("N") != id || !Exists(path)) return null;
        string marker = Path.Combine(path, Owner);
        if (!Exists(marker)) return null;
        using var input = PublicationFiles.Read(marker);
        Span<byte> stamp = stackalloc byte[32];
        if (input.Length != stamp.Length) return null;
        input.ReadExactly(stamp);
        if (!stamp.SequenceEqual(Stamp(id, policy))) return null;
        return new(live, id, path);
    }

    internal string IndexPath(Hash256 space) =>
        Path.Combine(_live.DirectoryPath, "idx-" + space.ToHexLower());

    internal void Install(RepositoryRoot prior, RepositoryRoot root, Hash256 space, GenerationId id,
        byte[] image, CancellationToken ct)
    {
        // Keep verified copies of the candidate membership and generation
        // inside the operation, even when both public names are installed.
        Write(Path.Combine(DirectoryPath, Membership), root.WriteTo);
        Write(Stage.RootPath(root.Id), root.WriteTo);
        Write(Stage.GenerationPath(id), file => file.Write(image));
        string pending = Stage.Temp();
        Write(pending, file =>
        {
            file.Write(image);
            file.Write(Seal(image));
        });
        Stage.Barrier(ct);
        _live.Barrier(ct);
        _armed = true;
        if (!LocalObjectFile.Install(pending, Path.Combine(DirectoryPath, Intent)))
            throw new IOException("Collection intent already exists.");
        Stage.Barrier(ct);
        _live.Signal(PublicationPoint.IntentReady);
        foreach (var pack in root.Packs)
        {
            ct.ThrowIfCancellationRequested();
            if (prior.Find(pack.PackId) != null) continue;
            if (!LocalObjectFile.Install(Stage.PackPath(pack.PackId), _live.PackPath(pack.PackId)))
                throw new PackCollisionException(_live.PackPath(pack.PackId));
            _live.Signal(PublicationPoint.ReplacementInstalled);
        }
        _live.Barrier(ct);
        _live.Signal(PublicationPoint.PacksReady);
        PublicationFiles.InstallDirectory(Stage.Index(space).DirectoryPath, IndexPath(space));
        _live.Barrier(ct);
        _live.Signal(PublicationPoint.IndexReady);
        // Existing content-addressed winners are rechecked at admission.
        LocalObjectFile.Install(Stage.RootPath(root.Id), _live.RootPath(root.Id));
        _live.Signal(PublicationPoint.RootInstalled);
        _live.Barrier(ct);
        LocalObjectFile.Install(Stage.GenerationPath(id), _live.GenerationPath(id));
        _live.Signal(PublicationPoint.GenerationInstalled);
        _live.Barrier(ct);
        Stage.Barrier(ct);
    }

    internal (CatalogGeneration Generation, RepositoryRoot Root)? ReadIntent(CancellationToken ct)
    {
        string intent = Path.Combine(DirectoryPath, Intent);
        if (!Exists(intent)) return null;
        using var input = PublicationFiles.Read(intent);
        if (input.Length != CatalogGeneration.ImageBytes + SHA256.HashSizeInBytes)
            throw new InvalidDataException("Invalid intent size.");
        var image = new byte[CatalogGeneration.ImageBytes];
        input.ReadExactly(image);
        Span<byte> tag = stackalloc byte[SHA256.HashSizeInBytes];
        input.ReadExactly(tag);
        if (!tag.SequenceEqual(Seal(image))) throw new InvalidDataException("Invalid collection intent.");
        var id = new GenerationId(IndexWire.Hash(image.AsSpan(^IndexWire.Footer)));
        var generation = CatalogGeneration.Open(new MemoryStream(image, writable: false), id);
        string membership = Path.Combine(DirectoryPath, Membership);
        if (!Exists(membership)) throw new InvalidDataException("Missing collection membership.");
        using var file = PublicationFiles.Read(membership);
        return (generation, RepositoryRoot.Open(file, generation.Root, _live.Limits, ct));
    }

    internal void Published() => _armed = false;

    // Move the entire workspace to a state that can only be discarded
    // before removing *any* staged names. Never interpret a partial discard
    // as a successful move into the repository.
    internal void Discard()
    {
        string done = Path.Combine(_live.DirectoryPath, Finished + _id);
        if (DirectoryPath != done)
            PublicationFiles.InstallDirectory(DirectoryPath, done);
        _live.Barrier(default);
        // The marker is the last file to go. A second crash during a
        // large discard still leaves an identifiable, discard-only job.
        foreach (var entry in Directory.EnumerateFileSystemEntries(done))
        {
            if (Path.GetFileName(entry) == Owner) continue;
            var attributes = File.GetAttributes(entry);
            if ((attributes & FileAttributes.Directory) == 0) File.Delete(entry);
            else Directory.Delete(entry, recursive: (attributes & FileAttributes.ReparsePoint) == 0);
        }
        File.Delete(Path.Combine(done, Owner));
        Directory.Delete(done);
        _live.Barrier(default);
    }

    public void Dispose()
    {
        if (_armed) return;
        // An acknowledged publication remains successful even if cleanup
        // has to be retried under the exclusive reconciliation lease.
        try { Discard(); }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        // NativeDirectoryBarrier preserves both errors when sync and close fail.
        catch (AggregateException e) when (e.InnerExceptions.All(x => x is IOException or UnauthorizedAccessException)) { }
    }
}
