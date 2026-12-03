using System.Globalization;
using System.Runtime.InteropServices;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository;
using Microsoft.Win32.SafeHandles;

internal static partial class PackObservationProbe
{
    internal static async Task RunAsync(string inheritedPack)
    {
        Require(OperatingSystem.IsLinux() &&
            Environment.GetEnvironmentVariable("GITHUB_ACTIONS") == "true" &&
            Environment.GetEnvironmentVariable("RUNNER_ENVIRONMENT") == "github-hosted",
            "Hosted Linux only.");
        int fd = int.Parse(inheritedPack, NumberStyles.None, CultureInfo.InvariantCulture);
        Require(fd > 2, "Invalid inherited Pack fd.");
        object receipt;
        try
        {
            int flags = GetFlags(fd, 3); // F_GETFL
            Require(flags >= 0 && (flags & 3) == 0, "Pack fd not read-only.");
            Require(SetFlags(fd, 2, 1) == 0, "Cannot set CLOEXEC.");
            NativeHandleIdentity before = NativeHandleProvenance.ObserveOwnedHandle(fd);
            Require(before.Kind == HandleObjectKind.RegularFile, "Pack fd not regular.");
            Console.WriteLine(JsonSerializer.Serialize(new
            {
                kind = "pack-verifier-ready", pid = Environment.ProcessId, fd,
                inode = before.ObjectLow, major = before.DeviceMajor, minor = before.DeviceMinor,
                mount = before.MountOrVolumeSerial,
            }));
            Console.Out.Flush();
            Require(Console.ReadLine() == "verify", "Wrong verifier release.");
            // No pathname reopen. The inherited fd is the same open file
            // description as the observer's held read-only fd. Dispose the
            // non-owning wrapper, then explicitly check one native close.
            using (var handle = new SafeFileHandle((nint)fd, ownsHandle: false))
            using (var stream = new FileStream(handle, FileAccess.Read, 1, isAsync: false))
            {
                var limits = new RawPackReadLimits(4 * 1024 * 1024, 1024, 1024 * 68, 256 * 1024);
                VerifiedRawPack verified = await RawPackReader.VerifyAsync(stream, limits).ConfigureAwait(false);
                RawPackDescriptor d = verified.Descriptor;
                NativeHandleIdentity after = NativeHandleProvenance.ObserveOwnedHandle(fd);
                Require(before == after && stream.Length == d.PhysicalBytes, "Verifier handle changed.");
                int suite = d.HashSuite == HashSuiteIds.Sha256V1 ? 2 :
                    d.HashSuite == HashSuiteIds.Blake3256V1 ? 1 :
                    throw new InvalidDataException("Unknown verified suite.");
                receipt = new
                {
                    kind = "pack-verified", pid = Environment.ProcessId, fd,
                    inode = after.ObjectLow, major = after.DeviceMajor, minor = after.DeviceMinor,
                    mount = after.MountOrVolumeSerial, pack_id = d.PackId.Value.ToHexLower(),
                    digest = d.PackDigest.Value.ToHexLower(), length = d.PhysicalBytes,
                    suite, frames = d.FrameCount, reader_closed = true,
                };
            }
        }
        catch (Exception primary)
        {
            try
            {
                CloseChecked(fd);
            }
            catch (Exception cleanup)
            {
                throw new AggregateException("Pack verification and close failed.", primary, cleanup);
            }

            throw;
        }

        // Success path is outside the operation catch: a failed close must
        // never cause a second close. Publish the receipt only after success.
        CloseChecked(fd);
        Console.WriteLine(JsonSerializer.Serialize(receipt));
    }

    [LibraryImport("libc", EntryPoint = "fcntl", SetLastError = true)]
    private static partial int GetFlags(int fd, int command);

    [LibraryImport("libc", EntryPoint = "fcntl", SetLastError = true)]
    private static partial int SetFlags(int fd, int command, int flags);

    private static void CloseChecked(int fd)
    {
        if (Close(fd) != 0)
        {
            throw new IOException($"Pack close failed: {Marshal.GetLastPInvokeError()}");
        }
    }

    [LibraryImport("libc", EntryPoint = "close", SetLastError = true)]
    private static partial int Close(int fd);

    private static void Require(bool condition, string message)
    {
        if (!condition)
        {
            throw new InvalidDataException(message);
        }
    }
}
