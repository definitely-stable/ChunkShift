using System.Runtime.InteropServices;

namespace ChunkShift.Repository.Catalogs;

internal sealed partial class PublicationFiles
{
    private const string Fence = "collection.guard";

    internal static void CreateCollectible(string path, TimeSpan grace, int keepGenerations = 1) =>
        CreateCollectible(path, grace, ["main"], keepGenerations);

    internal static void CreateCollectible(string path, TimeSpan grace,
        IReadOnlyCollection<string> names, int keepGenerations = 1)
    {
        byte[] policy = RetentionPolicy.Encode(grace, keepGenerations, names);
        string target = NativeDirectoryBarrier.ValidatePath(Path.GetFullPath(path));
        string parent = Path.GetDirectoryName(target) ?? throw new ArgumentException("Expected a child directory.", nameof(path));
        NativeDirectoryBarrier.ValidatePath(parent);
        if (!Directory.Exists(parent)) throw new DirectoryNotFoundException(parent);
        string stage = Path.Combine(parent, Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(stage);
        try
        {
            using (var file = Create(Path.Combine(stage, Fence)))
            {
                file.Write(policy);
                LocalObjectFile.Flush(file);
            }
            new NativeDirectoryBarrier().Execute(stage, default);
            InstallDirectory(stage, target);
            new NativeDirectoryBarrier().Execute(parent, default);
        }
        finally
        {
            if (Directory.Exists(stage)) Directory.Delete(stage, recursive: true);
        }
    }

    internal static void InstallDirectory(string stage, string target)
    {
        if (OperatingSystem.IsWindows()) Directory.Move(stage, target);
        else if (!LocalObjectFile.Install(stage, target)) throw new IOException("Destination exists.");
    }

    // Shared for the entire snapshot or writer lifetime. Exclusive only
    // for the final ref recheck and unlink. Never replace this lock file.
    internal FileStream? Pin(string? name = null) =>
        _managed ? LockCollection(false, name, out _) : null;

    internal FileStream? PinMigration(out RetentionPolicy? policy)
    {
        policy = null;
        return _managed ? PinRetention(out policy) : null;
    }

    internal FileStream PinRetention(out RetentionPolicy policy) => LockCollection(false, null, out policy);
    internal FileStream LockSweep(out RetentionPolicy policy) => LockCollection(true, null, out policy);

    private FileStream LockCollection(bool exclusive, string? name, out RetentionPolicy policy)
    {
        if (!_managed) throw new InvalidOperationException("Collection requires a managed repository.");
        var share = OperatingSystem.IsWindows() ? exclusive ? FileShare.None : FileShare.Read : FileShare.ReadWrite;
        var guard = new FileStream(Path.Combine(DirectoryPath, Fence), FileMode.Open, FileAccess.Read, share, 1);
        try
        {
            if (!OperatingSystem.IsWindows() && Flock(guard.SafeFileHandle, (exclusive ? 2 : 1) | 4) != 0)
                throw new IOException($"Collection lease unavailable, errno {Marshal.GetLastPInvokeError()}.");
            policy = RetentionPolicy.Read(guard);
            if (name != null && !policy.Names.Contains(name, StringComparer.Ordinal))
                throw new InvalidOperationException("Unregistered ref in managed repository.");
            return guard;
        }
        catch
        {
            guard.Dispose();
            throw;
        }
    }
}
