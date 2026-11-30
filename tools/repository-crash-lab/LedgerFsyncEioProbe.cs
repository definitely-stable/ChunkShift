using System.Security.Cryptography;
using System.Text.Json;

internal static class LedgerFsyncEioProbe
{
    internal static void Run(string source, string parent, string mode)
    {
        Require(mode is "control" or "fault", "Unknown mode.");
        const int frame = PrivateLedgerSession.FrameBytes;
        byte[] bytes = new byte[2 * frame];
        using (var stream = File.OpenRead(source))
        {
            Require(stream.Length == bytes.Length, "Fixture extent.");
            stream.ReadExactly(bytes);
            Require(stream.ReadByte() == -1, "Fixture EOF.");
        }

        bool armed = false;
        int parked = 0;
        bool later = false;
        PrivateLedgerSession? session = null;
        session = new PrivateLedgerSession(parent, stage =>
        {
            if (!armed)
            {
                return;
            }

            if (stage is "FlushFile" or "CloseWriter" or "VerifyClosedObject" or "CloseParent")
            {
                later = true;
            }

            if (stage != "VerifyPrefix")
            {
                return;
            }

            var s = session ?? throw new InvalidOperationException("Missing session.");
            Require(++parked == 1 && s.State == "Running" && s.LastAttempted == "VerifyPrefix" &&
                s.LastCompleted == "OpenExisting" && s.OwnershipConfirmed && s.ObservedBytes == frame &&
                !s.WriterClosed && !s.ReaderClosed && !s.ParentClosed, "Checkpoint lifecycle differs.");
            Console.WriteLine(JsonSerializer.Serialize(new
            {
                kind = "ledger-fsync-checkpoint", pid = Environment.ProcessId,
                path = Path.Combine(parent, "intent.lab"), state = s.State,
                attempted = s.LastAttempted, completed = s.LastCompleted,
                owned = s.OwnershipConfirmed, observed_bytes = s.ObservedBytes,
                prefix_sha256 = Convert.ToHexStringLower(SHA256.HashData(bytes.AsSpan(0, frame))),
            }));
            Console.Out.Flush();
            Require(Console.ReadLine() == "continue", "Controller did not release checkpoint.");
        });

        session.Create();
        session.Append(bytes.AsSpan(0, frame));
        Require(session.State == "Observed" && session.ObservedBytes == frame &&
            session.OwnershipConfirmed && session.WriterClosed && session.ReaderClosed &&
            session.ParentClosed, "First append not acknowledged.");
        armed = true;
        IOException? failure = null;
        try
        {
            session.Append(bytes.AsSpan(frame));
        }
        catch (IOException error) when (mode == "fault" && error.HResult == 5)
        {
            failure = error;
        }

        Require(parked == 1, "Missing checkpoint.");
        if (mode == "fault")
        {
            Require(failure is not null && !later && session.State == "ReconciliationRequired" &&
                session.LastAttempted == "FlushFile" && session.LastCompleted == "AppendFrame" &&
                session.ObservedBytes == frame && session.OwnershipConfirmed &&
                session.WriterClosed && !session.ReaderClosed && session.ParentClosed,
                "Native flush failure lifecycle differs.");
            Reject(() => session.Append(bytes.AsSpan(frame)));
            Reject(() => session.Create());
        }
        else
        {
            Require(failure is null && later && session.State == "Observed" &&
                session.LastAttempted == "CloseParent" && session.LastCompleted == "CloseParent" &&
                session.ObservedBytes == bytes.Length && session.OwnershipConfirmed &&
                session.WriterClosed && session.ReaderClosed && session.ParentClosed,
                "Positive lifecycle differs.");
        }

        // Do not open the faulted ledger again or infer trust from cached bytes.
        Console.WriteLine(JsonSerializer.Serialize(new
        {
            kind = "ledger-fsync-result", mode, state = session.State,
            attempted = session.LastAttempted, completed = session.LastCompleted,
            owned = session.OwnershipConfirmed, observed_bytes = session.ObservedBytes,
            writer_closed = session.WriterClosed, reader_closed = session.ReaderClosed,
            parent_closed = session.ParentClosed, later_stage_completed = later,
            hresult = failure?.HResult, type = failure?.GetType().Name,
            reuse_rejected = mode == "fault",
        }));
    }

    private static void Reject(Action action)
    {
        try
        {
            action();
        }
        catch (InvalidOperationException)
        {
            return;
        }

        throw new InvalidOperationException("Poisoned session unexpectedly reusable.");
    }

    private static void Require(bool condition, string message)
    {
        if (!condition)
        {
            throw new InvalidDataException(message);
        }
    }
}
