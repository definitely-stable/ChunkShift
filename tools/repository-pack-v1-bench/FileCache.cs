using System.IO.MemoryMappedFiles;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

namespace ChunkShift.Repository.PackV1Bench;

// Only operates on the worker's own closed, throwaway files. Do not disturb host caches.
internal static partial class FileCache
{
    internal sealed record Status(int Pages, int Resident, string Outcome);

    internal static Status Inspect(IEnumerable<string> paths, bool evict)
    {
        if (!OperatingSystem.IsLinux()) return new(0, 0, "unsupported");
        int pages = 0, resident = 0;
        foreach (string path in paths)
        {
            using var file = evict ? new FileStream(path, FileMode.Open, FileAccess.ReadWrite, FileShare.None)
                : File.OpenRead(path);
            if (evict)
            {
                file.Flush(flushToDisk: true);
                int code = Advise(file.SafeFileHandle, 0, 0, 4); // POSIX_FADV_DONTNEED
                if (code != 0) return new(pages, resident, "fadvise-" + code);
            }
            using var map = MemoryMappedFile.CreateFromFile(file, null, 0, MemoryMappedFileAccess.Read,
                HandleInheritability.None, leaveOpen: true);
            using var view = map.CreateViewAccessor(0, 0, MemoryMappedFileAccess.Read);
            int count = checked((int)((file.Length + Environment.SystemPageSize - 1) / Environment.SystemPageSize));
            byte[] flags = new byte[count];
            if (Residency(view.SafeMemoryMappedViewHandle, (nuint)file.Length, flags) != 0)
                return new(pages, resident, "mincore-" + Marshal.GetLastPInvokeError());
            pages += count;
            resident += flags.Count(v => (v & 1) != 0);
        }
        return new(pages, resident, resident == 0 ? "page-cold" :
            resident == pages ? "fully-resident" : "partially-resident");
    }

    [LibraryImport("libc", EntryPoint = "posix_fadvise")]
    private static partial int Advise(SafeFileHandle fd, long offset, long length, int advice);

    [LibraryImport("libc", EntryPoint = "mincore", SetLastError = true)]
    private static partial int Residency(SafeMemoryMappedViewHandle start, nuint bytes, [Out] byte[] pages);
}
