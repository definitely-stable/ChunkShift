using System.Globalization;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

/// <summary>Private probe. All sources are explicit, no directory discovery or automatic repair.</summary>
internal static class V1RepositoryCommands
{
    internal static async Task<int> ExecuteAsync(string[] args, JsonSerializerOptions json)
    {
        RepositoryHead? accepted = null;
        try
        {
            var result = await ExecuteCoreAsync(args, head => accepted = head).ConfigureAwait(false);
            Console.WriteLine(JsonSerializer.Serialize(result, json));
            return 0;
        }
        catch (PublicationConflictException e)
        {
            Console.Error.WriteLine(e.Message);
            return 3;
        }
        catch (PublicationUnknownException e)
        {
            Console.Error.WriteLine($"{e.Message} Candidate {e.Candidate.Id.Value.ToHexLower()}");
            return 4;
        }
        catch (Exception e) when (e is IOException or InvalidDataException or ArgumentException or
            UnauthorizedAccessException or NotSupportedException or IndexLimitException or PackLimitException)
        {
            if (accepted is { } head)
            {
                Console.Error.WriteLine($"Report failed after acceptance. Reconcile {head.Id.Value.ToHexLower()}. {e.Message}");
                return 4;
            }
            Console.Error.WriteLine($"{args[0]}: {e.Message}");
            return 1;
        }
    }

    private static async Task<object> ExecuteCoreAsync(string[] args, Action<RepositoryHead> accepted)
    {
        if (args is not [_, var root, var name, var pin, ..] ||
            (args[0] is "repo-check" or "repo-reconcile" ? args.Length != 4 :
                args.Length < 6 || args[0] != "repo-publish" && args.Length != 6))
            throw new ArgumentException("Invalid repository command.");
        CatalogGeneration.CheckName(name);
        string cut = args.Length == 4 ? "none" : args[5];
        if (cut is not ("none" or "fail-report") &&
            !Enum.GetValues<PublicationPoint>().Any(point => point <= PublicationPoint.DependenciesChecked && Label(point) == cut))
            throw new ArgumentException("Unknown cut.");
        var limits = new RepositoryLimits();
        var store = new RepositoryStore(root, limits, point =>
        {
            if (cut == Label(point)) Environment.Exit(95);
        });
        RepositoryHead? expected = pin == "-" ? null : Hash256.TryParseHexLower(pin, out var value)
            ? store.Resolve(new GenerationId(value)) : throw new ArgumentException("Invalid generation pin.");
        if (args[0] == "repo-reconcile")
        {
            var candidate = expected ?? throw new ArgumentException("Reconciliation requires an explicit candidate.");
            return new
            {
                generation = pin, candidate.Sequence,
                status = store.Reconcile(name, candidate).ToString()
            };
        }
        RepositoryReadView view;
        int rebases = 0;
        bool changed = false;
        if (args[0] == "repo-check")
        {
            view = expected is { } head ? store.Open(head) : store.Open(name);
            await view.VerifyAsync().ConfigureAwait(false);
        }
        else
        {
            if (!int.TryParse(args[4], NumberStyles.None, CultureInfo.InvariantCulture, out int attempts) ||
                attempts is < 1 or > 64)
                throw new ArgumentException("Expected 1..64 attempts.");
            PublicationResult result;
            if (args[0] == "repo-publish")
            {
                var packs = new List<PackDescriptor>();
                var manifests = new List<string>();
                foreach (string path in args.Skip(6))
                {
                    if (Path.GetExtension(path) == ".csm") manifests.Add(path);
                    else if (Path.GetExtension(path) == ".pack")
                        packs.Add(await ImportAsync(root, path, limits.Index.Pack).ConfigureAwait(false));
                    else throw new ArgumentException("Select only .pack or .csm sources.");
                }
                result = await store.PublishAsync(name, expected, packs, manifests, attempts).ConfigureAwait(false);
            }
            else
            {
                var basis = expected ?? throw new ArgumentException("Maintenance requires an explicit parent.");
                result = args[0] == "repo-compact"
                    ? await store.CompactAsync(name, basis, attempts).ConfigureAwait(false)
                    : await store.RebuildAsync(name, basis, attempts).ConfigureAwait(false);
            }
            (var current, changed, rebases) = result;
            accepted(current);
            if (cut == "fail-report") throw new IOException("Injected reporting failure.");
            view = store.Open(current);
        }
        var generation = view.Generation;
        return new
        {
            generation = generation.Head.Id.Value.ToHexLower(), generation.Head.Sequence,
            root = generation.Root.Value.ToHexLower(), catalog = generation.Catalog.Value.ToHexLower(),
            packs = view.Root.Packs.Count, manifests = view.Root.Manifests.Count, view.Root.Locations,
            changed, rebases
        };
    }

    private static string Label(PublicationPoint point) => point switch
    {
        PublicationPoint.PacksReady => "packs-ready",
        PublicationPoint.IndexReady => "index-ready",
        PublicationPoint.CandidateOpened => "candidate-opened",
        PublicationPoint.IndexAdmitted => "index-admitted",
        PublicationPoint.DependenciesChecked => "dependencies-checked",
        PublicationPoint.SegmentStaged => "gix-staged",
        PublicationPoint.SegmentInstalled => "gix-installed",
        PublicationPoint.CatalogInstalled => "gic-installed",
        PublicationPoint.ManifestInstalled => "manifest-installed",
        PublicationPoint.RootInstalled => "root-installed",
        PublicationPoint.GenerationInstalled => "generation-installed",
        PublicationPoint.RefStaged => "ref-staged",
        PublicationPoint.RefSwapped => "ref-swapped",
        PublicationPoint.RefSynced => "ref-synced",
        _ => throw new ArgumentOutOfRangeException(nameof(point))
    };

    // Normal callers pass PackIngestResult.Packs. The probe also accepts
    // external Python fixtures through the existing checked Pack v1 installer.
    private static async Task<PackDescriptor> ImportAsync(string root, string source, PackLimits limits)
    {
        using var input = File.OpenRead(source);
        var verified = await PackVerification.VerifyForRebuildAsync(input, limits, default).ConfigureAwait(false);
        var descriptor = verified.Descriptor;
        using var file = new PackFile(root);
        file.Create();
        input.Position = 0;
        byte[] buffer = new byte[64 << 10];
        for (long left = descriptor.PhysicalBytes; left != 0;)
        {
            int count = (int)Math.Min(left, buffer.Length);
            await input.ReadExactlyAsync(buffer.AsMemory(0, count)).ConfigureAwait(false);
            await file.Output.WriteAsync(buffer.AsMemory(0, count)).ConfigureAwait(false);
            left -= count;
        }
        await file.SealAsync(descriptor, limits, default).ConfigureAwait(false);
        try { await file.PromoteAsync(limits, default).ConfigureAwait(false); }
        catch (PackCollisionException)
        {
            using var existing = File.OpenRead(Path.Combine(root, descriptor.PackId.Value.ToHexLower() + ".pack"));
            await PackReader.VerifyAsync(existing, limits, descriptor).ConfigureAwait(false);
        }
        return descriptor;
    }
}
