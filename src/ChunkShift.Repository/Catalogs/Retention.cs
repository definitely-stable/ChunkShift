using System.Runtime.InteropServices;
using System.Security.Cryptography;
using static System.Buffers.Binary.BinaryPrimitives;

namespace ChunkShift.Repository.Catalogs;

// An opt-in local discipline. Never enable deletion in an existing store:
// neither its other refs nor its already open readers would be accounted for.
internal sealed partial class PublicationFiles
{
    private const string Fence = "collection.guard";
    private const int PolicyBytes = 20;
    private static ReadOnlySpan<byte> Magic => "CSGC0001"u8;

    internal static void CreateCollectible(string path, TimeSpan grace, int keepGenerations = 1)
    {
        ArgumentOutOfRangeException.ThrowIfLessThan(grace, TimeSpan.Zero);
        ArgumentOutOfRangeException.ThrowIfLessThan(keepGenerations, 1);
        string target = Path.GetFullPath(path);
        string parent = Path.GetDirectoryName(target) ?? throw new ArgumentException("Expected a child directory.", nameof(path));
        string stage = Path.Combine(parent, Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(stage);
        try
        {
            Span<byte> data = stackalloc byte[PolicyBytes + 32];
            Magic.CopyTo(data);
            WriteInt64LittleEndian(data[8..], grace.Ticks);
            WriteInt32LittleEndian(data[16..], keepGenerations);
            SHA256.HashData(data[..PolicyBytes], data[PolicyBytes..]);
            using (var file = Create(Path.Combine(stage, Fence)))
            {
                file.Write(data);
                file.Flush(true);
            }
            var barrier = new NativeDirectoryBarrier();
            barrier.Execute(stage, default);
            Directory.Move(stage, target);
            new NativeDirectoryBarrier().Execute(parent, default);
        }
        finally
        {
            if (Directory.Exists(stage)) Directory.Delete(stage, recursive: true);
        }
    }

    // Shared for the entire snapshot or writer lifetime. Exclusive only
    // for the final ref recheck and unlink. Never replace this lock file.
    internal FileStream? Pin(string? name = null) => LockCollection(false, name, out _, out _);

    internal FileStream PinRetention(out int keep) =>
        LockCollection(false, "main", out _, out keep)
        ?? throw new InvalidOperationException("Collection requires a fresh managed repository.");

    internal FileStream LockSweep(out TimeSpan grace, out int keep) =>
        LockCollection(true, "main", out grace, out keep)
        ?? throw new InvalidOperationException("Collection requires a fresh managed repository.");

    private FileStream? LockCollection(bool exclusive, string? name, out TimeSpan grace, out int keep)
    {
        grace = default;
        keep = 0;
        if (!_managed) return null;
        var share = OperatingSystem.IsWindows() ? exclusive ? FileShare.None : FileShare.Read : FileShare.ReadWrite;
        var guard = new FileStream(Path.Combine(DirectoryPath, Fence), FileMode.Open, FileAccess.Read, share, 1);
        try
        {
            if (name != null && name != "main")
                throw new InvalidOperationException("Only the main ref is allowed under managed collection.");
            if (!OperatingSystem.IsWindows() && Flock(guard.SafeFileHandle, (exclusive ? 2 : 1) | 4) != 0)
                throw new IOException($"Collection lease unavailable, errno {Marshal.GetLastPInvokeError()}.");
            Span<byte> data = stackalloc byte[PolicyBytes + 32];
            guard.ReadExactly(data);
            grace = TimeSpan.FromTicks(ReadInt64LittleEndian(data[8..]));
            keep = ReadInt32LittleEndian(data[16..]);
            if (guard.Length != data.Length || !data[..8].SequenceEqual(Magic) || keep < 1 ||
                grace < TimeSpan.Zero || !data[PolicyBytes..].SequenceEqual(SHA256.HashData(data[..PolicyBytes])))
                throw new InvalidDataException("Invalid retention policy.");
            return guard;
        }
        catch
        {
            guard.Dispose();
            throw;
        }
    }
}
