using System.Security.Cryptography;
using System.Text.Json;

internal static class PrivateLedgerProbe
{
    internal static void Run(string source, string parent, string mode)
    {
        const int frame = PrivateLedgerSession.FrameBytes;
        byte[] input = new byte[2 * frame];
        using (var stream = File.OpenRead(source))
        {
            Require(stream.Length == input.Length, "Fixture extent.");
            stream.ReadExactly(input);
            Require(stream.ReadByte() == -1, "Fixture EOF.");
        }

        string path = Path.Combine(parent, "intent.lab");
        bool armed = false;
        var injected = new IOException("Lab-only after-append checkpoint.");
        var session = new PrivateLedgerSession(parent, stage =>
        {
            if (armed && stage == "AppendFrame")
            {
                throw injected;
            }
        });
        if (mode == "collision")
        {
            File.WriteAllBytes(path, [17, 18, 19]);
            Expect<IOException>(() => session.Create());
            Require(!session.OwnershipConfirmed && session.State == "ReconciliationRequired" &&
                session.LastAttempted == "CreateExclusive" && File.ReadAllBytes(path).AsSpan().SequenceEqual(new byte[] { 17, 18, 19 }),
                "Collision changed the winner.");
        }
        else
        {
            session.Create();
            RequireObserved(session, 0);
            session.Append(input.AsSpan(0, frame));
            RequireObserved(session, frame);
            switch (mode)
            {
                case "success":
                    session.Append(input.AsSpan(frame));
                    RequireObserved(session, 2 * frame);
                    break;
                case "prefix":
                    byte[] changed = input[..frame];
                    changed[0] ^= 1;
                    File.WriteAllBytes(path, changed);
                    Expect<InvalidDataException>(() => session.Append(input.AsSpan(frame)));
                    Require(session.LastAttempted == "VerifyPrefix" && File.ReadAllBytes(path).AsSpan().SequenceEqual(changed),
                        "Bad prefix modified.");
                    break;
                case "replacement":
                    // Keep the original inode alive, not a claim about ABA.
                    File.Move(path, path + ".original");
                    File.WriteAllBytes(path, input[..frame]);
                    Expect<InvalidDataException>(() => session.Append(input.AsSpan(frame)));
                    Require(session.LastAttempted == "OpenExisting" &&
                        File.ReadAllBytes(path).AsSpan().SequenceEqual(input.AsSpan(0, frame)) &&
                        File.ReadAllBytes(path + ".original").AsSpan().SequenceEqual(input.AsSpan(0, frame)),
                        "Replacement modified.");
                    break;
                case "after-write":
                    armed = true;
                    Require(ReferenceEquals(Expect<IOException>(() => session.Append(input.AsSpan(frame))), injected),
                        "Original failure lost.");
                    Require(session.LastAttempted == "AppendFrame" && session.LastCompleted == "VerifyPrefix" &&
                        File.ReadAllBytes(path).AsSpan().SequenceEqual(input), "Unexpected after-write evidence.");
                    break;
                case "cancel":
                    using (var cts = new CancellationTokenSource())
                    {
                        cts.Cancel();
                        var error = Expect<OperationCanceledException>(() => session.Append(input.AsSpan(frame), cts.Token));
                        Require(error.CancellationToken == cts.Token && session.LastAttempted == "None" &&
                            File.ReadAllBytes(path).AsSpan().SequenceEqual(input.AsSpan(0, frame)), "Cancellation changed ledger.");
                    }

                    break;
                case "invalid-frame":
                    Expect<ArgumentException>(() => session.Append(input.AsSpan(frame, frame - 1)));
                    Require(session.LastAttempted == "None" && session.LastCompleted == "None" &&
                        !session.WriterClosed && !session.ReaderClosed && !session.ParentClosed &&
                        File.ReadAllBytes(path).AsSpan().SequenceEqual(input.AsSpan(0, frame)), "Invalid frame changed ledger or markers.");
                    break;
                default:
                    throw new ArgumentException("Unknown ledger probe mode.", nameof(mode));
            }
        }

        if (mode != "success")
        {
            Require(session.State == "ReconciliationRequired", "Failure did not stop session.");
            Expect<InvalidOperationException>(() => session.Append(input.AsSpan(frame)));
            Expect<InvalidOperationException>(() => session.Create());
        }

        // Success reports bytes already checked by the session's independent
        // readback. The controller reads the actual file after process exit.
        byte[] bytes = mode == "success" ? input : File.ReadAllBytes(path);
        Console.WriteLine(JsonSerializer.Serialize(new
        {
            mode, state = session.State, attempted = session.LastAttempted, completed = session.LastCompleted,
            owned = session.OwnershipConfirmed, writer_closed = session.WriterClosed,
            reader_closed = session.ReaderClosed, parent_closed = session.ParentClosed,
            observed_bytes = session.ObservedBytes, bytes = bytes.Length,
            sha256 = Convert.ToHexStringLower(SHA256.HashData(bytes)),
        }));
    }

    private static void RequireObserved(PrivateLedgerSession s, int bytes)
    {
        Require(s.State == "Observed" && s.OwnershipConfirmed && s.WriterClosed && s.ReaderClosed &&
            s.ParentClosed && s.ObservedBytes == bytes, "Incomplete ledger observation.");
    }

    private static T Expect<T>(Action action) where T : Exception
    {
        try
        {
            action();
        }
        catch (T error)
        {
            return error;
        }

        throw new InvalidOperationException("Expected exception was not thrown.");
    }

    private static void Require(bool condition, string message)
    {
        if (!condition)
        {
            throw new InvalidDataException(message);
        }
    }
}
