using System.Runtime.InteropServices;

namespace ChunkShift.Repository.Packs;

internal enum PackBoundary
{
    BeforeCreate, BeforeFlush, AfterFlush, AfterClose, BeforePromote, AfterPromote
}

internal sealed class PackCollisionException(string path)
    : IOException($"PackId destination already exists: {path}");

internal sealed class PackInstallUncertainException(string path, Exception cause)
    : IOException($"Inspect the installation outcome at {path}. No publication ACK.", cause);

/// <summary>
/// One owned temporary object in a caller-controlled, stable local directory.
/// Only independent installs may race on the final name. No directory durability,
/// catalog transaction or authority to clean up other owners' files.
/// </summary>
internal sealed partial class PackFile : IDisposable
{
    private readonly Action<PackBoundary, string>? _checkpoint;
    private readonly string _directory;
    private FileStream? _file;
    private NativeHandleIdentity _identity;
    private State _state;
    private PackDescriptor _descriptor;

    internal string TemporaryPath { get; }
    internal long ReservedBytes { get; set; }
    internal long PayloadEnd { get; private set; }
    internal FileStream Output => _file ?? throw new InvalidOperationException("No open pack output.");
    internal bool Uncertain => _state is State.Creating or State.Installing;

    internal PackFile(string directory, Action<PackBoundary, string>? checkpoint = null)
    {
        _directory = Path.GetFullPath(directory);
        TemporaryPath = Path.Combine(_directory, $"{Guid.NewGuid():N}.tmp");
        _checkpoint = checkpoint;
    }

    internal void Create()
    {
        Ensure(State.New);
        if (!NativeDirectoryBarrier.IsSupportedPlatform || !BitConverter.IsLittleEndian)
        {
            throw new PlatformNotSupportedException("No local pack file identity for this ABI.");
        }
        _state = State.Creating;
        _checkpoint?.Invoke(PackBoundary.BeforeCreate, TemporaryPath);
        _file = new FileStream(TemporaryPath, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None,
            16 * 1024, FileOptions.Asynchronous);
        _state = State.Writing;
        _identity = NativeHandleProvenance.Observe(_file.SafeFileHandle);
    }

    internal async Task SealAsync(PackDescriptor expected, PackLimits limits, CancellationToken ct,
        Action<PackIndex>? reconcile = null)
    {
        Ensure(State.Writing);
        ct.ThrowIfCancellationRequested();
        _checkpoint?.Invoke(PackBoundary.BeforeFlush, TemporaryPath);
        Output.Flush(flushToDisk: true);
        _checkpoint?.Invoke(PackBoundary.AfterFlush, TemporaryPath);
        await Output.DisposeAsync().ConfigureAwait(false);
        _file = null;
        _checkpoint?.Invoke(PackBoundary.AfterClose, TemporaryPath);
        _descriptor = expected;
        using (var source = OpenOwned())
        {
            var result = await PackReader.VerifyAsync(source, limits, expected, ct: ct).ConfigureAwait(false);
            PayloadEnd = result.Index.DirectoryOffset;
            reconcile?.Invoke(result.Index);
        }
        ct.ThrowIfCancellationRequested();
        _state = State.Sealed;
    }

    internal FileStream OpenDuplicateSource()
    {
        Ensure(State.Sealed);
        return OpenOwned();
    }

    private FileStream OpenOwned()
    {
        var file = new FileStream(TemporaryPath, FileMode.Open, FileAccess.Read, FileShare.Read, 1,
            FileOptions.Asynchronous | FileOptions.RandomAccess);
        try
        {
            if (!_identity.SameObject(NativeHandleProvenance.Observe(file.SafeFileHandle)) ||
                file.Length != _descriptor.PhysicalBytes)
            {
                throw new IOException("Private pack ownership or extent changed.");
            }
            return file;
        }
        catch
        {
            file.Dispose();
            throw;
        }
    }

    internal async Task<string> PromoteAsync(PackLimits limits, CancellationToken ct)
    {
        Ensure(State.Sealed);
        string destination = Path.Combine(_directory, _descriptor.PackId.Value.ToHexLower() + ".pack");
        _checkpoint?.Invoke(PackBoundary.BeforePromote, TemporaryPath);
        using (var source = OpenOwned())
        {
            // The object can have spent time in a private batch since sealing.
            await PackReader.VerifyAsync(source, limits, _descriptor, ct: ct).ConfigureAwait(false);
        }
        ct.ThrowIfCancellationRequested();
        _state = State.Installing;
        try
        {
            MoveNoReplace(TemporaryPath, destination);
            _state = State.Installed;
            ReservedBytes = 0;
            _checkpoint?.Invoke(PackBoundary.AfterPromote, destination);
            return destination;
        }
        catch (PackCollisionException) when (_state == State.Installing)
        {
            _state = State.Sealed;
            throw;
        }
        catch (Exception failure)
        {
            // No rollback or retry after an ambiguous namespace operation.
            throw new PackInstallUncertainException(destination, failure);
        }
    }

    private static void MoveNoReplace(string source, string destination)
    {
        if (OperatingSystem.IsLinux())
        {
            const int atFdcwd = -100;
            const uint noReplace = 1;
            if (RenameAt2(atFdcwd, source, atFdcwd, destination, noReplace) == 0)
            {
                return;
            }
            int error = Marshal.GetLastPInvokeError();
            if (error == 17) // EEXIST
            {
                throw new PackCollisionException(destination);
            }
            throw new IOException($"renameat2(RENAME_NOREPLACE) failed with errno {error}.");
        }
        if (OperatingSystem.IsWindows())
        {
            if (MoveFileEx(source, destination, 0) != 0)
            {
                return;
            }
            int error = Marshal.GetLastPInvokeError();
            if (error is 80 or 183) // ERROR_FILE_EXISTS, ERROR_ALREADY_EXISTS
            {
                throw new PackCollisionException(destination);
            }
            throw new IOException($"MoveFileExW failed with error {error}.");
        }
        throw new PlatformNotSupportedException("No qualified no-replace operation on this platform.");
    }

    [LibraryImport("libc", EntryPoint = "renameat2", SetLastError = true, StringMarshalling = StringMarshalling.Utf8)]
    private static partial int RenameAt2(int oldDir, string source, int newDir, string destination, uint flags);

    [LibraryImport("kernel32.dll", EntryPoint = "MoveFileExW", SetLastError = true, StringMarshalling = StringMarshalling.Utf16)]
    private static partial int MoveFileEx(string source, string destination, uint flags);

    private enum State { New, Creating, Writing, Sealed, Installing, Installed, Disposed }

    private void Ensure(State expected)
    {
        if (_state != expected)
        {
            throw new InvalidOperationException("Unexpected pack file state.");
        }
    }

    public void Dispose()
    {
        if (Uncertain || _state is State.Installed or State.Disposed)
        {
            return;
        }

        _file?.Dispose();
        _file = null;
        if (_state is State.Writing or State.Sealed)
        {
            // The directory is exclusively held. Still refuse a detected
            // replacement, including the same bytes under a different inode.
            using (var check = File.OpenHandle(TemporaryPath, FileMode.Open, FileAccess.Read, FileShare.Read))
            {
                if (!_identity.SameObject(NativeHandleProvenance.Observe(check)))
                {
                    throw new IOException("Private path no longer names the owned pack.");
                }
            }
            File.Delete(TemporaryPath);
        }
        _state = State.Disposed;
        ReservedBytes = 0;
    }
}
