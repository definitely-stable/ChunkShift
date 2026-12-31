using System.Globalization;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Indexes.Experimental;

namespace ChunkShift.Repository.PackLab;

internal static partial class V1Segments
{
    // One origin, one generation, one fixed arena and one transport per worker.
    // Re-open the GIX images on every call, even on a directory hit.
    private static async Task<object> SessionAsync(string[] args, CatalogId id, SectionId pin, int parallel)
    {
        string mode = args[3], sockets = args[7], profile = args[8];
        int cap = int.Parse(args[6], CultureInfo.InvariantCulture);
        Check(mode == "joined" ? cap is 4 or 8 : cap == 1, "Invalid matched range cap.");
        Check(sockets is "fresh" or "pool", "Invalid connection policy.");
        var input = LoadRangeInput(args[9]);
        bool paired = profile is "first" or "reverse";
        Check(paired || profile is "pinned" or "control" or "cancel-body" or "cancel-backoff" or "change-catalog"
            or "change-section", "Invalid session profile.");
        var budget = new V1HttpReader.SessionBudget(cap);
        using var http = new V1HttpTransport(args[1], parallel, sockets == "pool");
        var reader = new V1HttpReader(http, parallel, mode, budget);
        // The bandwidth trial interleaves separate workers after one warmup each.
        var samples = new HttpSample[paired ? 7 : profile == "pinned" ? 2 : 3];
        for (int phase = 0; phase < samples.Length; ++phase)
        {
            // Pair open/hit, hit/open, open/hit, or the reverse. Phase zero
            // always warms every required lane and installs the pinned GIC.
            bool reuse = phase != 0 && (!paired || (phase is 2 or 3 or 6) != (profile == "reverse"));
            http.BeginPhase(phase);
            string probe = phase == 1 ? profile : "once";
            samples[phase] = await ReadBatchAsync(http, reader,
                probe == "change-catalog" ? default : id, probe == "change-section" ? default : pin,
                input, reuse, probe);
            Check(samples[phase].Peak <= parallel, "Too many active HTTP transfers.");
            if (phase == 0)
            {
                GC.Collect();
                GC.WaitForPendingFinalizers();
            }
        }
        return new
        {
            repositorySha256 = RepositoryDigest(), catalog = args[2], mode, pin = args[4], parallel, sockets,
            profile, input.Keys, count = input.Queries.Length, rangeBytes = budget.RangeBytes,
            arenaBytes = budget.Arena.Length, budget.Policy.MaxViewBytes, http.Connections, samples
        };
    }
}
