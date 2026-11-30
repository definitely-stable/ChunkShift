using ChunkShift.Repository;

// Lab-only lexical session. Trusted exclusive stable namespace is a
// precondition, not a lock or a security boundary. No reopen/resume API.
internal sealed class PrivateLedgerSession
{
    internal const int FrameBytes = 192;
    internal const int MaximumBytes = 4096 * FrameBytes;
    private readonly string _parent;
    private readonly string _path;
    private readonly Action<string>? _checkpoint;
    private byte[] _prefix = [];
    private NativeFilesystemObservation? _identity;
    private bool _started;
    private bool _stopped;

    internal PrivateLedgerSession(string parent, Action<string>? checkpoint = null)
    {
        _parent = NativeDirectoryBarrier.ValidatePath(parent);
        _path = Path.Combine(_parent, "intent.lab");
        _checkpoint = checkpoint;
    }

    internal string State { get; private set; } = "New";
    internal string LastAttempted { get; private set; } = "None";
    internal string LastCompleted { get; private set; } = "None";
    internal bool OwnershipConfirmed { get; private set; }
    internal bool WriterClosed { get; private set; }
    internal bool ReaderClosed { get; private set; }
    internal bool ParentClosed { get; private set; }
    internal int ObservedBytes => _prefix.Length;

    internal void Create(CancellationToken token = default)
    {
        if (_started || _stopped)
        {
            throw new InvalidOperationException("Ledger session cannot be reused.");
        }

        _started = true;
        Execute(true, [], token);
    }

    internal void Append(ReadOnlySpan<byte> frame, CancellationToken token = default)
    {
        if (!_started || _stopped || State != "Observed")
        {
            throw new InvalidOperationException("Ledger session is not live.");
        }

        // Copy caller bytes only after bounding the extent. No semantic
        // acknowledgement: Python framing oracle independently validates input.
        if (frame.Length != FrameBytes || _prefix.Length > MaximumBytes - FrameBytes)
        {
            _stopped = true;
            State = "ReconciliationRequired";
            LastAttempted = LastCompleted = "None";
            WriterClosed = ReaderClosed = ParentClosed = false;
            throw new ArgumentException("Invalid bounded append.", nameof(frame));
        }

        Execute(false, frame.ToArray(), token);
    }

