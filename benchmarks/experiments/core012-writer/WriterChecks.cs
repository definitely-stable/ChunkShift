using System.Buffers.Binary;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Manifest;
using ChunkShift.Primitives;

internal static partial class Program
{
    private static readonly TimeSpan Timeout = TimeSpan.FromSeconds(30);

    private static async Task CheckLayoutAsync(string runId)
    {
        // Check the actual writer at every occupancy, both fresh and after
        // a full block. Keep one bounded destination and a rolling digest.
        using var output = new MemoryStream(320 * 1024);
        using var digest = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        for (int first = 0; first <= Capacity; first += Capacity)
        {
            for (int n = 1; n <= Capacity; n++)
            {
                output.SetLength(0);
                var result = await WriteAsync(output, first + n, HashSuiteIds.Default, bidx: false);
                CheckBlocks(output.GetBuffer().AsSpan(0, checked((int)output.Length)), first + n, digest);
                Require(result.ChunkBlockCount == (first == 0 ? 1UL : 2UL), "Unexpected block count");
            }
        }

        Console.WriteLine(JsonSerializer.Serialize(new
        {
            RunId = runId, Runtime = RuntimeInformation.FrameworkDescription,
            LayoutCases = Capacity * 2, BlockBytesSha256 = Convert.ToHexString(digest.GetHashAndReset()),
        }));
    }

    private static void CheckBlocks(ReadOnlySpan<byte> bytes, int count, IncrementalHash digest)
    {
        // Offsets and sizes from CSM v1 §§4 and 6, independent of encoder constants.
        int pos = 32 + 16 + checked((int)BinaryPrimitives.ReadUInt64LittleEndian(bytes[40..]));
        ulong offset = 0;
        for (int first = 0; first < count; first += Capacity)
        {
            int n = Math.Min(Capacity, count - first);
            ReadOnlySpan<byte> block = bytes.Slice(pos, 44 + 36 * n);
            Require(block[..4].SequenceEqual("CBLK"u8) &&
                BinaryPrimitives.ReadUInt32LittleEndian(block[4..]) == 1 &&
                BinaryPrimitives.ReadUInt64LittleEndian(block[8..]) == (ulong)(28 + 36 * n) &&
                BinaryPrimitives.ReadUInt32LittleEndian(block[16..]) == n &&
                BinaryPrimitives.ReadUInt32LittleEndian(block[20..]) == 0 &&
                BinaryPrimitives.ReadUInt64LittleEndian(block[24..]) == (ulong)first &&
                BinaryPrimitives.ReadUInt64LittleEndian(block[32..]) == offset, "Invalid CBLK prefix");
            for (int i = 0; i < n; i++)
            {
                Pair expected = Pairs[first + i];
                var id = Hash256.FromBytes(block.Slice(40 + 32 * i, 32));
                uint length = BinaryPrimitives.ReadUInt32LittleEndian(block[(40 + 32 * n + 4 * i)..]);
                Require(id == expected.Id.Value && length == expected.Length, "CBLK layout mismatch");
                offset = checked(offset + length);
            }

            Require(Crc32C.Compute(block[..^4]) == BinaryPrimitives.ReadUInt32LittleEndian(block[^4..]),
                "CBLK CRC mismatch");
            digest.AppendData(block);
            pos += block.Length;
        }

        Require(bytes.Slice(pos, 4).SequenceEqual("CEND"u8), "Extra CBLK bytes");
    }

    private static async Task CheckFailuresAsync(string runId)
    {
        using var output = new MemoryStream();
        using var session = await OpenAsync(output, HashSuiteIds.Default, bidx: true);
        await ExpectAsync<ArgumentOutOfRangeException>(
            session.AppendAsync(Pairs[0].Id, 0, CancellationToken.None).AsTask());
        Require(session.ChunkCount == 0 && session.ContentLength == 0, "Invalid length changed totals");
        await AppendAsync(session, 64);
        ulong before = session.ContentLength;
        await ExpectAsync<ArgumentOutOfRangeException>(
            session.AppendAsync(Pairs[64].Id, 0, CancellationToken.None).AsTask());
        Require(session.ChunkCount == 64 && session.ContentLength == before, "Invalid 65th entry changed totals");
        await session.AppendAsync(Pairs[64].Id, Pairs[64].Length, CancellationToken.None);
        _ = await session.CompleteAsync(CancellationToken.None);
        long end = output.Length;
        await ExpectAsync<InvalidOperationException>(session.CompleteAsync(CancellationToken.None));
        await ExpectAsync<InvalidOperationException>(
            session.AppendAsync(Pairs[0].Id, 1, CancellationToken.None).AsTask());
        session.Dispose();
        session.Dispose();
        await ExpectAsync<ObjectDisposedException>(session.CompleteAsync(CancellationToken.None));
        await ExpectAsync<ObjectDisposedException>(
            session.AppendAsync(Pairs[0].Id, 1, CancellationToken.None).AsTask());
        Require(output.CanWrite && output.Length == end, "Session closed or rewrote the caller's stream");

        int suspendedWrites = await CheckWritesAsync([57, Capacity]);
        int growthWrites = await CheckWritesAsync([64, 65, Capacity + 64, Capacity + 65, 2 * Capacity]);
        Console.WriteLine(JsonSerializer.Serialize(new
        {
            RunId = runId, Runtime = RuntimeInformation.FrameworkDescription,
            SuspendedWrites = suspendedWrites, GrowthSuspendedWrites = growthWrites,
            ZeroLengthRejected = true, RepeatedCompleteRejected = true, CallerOwnsOutput = true,
        }));
    }

