using Microsoft.Win32.SafeHandles;

namespace ChunkShift.Repository;

internal readonly record struct RestoreSummary(long OutputBytes, long Windows, long Occurrences,
    long WindowKeys, long InputHits, long Packs, long Ranges, long Fetched, long Authenticated,
    long Rejections, int MaximumWindowBytes)
{
    // Per-window clocks exclude metadata admission and the final file check.
    internal TimeSpan FirstVerified { get; init; }
    internal TimeSpan LongestWaitForKey { get; init; }
}

// One pinned manifest session, one bounded window in flight. A stream can
// expose an already verified prefix. File assembly targets private staging.
internal static class ManifestRestore
{
    internal static Task<RestoreSummary> ToStreamAsync(ManifestWindows manifest, VerifiedRangeReader reader,
        long start, long length, Stream output, RestoreInputs? inputs = null, Action<RangeResult>? observe = null,
        CancellationToken ct = default)
    {
        ArgumentNullException.ThrowIfNull(output);
        if (!output.CanWrite) throw new ArgumentException("Expected a writable stream.", nameof(output));
        return RestoreAsync(manifest, reader, start, length, output, null, inputs, observe, ct);
    }

    // Install only when the entire interval, including the final CSM
    // verification, has completed. Never replace an existing seed or target.
    internal static async Task<RestoreSummary> ToNewFileAsync(ManifestWindows manifest, VerifiedRangeReader reader,
        long start, long length, string destination, RestoreInputs? inputs = null, Action<RangeResult>? observe = null,
        CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        string path = Path.GetFullPath(destination);
        string parent = Path.GetDirectoryName(path) ??
            throw new ArgumentException("Expected a file destination.", nameof(destination));
        string temporary = Path.Combine(parent, $"restore-{Guid.NewGuid():N}.tmp");
        bool owned = false;
        try
        {
            RestoreSummary result;
            using (var file = new FileStream(temporary, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None, 1,
                FileOptions.Asynchronous | FileOptions.RandomAccess))
            {
                owned = true;
                var handle = file.SafeFileHandle;
                result = await RestoreAsync(manifest, reader, start, length, null, handle, inputs, observe, ct)
                    .ConfigureAwait(false);
                if (RandomAccess.GetLength(handle) != length)
                    throw new InvalidDataException("Incorrect restored extent.");
                LocalObjectFile.Flush(file);
                if (start == 0 && length == manifest.Manifest.ContentLength)
                {
                    file.Position = 0;
                    await manifest.VerifyCompleteAsync(file, ct).ConfigureAwait(false);
                }
            }
            ct.ThrowIfCancellationRequested();
            if (!LocalObjectFile.Install(temporary, path))
                throw new IOException("Restore destination exists.");
            owned = false;
            return result;
        }
        finally
        {
            if (owned) File.Delete(temporary);
        }
    }

    private static async Task<RestoreSummary> RestoreAsync(ManifestWindows manifest, VerifiedRangeReader reader,
        long start, long length, Stream? output, SafeFileHandle? staging, RestoreInputs? inputs,
        Action<RangeResult>? observe, CancellationToken ct)
    {
        ArgumentNullException.ThrowIfNull(manifest);
        ArgumentNullException.ThrowIfNull(reader);
        if (reader.Generation != manifest.Head.Id.Value)
            throw new InvalidDataException("Manifest and range resolver have different generations.");
        RestoreSummary summary = default;
        await manifest.ReadAsync(start, length, WriteAsync, ct).ConfigureAwait(false);
        ct.ThrowIfCancellationRequested();
        if (summary.OutputBytes != length)
            throw new InvalidDataException("Incomplete reconstruction.");
        return summary;

        async ValueTask WriteAsync(ManifestWindow window, CancellationToken token)
        {
            if (window.Head != manifest.Head || window.OutputOffset != summary.OutputBytes)
                throw new InvalidDataException("Inconsistent reconstruction window.");
            var result = output != null
                ? await reader.RestoreAsync(window.Slices, output, inputs, token).ConfigureAwait(false)
                : await reader.RestoreAtAsync(window.Slices, staging!, window.OutputOffset, inputs, token)
                    .ConfigureAwait(false);
            checked
            {
                summary = new(summary.OutputBytes + result.OutputBytes, summary.Windows + 1,
                    summary.Occurrences + window.Slices.Length, summary.WindowKeys + result.UniqueFrames,
                    summary.InputHits + result.InputFrames, summary.Packs + result.Packs,
                    summary.Ranges + result.Ranges, summary.Fetched + result.TransferBytes,
                    summary.Authenticated + result.AuthenticatedBytes,
                    summary.Rejections + result.RejectedPacks.Length,
                    Math.Max(summary.MaximumWindowBytes, result.OutputBytes))
                {
                    FirstVerified = summary.Windows == 0 ? result.FirstVerified : summary.FirstVerified,
                    LongestWaitForKey = result.LongestWaitForKey > summary.LongestWaitForKey
                        ? result.LongestWaitForKey : summary.LongestWaitForKey
                };
            }
            observe?.Invoke(result);
        }
    }
}