    private void Execute(bool create, byte[] frame, CancellationToken token)
    {
        _stopped = true; // Only the complete success path clears this flag.
        State = "Running";
        LastAttempted = LastCompleted = "None";
        WriterClosed = ReaderClosed = ParentClosed = false;
        var parent = new ExperimentalParentPreparation(null);
        FileStream? writer = null;
        FileStream? reader = null;
        try
        {
            token.ThrowIfCancellationRequested();
            if (!OperatingSystem.IsLinux() || !NativeDirectoryBarrier.IsSupportedPlatform)
            {
                throw new PlatformNotSupportedException("Linux lab only.");
            }

            Begin("OpenParent", token);
            parent.Open(_parent, token);
            Complete("OpenParent");
            Begin(create ? "CreateExclusive" : "OpenExisting", token);
            writer = new FileStream(_path, create ? FileMode.CreateNew : FileMode.Open,
                FileAccess.ReadWrite, FileShare.None, 1, FileOptions.None);
            if (create)
            {
                OwnershipConfirmed = true;
            }

            NativeFilesystemObservation observed = parent.ObserveChild(writer.SafeFileHandle);
            if (observed.FilesystemType != "ext4" || (!create && observed != _identity))
            {
                throw new InvalidDataException("Unexpected filesystem or ledger identity.");
            }

            Complete(create ? "CreateExclusive" : "OpenExisting");
            Begin("VerifyPrefix", token);
            Verify(writer, _prefix);
            Complete("VerifyPrefix");

            byte[] expected = new byte[_prefix.Length + frame.Length];
            _prefix.CopyTo(expected, 0);
            frame.CopyTo(expected, _prefix.Length);
            if (!create)
            {
                Begin("AppendFrame", token);
                writer.Position = _prefix.Length;
                writer.Write(frame);
                Complete("AppendFrame");
            }

            Begin("FlushFile", token);
            writer.Flush(flushToDisk: true);
            if (observed != parent.ObserveChild(writer.SafeFileHandle))
            {
                throw new InvalidDataException("Writer identity changed.");
            }

            Complete("FlushFile");
            Begin("CloseWriter", token);
            Close(ref writer);
            WriterClosed = true;
            Complete("CloseWriter");
            Begin("VerifyClosedObject", token);
            reader = new FileStream(_path, FileMode.Open, FileAccess.Read,
                FileShare.Read, 1, FileOptions.None);
            if (observed != parent.ObserveChild(reader.SafeFileHandle))
            {
                throw new InvalidDataException("Readback identity changed.");
            }

            Verify(reader, expected);
            if (observed != parent.ObserveChild(reader.SafeFileHandle))
            {
                throw new InvalidDataException("Readback identity changed during verification.");
            }

            Close(ref reader);
            ReaderClosed = true;
            Complete("VerifyClosedObject");
            Begin(create ? "FlushParentDirectory" : "CloseParent", token);
            if (create)
            {
                parent.FlushAndClose(token);
            }
            else
            {
                parent.CloseIfNeeded();
            }

            ParentClosed = parent.CloseConfirmed;
            Complete(create ? "FlushParentDirectory" : "CloseParent");
            token.ThrowIfCancellationRequested();
            _identity = observed;
            _prefix = expected;
            State = "Observed";
            _stopped = false;
        }
        catch (Exception primary)
        {
            State = OwnershipConfirmed || LastAttempted == "CreateExclusive"
                ? "ReconciliationRequired" : "RejectedBeforeCreate";
            List<Exception> failures = [primary];
            try
            {
                if (writer is not null)
                {
                    Close(ref writer);
                    WriterClosed = true;
                }
            }
            catch (Exception cleanup)
            {
                failures.Add(cleanup);
            }

            try
            {
                if (reader is not null)
                {
                    Close(ref reader);
                    ReaderClosed = true;
                }
            }
            catch (Exception cleanup)
            {
                failures.Add(cleanup);
            }

            try
            {
                parent.CloseIfNeeded();
            }
            catch (Exception cleanup)
            {
                failures.Add(cleanup);
            }

            ParentClosed = parent.CloseConfirmed;
            if (failures.Count != 1)
            {
                throw new AggregateException("Ledger operation and cleanup failed.", failures);
            }

            throw;
        }
    }

    private static void Verify(FileStream file, byte[] expected)
    {
        if (file.Length != expected.Length)
        {
            throw new InvalidDataException("Ledger extent mismatch.");
        }

        file.Position = 0;
        Span<byte> buffer = stackalloc byte[4096];
        int offset = 0;
        while (offset < expected.Length)
        {
            int length = Math.Min(buffer.Length, expected.Length - offset);
            file.ReadExactly(buffer[..length]);
            if (!buffer[..length].SequenceEqual(expected.AsSpan(offset, length)))
            {
                throw new InvalidDataException("Ledger prefix or readback mismatch.");
            }

            offset += length;
        }

        if (file.ReadByte() != -1 || file.Length != expected.Length)
        {
            throw new InvalidDataException("Ledger EOF mismatch.");
        }
    }

    private static void Close(ref FileStream? file)
    {
        // Never retry a close whose outcome is unknown. Managed Dispose
        // returning is not by itself a native close syscall witness.
        FileStream owned = file ?? throw new InvalidOperationException("No owned stream.");
        file = null;
        owned.Dispose();
    }

    private void Begin(string stage, CancellationToken token)
    {
        token.ThrowIfCancellationRequested();
        LastAttempted = stage;
    }

    private void Complete(string stage)
    {
        _checkpoint?.Invoke(stage);
        LastCompleted = stage;
    }
}