    private static async Task<int> CheckWritesAsync(int[] counts)
    {
        int tested = 0;
        foreach (int count in counts)
        {
            foreach (var action in new[] { WriteAction.Succeed, WriteAction.Fail, WriteAction.Cancel })
            {
                await CheckSuspendedWriteAsync(count, action);
                tested++;
            }
        }
        return tested;
    }

    private static async Task CheckSuspendedWriteAsync(int count, WriteAction action)
    {
        // The preamble and CORE precede all data writes. Suspend the last
        // CBLK, including a short block encoded after the buffer was reused.
        int targetCall = 3 + (count - 1) / Capacity;
        int targetBytes = 44 + 36 * (1 + (count - 1) % Capacity);
        using var output = new PausedOutput(action, targetCall, targetBytes);
        using var session = await OpenAsync(output, HashSuiteIds.Default, bidx: true);
        using var cancellation = new CancellationTokenSource();
        bool full = count % Capacity == 0;
        await AppendAsync(session, full ? count - 1 : count);
        Require(output.Calls == targetCall - 1, "Early block flush");
        output.Armed = true;
        Pair last = Pairs[count - 1];
        Task pending = full
            ? session.AppendAsync(last.Id, last.Length, cancellation.Token).AsTask()
            : session.CompleteAsync(cancellation.Token);
        try
        {
            if (await Task.WhenAny(output.BlockEntered.Task, pending).WaitAsync(Timeout) == pending)
            {
                await pending;
                throw new InvalidDataException("Missing suspended CBLK write");
            }
            Require(!pending.IsCompleted && output.Calls == targetCall, "Writer advanced during an outstanding write");
            if (action == WriteAction.Cancel)
            {
                cancellation.Cancel();
            }
        }
        finally
        {
            output.Resume.TrySetResult();
        }

        if (action == WriteAction.Succeed)
        {
            await pending.WaitAsync(Timeout);
            if (full)
            {
                Pair next = Pairs[count++];
                await session.AppendAsync(next.Id, next.Length, CancellationToken.None);
                _ = await session.CompleteAsync(CancellationToken.None);
            }
            using var digest = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
            CheckBlocks(output.GetBuffer().AsSpan(0, checked((int)output.Length)), count, digest);
        }
        else
        {
            if (action == WriteAction.Fail)
            {
                Require(ReferenceEquals(output.Failure, await ExpectAsync<IOException>(pending)),
                    "Write fault was replaced");
            }
            else
            {
                _ = await ExpectAsync<OperationCanceledException>(pending);
            }
            Require(output.Calls == targetCall, "Extra output after a failed write");
        }

        session.Dispose();
        Require(output.CanWrite && output.Checked, "Missing write lifetime or ownership check");
    }

    private static async Task<T> ExpectAsync<T>(Task operation) where T : Exception
    {
        try
        {
            await operation.WaitAsync(Timeout);
        }
        catch (T exception)
        {
            return exception;
        }
        throw new InvalidDataException("Expected " + typeof(T).Name);
    }

    private enum WriteAction { Succeed, Fail, Cancel }

    private sealed class PausedOutput(WriteAction action, int targetCall, int targetBytes) : MemoryStream(320 * 1024)
    {
        internal TaskCompletionSource BlockEntered { get; } =
            new(TaskCreationOptions.RunContinuationsAsynchronously);
        internal TaskCompletionSource Resume { get; } =
            new(TaskCreationOptions.RunContinuationsAsynchronously);
        internal IOException Failure { get; } = new("Injected output failure");
        internal int Calls { get; private set; }
        internal bool Armed { get; set; }
        internal bool Checked { get; private set; }

        public override async ValueTask WriteAsync(
            ReadOnlyMemory<byte> buffer, CancellationToken cancellationToken = default)
        {
            if (++Calls == targetCall)
            {
                Require(Armed && buffer.Length == targetBytes && buffer.Span[..4].SequenceEqual("CBLK"u8),
                    "Unexpected CBLK or premature flush");
                byte[] snapshot = buffer.ToArray();
                BlockEntered.TrySetResult();
                await Resume.Task.WaitAsync(Timeout, CancellationToken.None);
                Require(snapshot.AsSpan().SequenceEqual(buffer.Span), "Buffer changed while borrowed");
                Checked = true;
                cancellationToken.ThrowIfCancellationRequested();
                if (action == WriteAction.Fail)
                {
                    throw Failure;
                }
            }

            await base.WriteAsync(buffer, cancellationToken);
        }
    }
}
