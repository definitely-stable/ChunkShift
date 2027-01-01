using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

namespace ChunkShift.Repository;

/// <summary>Same-filesystem writes by cooperating owners. Directory ordering is a separate step.</summary>
internal static partial class LocalObjectFile
{
    internal static void Flush(FileStream file)
    {
        if (OperatingSystem.IsLinux())
        {
            file.Flush();
            SyncLinux(file.SafeFileHandle);
        }
        else file.Flush(flushToDisk: true);
    }

    // Pack v1 has its own sealing path. Apply a checked barrier before a
    // newly installed pack becomes a dependency of repository publication.
    internal static void SyncPack(string path)
    {
        if (!OperatingSystem.IsLinux()) return;
        using var file = File.OpenHandle(path, FileMode.Open, FileAccess.Read, FileShare.Read);
        SyncLinux(file);
    }

    private static void SyncLinux(SafeFileHandle file)
    {
        if (Fsync(file) != 0)
            throw new IOException($"fsync failed with errno {Marshal.GetLastPInvokeError()}.");
    }

    // Only an actual create collision permits checking the immutable winner.
    internal static bool Install(string from, string to)
    {
        if (OperatingSystem.IsLinux()) return RenameLinux(from, to, 1); // RENAME_NOREPLACE
        try
        {
            File.Move(from, to, overwrite: false);
            return true;
        }
        catch (IOException e) when (OperatingSystem.IsWindows()
            ? e.HResult is unchecked((int)0x80070050) or unchecked((int)0x800700B7)
            : e.HResult == 17)
        {
            return false;
        }
    }

    internal static void Replace(string from, string to)
    {
        if (OperatingSystem.IsLinux()) RenameLinux(from, to, 0);
        else File.Move(from, to, overwrite: true);
    }

    // Same-filesystem rename only. A copy fallback could expose incomplete
    // immutable bytes at the final name on a filesystem without hard links.
    private static bool RenameLinux(string from, string to, uint flags)
    {
        const int cwd = -100;
        if (RenameAt2(cwd, from, cwd, to, flags) == 0) return true;
        int error = Marshal.GetLastPInvokeError();
        if (flags == 1 && error == 17) return false;
        throw new IOException($"renameat2 failed with errno {error}.");
    }

    [LibraryImport("libc", EntryPoint = "renameat2", SetLastError = true, StringMarshalling = StringMarshalling.Utf8)]
    private static partial int RenameAt2(int oldDirectory, string source, int newDirectory, string target, uint flags);

    [LibraryImport("libc", EntryPoint = "fsync", SetLastError = true)]
    private static partial int Fsync(SafeFileHandle file);
}
