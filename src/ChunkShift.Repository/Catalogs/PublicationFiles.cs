using System.Runtime.InteropServices;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using Microsoft.Win32.SafeHandles;

namespace ChunkShift.Repository.Catalogs;

internal enum PublicationPoint
{
    PacksReady, SegmentStaged, SegmentInstalled, CatalogInstalled, ManifestInstalled, RootInstalled,
    GenerationInstalled, RefStaged, RefSwapped, RefSynced,
    IndexReady, CandidateOpened, IndexAdmitted, DependenciesChecked,
    MarkRun, MarkMerge, MarksReady, FrameCopied, RetirementStarted, PackDeleted, MigrationStaged, MigrationInstalled, HistoryVerified,
    LivenessJoined, PlanReady, IntentReady, ReplacementInstalled, OrphanReturned, RefReady, SweepSynced,
    IngestStaged, IngestIntentReady, IngestMoved, IngestInstalled, IngestReturnReady, IngestOrphanReturned, IngestFinished
}

internal sealed class PublicationUnknownException(string name, RepositoryHead candidate, Exception inner)
    : IOException($"Publication outcome unknown for {name}. Reconcile before retrying.", inner)
{
    internal string Name { get; } = name;
    internal RepositoryHead Candidate { get; } = candidate;
}

internal enum SwapResult { Published, Stale, Busy }

/// <summary>Private directory with stable ancestors and append-only immutable objects. Only offline migration reconciles ref names.</summary>
internal sealed partial class PublicationFiles
{
    internal string DirectoryPath { get; }
    internal RepositoryLimits Limits { get; }
    private readonly Action<PublicationPoint>? _checkpoint;
    private readonly bool _managed;

    internal PublicationFiles(string directory, RepositoryLimits limits, Action<PublicationPoint>? checkpoint)
    {
        limits.Validate();
        if (!NativeDirectoryBarrier.IsSupportedPlatform)
            throw new PlatformNotSupportedException("No local directory barrier for this platform.");
        DirectoryPath = NativeDirectoryBarrier.ValidatePath(Path.GetFullPath(directory));
        if (!Directory.Exists(DirectoryPath)) throw new DirectoryNotFoundException(DirectoryPath);
        // Only a freshly created managed directory can carry this file.
        // Never downgrade an already managed handle if the guard disappears.
        try
        {
            _ = File.GetAttributes(Path.Combine(DirectoryPath, Fence));
            _managed = true;
        }
        catch (FileNotFoundException) { _managed = false; }
        Limits = limits;
        _checkpoint = checkpoint;
    }

    internal string PackPath(PackId id) => Path.Combine(DirectoryPath, id.Value.ToHexLower() + ".pack");
    internal string ManifestPath(Hash256 hash) => Path.Combine(DirectoryPath, hash.ToHexLower() + ".csm");
    internal string RootPath(RootId id) => Path.Combine(DirectoryPath, id.Value.ToHexLower() + ".root");
    internal string GenerationPath(GenerationId id) => Path.Combine(DirectoryPath, id.Value.ToHexLower() + ".gen");
    private string RefPath(string name) => Path.Combine(DirectoryPath, $"ref-{name}.head");
    internal string Temp() => Path.Combine(DirectoryPath, $"{Guid.NewGuid():N}.tmp");

    internal IndexStore Index(Hash256 space, bool create = false, IndexLimits? limits = null)
    {
        string path = Path.Combine(DirectoryPath, "idx-" + space.ToHexLower());
        if (!create && !Directory.Exists(path)) throw new DirectoryNotFoundException(path);
        return new IndexStore(path, limits ?? Limits.Index, (file, point) =>
        {
            if (Path.GetExtension(file) == ".gix")
                Signal(point == IndexInstallPoint.Staged ? PublicationPoint.SegmentStaged : PublicationPoint.SegmentInstalled);
            else if (point == IndexInstallPoint.Installed) Signal(PublicationPoint.CatalogInstalled);
        });
    }

    internal static FileStream Read(string path) => new(path, FileMode.Open, FileAccess.Read,
        FileShare.Read | FileShare.Delete, 1, FileOptions.SequentialScan);

    internal static FileStream Create(string path) =>
        new(path, FileMode.CreateNew, FileAccess.Write, FileShare.None, 16 * 1024, FileOptions.SequentialScan);

    internal void Signal(PublicationPoint point) => _checkpoint?.Invoke(point);
    internal void Barrier(CancellationToken ct) => new NativeDirectoryBarrier().Execute(DirectoryPath, ct);

    internal RepositoryHead? Head(string name)
    {
        CatalogGeneration.CheckName(name);
        FileStream input;
        try { input = Read(RefPath(name)); }
        catch (FileNotFoundException) { return null; }
        using (input) return CatalogGeneration.ReadRef(input, name);
    }

    internal CatalogGeneration Generation(GenerationId id)
    {
        using var file = Read(GenerationPath(id));
        return CatalogGeneration.Open(file, id);
    }

    internal CatalogGeneration Generation(RepositoryHead head)
    {
        var generation = Generation(head.Id);
        if (generation.Head != head) throw new InvalidDataException("Ref and generation sequence differ.");
        return generation;
    }

