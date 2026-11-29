using System.Text.Json;
using ChunkShift.Repository;

internal static class IntegratedDirectoryEioProbe
{
    private const string Name = "0123456789abcdef0123456789abcdef.prepare";
    private static readonly RawPackReadLimits Limits = new(1024 * 1024, 8, 544, 512 * 1024);

    internal static async Task RunAsync(string pinned, string parent, string mode)
    {
        Require(OperatingSystem.IsLinux() && NativeDirectoryBarrier.IsSupportedPlatform, "Unsupported ABI.");
        Require(new FileInfo(pinned).Length == 65850, "Unexpected fixture extent.");
        bool fault = mode switch
        {
            "fault" => true,
            "control" => false,
            _ => throw new ArgumentException("Unknown mode.", nameof(mode)),
        };
        using var source = new MemoryStream(File.ReadAllBytes(pinned), writable: false);
        RawPackDescriptor descriptor = (await RawPackReader.VerifyAsync(source, Limits).ConfigureAwait(false)).Descriptor;
        source.Position = 0;
        int checkpoints = 0;
        bool markerCreated = false;
        bool barrierCompleted = false;
        ExperimentalFilePreparation? attempt = null;
        attempt = new ExperimentalFilePreparation(new FilePreparationHooks
        {
            Checkpoint = (stage, after) =>
            {
                if (stage != PersistencePreparationStage.FlushParentDirectory)
                {
                    return;
                }

                if (after)
                {
                    barrierCompleted = true;
                    return;
                }

                var current = attempt ?? throw new InvalidOperationException("Missing attempt.");
                Require(++checkpoints == 1 && current.LastCompleted == PersistencePreparationStage.VerifyClosedObject &&
                    current.OwnershipConfirmed && current.WriterCloseConfirmed && current.ReaderCloseConfirmed &&
                    current.ParentOwnershipConfirmed && !current.ParentCloseAttempted &&
                    source.Position == descriptor.PhysicalBytes, "Invalid directory checkpoint.");
                Console.WriteLine(JsonSerializer.Serialize(new
                {
                    kind = "directory-checkpoint", pid = Environment.ProcessId, path = current.CandidatePath,
                    state = current.State.ToString(), attempted = current.LastAttempted.ToString(),
                    completed = current.LastCompleted.ToString(), owned = current.OwnershipConfirmed,
                    writer_closed = current.WriterCloseConfirmed, reader_closed = current.ReaderCloseConfirmed,
                    parent_owned = current.ParentOwnershipConfirmed, parent_close_attempted = current.ParentCloseAttempted,
                    parent_closed = current.ParentCloseConfirmed, source_position = source.Position,
                    pack_sha256 = descriptor.PackDigest.Value.ToHexLower(),
                }));
                Console.Out.Flush();
                Require(Console.ReadLine() == "continue", "Controller did not authorize directory barrier.");
                // Normal mapper suspension commits prior transactions. Introduce a
                // new lab-only metadata mutation after resume; never replace the
                // real parent operations or alter the Pack bytes.
                using (var marker = new FileStream(Path.Combine(parent, "barrier-entry"),
                    FileMode.CreateNew, FileAccess.Write, FileShare.None))
                {
                }

                markerCreated = true;
            },
        });

        NativeDirectoryBarrierException? failure = null;
        try
        {
            await attempt.PreparePackWithDirectoryBarrierAsync(parent, Name, source, descriptor, Limits)
                .ConfigureAwait(false);
        }
        catch (NativeDirectoryBarrierException error) when (fault && error is
            { Operation: "fsync", ErrorDomain: "errno", NativeError: 5 })
        {
            failure = error;
        }

        Require(checkpoints == 1 && markerCreated && barrierCompleted == !fault &&
            (failure is not null) == fault &&
            attempt.State == (fault ? ExperimentalFilePreparationState.ReconciliationRequired :
                ExperimentalFilePreparationState.ExperimentalPackPrepared) &&
            attempt.LastAttempted == PersistencePreparationStage.FlushParentDirectory &&
            attempt.LastCompleted == (fault ? PersistencePreparationStage.VerifyClosedObject :
                PersistencePreparationStage.FlushParentDirectory) &&
            attempt.OwnershipConfirmed && attempt.WriterCloseConfirmed && attempt.ReaderCloseConfirmed &&
            attempt.ParentOwnershipConfirmed && attempt.ParentCloseAttempted && attempt.ParentCloseConfirmed &&
            source.CanRead && source.Position == descriptor.PhysicalBytes, "Directory barrier lifecycle differs.");
        Console.WriteLine(JsonSerializer.Serialize(new
        {
            kind = "integrated-directory-eio", mode, state = attempt.State.ToString(),
            attempted = attempt.LastAttempted.ToString(), completed = attempt.LastCompleted.ToString(),
            owned = attempt.OwnershipConfirmed, writer_closed = attempt.WriterCloseConfirmed,
            reader_closed = attempt.ReaderCloseConfirmed, parent_owned = attempt.ParentOwnershipConfirmed,
            parent_close_attempted = attempt.ParentCloseAttempted, parent_closed = attempt.ParentCloseConfirmed,
            marker_created = markerCreated, barrier_completed = barrierCompleted,
            source_open = source.CanRead, source_position = source.Position,
            pack_sha256 = descriptor.PackDigest.Value.ToHexLower(), operation = failure?.Operation,
            domain = failure?.ErrorDomain, errno = failure?.NativeError ?? 0,
        }));
    }

    private static void Require(bool condition, string message)
    {
        if (!condition)
        {
            throw new InvalidDataException(message);
        }
    }
}
