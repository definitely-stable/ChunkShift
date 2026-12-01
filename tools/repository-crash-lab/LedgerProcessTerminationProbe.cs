using System.Security.Cryptography;
using System.Text.Json;

internal static class LedgerProcessTerminationProbe
{
    internal static void Run(string source, string parent, string boundary)
    {
        const int frame = PrivateLedgerSession.FrameBytes;
        byte[] bytes = new byte[2 * frame];
        using (var stream = File.OpenRead(source))
        {
            Require(stream.Length == bytes.Length, "Fixture extent.");
            stream.ReadExactly(bytes);
            Require(stream.ReadByte() == -1, "Fixture EOF.");
        }

        string operation = "create";
        PrivateLedgerSession? session = null;
        void Emit(string stage, bool park)
        {
            var s = session ?? throw new InvalidOperationException("Missing session.");
            Console.WriteLine(JsonSerializer.Serialize(new
            {
                kind = park ? "ledger-crash-checkpoint" : "ledger-crash-control",
                pid = Environment.ProcessId, path = Path.Combine(parent, "intent.lab"),
                operation, stage, boundary = operation + "-" + stage,
                state = s.State, attempted = s.LastAttempted, completed = s.LastCompleted,
                owned = s.OwnershipConfirmed, observed_bytes = s.ObservedBytes,
                writer_closed = s.WriterClosed, reader_closed = s.ReaderClosed,
                parent_closed = s.ParentClosed,
                fixture_sha256 = Convert.ToHexStringLower(SHA256.HashData(bytes)),
            }));
            Console.Out.Flush();
            if (park)
            {
                // Controller must terminate this process; never release or
                // simulate cooperative cancellation at a crash boundary.
                using var gate = new ManualResetEventSlim(false);
                gate.Wait();
                throw new InvalidOperationException("Unexpected checkpoint continuation.");
            }
        }

        void Checkpoint(string stage)
        {
            if (boundary == operation + "-" + stage)
            {
                Emit(stage, true);
            }
        }

        void Observed(int length)
        {
            var s = session ?? throw new InvalidOperationException("Missing session.");
            Require(s.State == "Observed" && s.ObservedBytes == length &&
                s.OwnershipConfirmed && s.WriterClosed && s.ReaderClosed && s.ParentClosed,
                "Incomplete physical observation.");
            Checkpoint("Observed");
        }

        session = new PrivateLedgerSession(parent, Checkpoint);
        session.Create();
        Observed(0);
        operation = "intent";
        session.Append(bytes.AsSpan(0, frame));
        Observed(frame);
        operation = "prepared";
        session.Append(bytes.AsSpan(frame));
        Observed(bytes.Length);
        Require(boundary == "control", "Requested checkpoint was not reached.");
        Emit("Observed", false);
    }

    private static void Require(bool condition, string message)
    {
        if (!condition)
        {
            throw new InvalidDataException(message);
        }
    }
}
