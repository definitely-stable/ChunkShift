using System.Security.Cryptography;
using System.Text.Json;

internal static class AnchorLedgerWorker
{
    internal static void Run(string source, string parent)
    {
        const int frame = PrivateLedgerSession.FrameBytes;
        byte[] bytes = new byte[2 * frame];
        using (var stream = File.OpenRead(source))
        {
            Require(stream.Length == bytes.Length, "Fixture extent.");
            stream.ReadExactly(bytes);
            Require(stream.ReadByte() == -1, "Fixture EOF.");
        }

        // Serialized commands from the owning lab controller. This worker
        // does not independently acquire or certify the controller's lease.
        var session = new PrivateLedgerSession(parent);
        int next = 0;
        while (true)
        {
            string? command = Console.ReadLine();
            if (command == "quit")
            {
                return;
            }

            Require(next <= 2 && command == (next == 0 ? "create" : $"append-{next}"),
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

    private static void Require(bool condition, string message)
    {
        if (!condition)
        {
            throw new InvalidDataException(message);
        }
    }
}