    internal RepositoryRoot Root(RootId id, CancellationToken ct)
    {
        using var file = Read(RootPath(id));
        return RepositoryRoot.Open(file, id, Limits, ct);
    }

    internal void Put(string path, Action<Stream> write, PublicationPoint point, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        string stage = Temp();
        bool owned = false;
        try
        {
            using (var file = Create(stage))
            {
                owned = true;
                write(file);
                LocalObjectFile.Flush(file);
            }
            ct.ThrowIfCancellationRequested();
            if (LocalObjectFile.Install(stage, path)) owned = false;
            // The caller must reopen and verify even a pre-existing winner.
            Signal(point);
        }
        finally
        {
            if (owned) File.Delete(stage);
        }
    }

    // No process-global mutex. The kernel protects exactly one permanent lock
    // name per ref. Separate open descriptions also exclude threads in this process.
    private SafeFileHandle? TryLock(string name)
    {
        SafeFileHandle file;
        try
        {
            file = File.OpenHandle(Path.Combine(DirectoryPath, $"ref-{name}.lock"), FileMode.OpenOrCreate,
                FileAccess.ReadWrite, OperatingSystem.IsWindows() ? FileShare.None : FileShare.ReadWrite);
        }
        catch (IOException e) when (OperatingSystem.IsWindows()
            ? e.HResult == unchecked((int)0x80070020) : e.HResult == 11)
        {
            return null;
        }
        if (OperatingSystem.IsWindows()) return file;
        const int exclusiveNonblocking = 2 | 4;
        if (Flock(file, exclusiveNonblocking) == 0) return file;
        int error = Marshal.GetLastPInvokeError();
        file.Dispose();
        return error == 11 ? null : throw new IOException($"flock failed with errno {error}.");
    }

    [LibraryImport("libc", EntryPoint = "flock", SetLastError = true)]
    private static partial int Flock(SafeFileHandle handle, int operation);

    internal void CheckObservation(CollectionPlan plan, CancellationToken ct)
    {
        using var session = PinRetention(out var policy);
        if (policy.Digest != plan.Policy) throw new PublicationConflictException("Retention policy changed.");
        foreach (var observed in plan.Refs)
        {
            ct.ThrowIfCancellationRequested();
            if (Head(observed.Name) != observed.Head)
                throw new PublicationConflictException("A protected head changed during collection.");
        }
    }

    internal async Task<SwapResult> TrySwapAsync(string name, RepositoryHead? expected, CatalogGeneration candidate,
        Func<CancellationToken, Task> admit, CancellationToken ct, CollectionPlan? collection = null,
        RepackWorkspace? workspace = null)
    {
        CatalogGeneration.CheckName(name);
        if (candidate.Parent != expected?.Id || candidate.Head.Sequence - 1 != (expected?.Sequence ?? 0))
            throw new InvalidDataException("Candidate does not extend expected generation.");
        ct.ThrowIfCancellationRequested();
        string stage = workspace?.Stage.Temp() ?? Temp();
        bool owned = false, attempted = false;
        List<SafeFileHandle>? siblings = null;
        try
        {
            using (var file = Create(stage))
            {
                owned = true;
                file.Write(CatalogGeneration.EncodeRef(name, candidate.Head));
                LocalObjectFile.Flush(file);
            }
            workspace?.Stage.Barrier(ct);
            Signal(PublicationPoint.RefStaged);
            using (var check = Read(stage))
                if (CatalogGeneration.ReadRef(check, name) != candidate.Head)
                    throw new InvalidDataException("Staged ref changed.");

            // Do the expensive checks outside the short ref lock. Cooperative
            // writers only add immutable objects and never remove them.
            await admit(ct).ConfigureAwait(false);
            using var guard = TryLock(name);
            if (guard is null) return SwapResult.Busy;
            if (collection != null)
            {
                // A repack preview includes every name. Keep the final check
                // atomic with its CAS. All locks are nonblocking and bounded.
                siblings = new(collection.Refs.Count);
                foreach (var observed in collection.Refs)
                {
                    if (observed.Name == name) continue;
                    var sibling = TryLock(observed.Name);
                    if (sibling == null) return SwapResult.Busy;
                    siblings.Add(sibling);
                }
                CheckObservation(collection, ct);
            }
            if (Head(name) != expected) return SwapResult.Stale;
            if (collection != null) Signal(PublicationPoint.RefReady);
            ct.ThrowIfCancellationRequested();
            // The only visibility transition. Cancellation cannot turn it
            // into a failed operation once replacement may have occurred.
            attempted = true;
            LocalObjectFile.Replace(stage, RefPath(name));
            owned = false;
            Signal(PublicationPoint.RefSwapped);
            Barrier(CancellationToken.None);
            workspace?.Stage.Barrier(CancellationToken.None);
            if (Head(name) != candidate.Head) throw new IOException("Ref readback mismatch.");
            Signal(PublicationPoint.RefSynced);
            return SwapResult.Published;
        }
        catch (Exception failure) when (attempted)
        {
            throw new PublicationUnknownException(name, candidate.Head, failure);
        }
        finally
        {
            if (siblings != null)
                foreach (var sibling in siblings) sibling.Dispose();
            if (owned && !attempted) File.Delete(stage);
        }
    }
}
