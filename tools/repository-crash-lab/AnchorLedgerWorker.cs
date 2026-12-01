using System.Globalization;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using ChunkShift.Repository;
using System.Text.Json;

internal static partial class AnchorLedgerWorker
{
    internal static void Run(string source, string parent, string inheritedLease)
    {
        Require(OperatingSystem.IsLinux(), "Linux lease only.");
        int lease = int.Parse(inheritedLease, NumberStyles.None, CultureInfo.InvariantCulture);
        Require(lease > 2, "Invalid inherited descriptor.");
        // The parent passed the SAME open file description. Never LOCK_UN
        // or independently reopen a lease. Retain the raw fd until process
        // exit; kernel teardown releases only this reference.
        Require(NativeHandleProvenance.ObserveOwnedHandle(lease).Kind == HandleObjectKind.Directory &&
            string.Equals(new FileInfo($"/proc/self/fd/{lease}").LinkTarget,
                NativeDirectoryBarrier.ValidatePath(parent), StringComparison.Ordinal),
            "Inherited lease directory differs.");
        Require(File.ReadLines($"/proc/self/fdinfo/{lease}").Any(line =>
            line.StartsWith("lock:", StringComparison.Ordinal) &&
            line.Contains("FLOCK", StringComparison.Ordinal) &&
            line.Contains("WRITE", StringComparison.Ordinal)), "Inherited exclusive flock absent.");
        // Linux F_SETFD=2, FD_CLOEXEC=1. Do not propagate this fd to a future exec.
        if (SetFdFlags(lease, 2, 1) != 0)
        {
            throw new IOException($"fcntl F_SETFD failed: {Marshal.GetLastPInvokeError()}");
        }
        const int frame = PrivateLedgerSession.FrameBytes;
        byte[] bytes = new byte[2 * frame];
        using (var stream = File.OpenRead(source))
        {
            Require(stream.Length == bytes.Length, "Fixture extent.");
            stream.ReadExactly(bytes);
            Require(stream.ReadByte() == -1, "Fixture EOF.");
        }

        // A lab-only cut after the actual append, before file fsync.
        bool park = false;
        int next = 0;
        var session = new PrivateLedgerSession(parent, stage =>
        {
            if (park && stage == "AppendFrame")
            {
                Console.WriteLine(JsonSerializer.Serialize(new
                {
                    kind = "lease-worker-park", pid = Environment.ProcessId,
                    lease_fd = lease, count = next, stage,
                }));
                Console.Out.Flush();
                using var gate = new ManualResetEventSlim(false);
                gate.Wait();
                throw new InvalidOperationException("Unexpected checkpoint continuation.");
            }
        });
        while (true)
        {
            string? command = Console.ReadLine();
            if (command is null or "quit")
            {
                return;
            }

            park = next == 1 && command == "append-1-park";
            Require(next <= 2 && (park || command == (next == 0 ? "create" : $"append-{next}")),
                "Unexpected ledger command.");
            if (next == 0)
            {
                session.Create();
            }
            else
            {
                session.Append(bytes.AsSpan((next - 1) * frame, frame));
            }

            Require(session.State == "Observed" && session.ObservedBytes == next * frame &&
                session.OwnershipConfirmed && session.WriterClosed && session.ReaderClosed &&
                session.ParentClosed, "Ledger operation not fully observed.");
            Console.WriteLine(JsonSerializer.Serialize(new
            {
                command, pid = Environment.ProcessId, count = next,
                state = session.State, observed_bytes = session.ObservedBytes,
                owned = session.OwnershipConfirmed, writer_closed = session.WriterClosed,
                reader_closed = session.ReaderClosed, parent_closed = session.ParentClosed,
                sha256 = Convert.ToHexStringLower(SHA256.HashData(bytes.AsSpan(0, next * frame))),
            }));
            Console.Out.Flush();
            next++;
        }
    }

    [LibraryImport("libc", EntryPoint = "fcntl", SetLastError = true)]
    private static partial int SetFdFlags(int fd, int command, int flags);

    private static void Require(bool condition, string message)
    {
        if (!condition)
        {
            throw new InvalidDataException(message);
        }
    }
}
