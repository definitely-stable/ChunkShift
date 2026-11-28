using System.Text.Json;
using ChunkShift.Repository;

internal static class DirectoryEioProbe
{
    internal static void Run(string directory, string mode)
    {
        if (!OperatingSystem.IsLinux() || !NativeDirectoryBarrier.IsSupportedPlatform)
        {
            throw new PlatformNotSupportedException("Directory EIO probe requires Linux x64/ARM64.");
        }

        bool fault = mode switch
        {
            "control" => false,
            "fault" => true,
            _ => throw new ArgumentException("Unknown directory probe mode.", nameof(mode)),
        };
        string entry = Path.Combine(directory, fault ? "fault-entry" : "control-entry");
        // This mutation must succeed before the real directory fsync.
        // No file flush: isolate directory metadata/journal synchronization.
        using (var file = new FileStream(entry, FileMode.CreateNew, FileAccess.Write, FileShare.None))
        {
        }

        var barrier = new NativeDirectoryBarrier();
        NativeDirectoryBarrierException? failure = null;
        try
        {
            barrier.Execute(directory);
        }
        catch (NativeDirectoryBarrierException error)
        {
            failure = error;
        }

        bool expectedResult = fault
            ? failure is { Operation: "fsync", ErrorDomain: "errno", NativeError: 5 } &&
                barrier.State == DirectoryBarrierState.FailedAfterOpenAttempt &&
                barrier.LastAttempted == DirectoryBarrierStage.Flush &&
                barrier.LastCompleted == DirectoryBarrierStage.ValidateDirectory
            : failure is null && barrier.State == DirectoryBarrierState.BarrierObserved &&
                barrier.LastAttempted == DirectoryBarrierStage.Close &&
                barrier.LastCompleted == DirectoryBarrierStage.Close;
        if (!expectedResult)
        {
            throw new InvalidDataException("Unexpected directory barrier result.", failure);
        }
        Require(barrier.OwnershipConfirmed && barrier.CloseAttempted && barrier.CloseConfirmed,
            "Native directory handle cleanup not confirmed.");

        Console.WriteLine(JsonSerializer.Serialize(new
        {
            kind = "native-directory-eio", mode, entry_created = true,
            state = barrier.State.ToString(), attempted = barrier.LastAttempted.ToString(),
            completed = barrier.LastCompleted.ToString(), owned = barrier.OwnershipConfirmed,
            close_attempted = barrier.CloseAttempted, closed = barrier.CloseConfirmed,
            operation = failure?.Operation, domain = failure?.ErrorDomain,
            errno = failure?.NativeError ?? 0,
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
