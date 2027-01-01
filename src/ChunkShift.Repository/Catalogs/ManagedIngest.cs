using System.Security.Cryptography;
using System.Text;
using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Catalogs;

internal sealed partial class RepositoryStore
{
    // Only this entry point owns the entire lifecycle, before the first
    // producer write through final admission. A batch or a path provided by
    // another writer cannot retroactively confer authority to remove files.
    internal async Task<PublicationResult> PublishManagedIngestAsync(string name, RepositoryHead? expected,
        Func<PackIngest, CancellationToken, Task> produce, PackIngestOptions? options = null,
        IEnumerable<string>? manifests = null, int maxAttempts = 8, CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        ArgumentNullException.ThrowIfNull(produce);
        CatalogGeneration.CheckName(name);
        CheckAttempts(maxAttempts);
        options ??= new PackIngestOptions { Pack = Limits.Index.Pack };
        options.Budget.Validate();
        using var session = _files.PinRetention(out var policy);
        if (!policy.Names.Contains(name, StringComparer.Ordinal))
            throw new InvalidOperationException("Unregistered ref in managed repository.");

        using var job = new ManagedIngest(_files, policy, ct);
        var originals = job.StartGroup(ct);
        var budget = options.Budget with
        {
            MaxPhysicalBytes = Math.Min(job.Remaining, options.Budget.MaxPhysicalBytes)
        };
        AppendPlan plan;
        using (var ingest = new PackIngest(originals.Stage.DirectoryPath, options with { Budget = budget }))
        {
            job.Producer = ingest;
            await produce(ingest, ct).ConfigureAwait(false);
            var batch = await ingest.CompleteAsync(ct).ConfigureAwait(false);
            plan = PrepareIngest(name, batch, manifests, maxAttempts, budget, job, ct);
            foreach (var pack in batch.Packs)
            {
                ct.ThrowIfCancellationRequested();
                originals.Add(pack);
            }
        }
        job.Producer = null;
        await originals.InstallAsync(ct).ConfigureAwait(false);
        var result = await UpdateAsync(name, expected, Change.Append, plan, maxAttempts, ct).ConfigureAwait(false);
        // Keep any groups with potential orphans for explicit reconciliation.
        if (plan.Ingest!.Packs.All(p => plan.Inputs.ContainsKey(p.PackId))) originals.Published();
        return result;
    }
}

// One operation keeps only a bounded original input, current plan and one
// current group in memory. All attempts debit the same disk ledger.
internal sealed class ManagedIngest : IDisposable
{
    private IngestWorkspace? _current;
    internal PackIngest? Producer { private get; set; }

    private readonly PublicationFiles _live;
    private readonly Hash256 _domain;
    private readonly Guid _operation = Guid.NewGuid();
    private int _next;
    internal long Remaining { get; private set; }

    internal ManagedIngest(PublicationFiles live, RetentionPolicy policy, CancellationToken ct)
    {
        _live = live;
        Remaining = live.Limits.MaxManagedIngestBytes;
        _domain = Domain(live, policy, true, ct)!.Value;
    }

    internal void Charge(long bytes)
    {
        if (bytes < 0 || bytes > Remaining) throw new PackLimitException("Managed ingest disk budget exceeded.");
        Remaining -= bytes;
    }

    internal IngestWorkspace StartGroup(CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        if (_next > 64) throw new PackLimitException("Too many managed ingest attempts.");
        Charge(SHA256.HashSizeInBytes);
        return _current = IngestWorkspace.Create(_live, _domain, FormattableString.Invariant($"{_operation:N}-{_next++:00}"),
            this, ct);
    }

    // Every previous group passed InstallAsync before the next could
    // start. Only the current group could still be entirely private.
    public void Dispose()
    {
        if (Producer is not { IsTerminal: false }) _current?.DiscardPrivate(_domain);
    }

    // Private, stable, canonical local root. An identical retention policy
    // at a different location or a fresh repository at the same path does
    // not inherit this repository's cleanup authority.
    internal static Hash256? Domain(PublicationFiles live, RetentionPolicy policy, bool create, CancellationToken ct)
    {
        string path = Path.Combine(live.DirectoryPath, "ingest.domain");
        byte[] image = new byte[64];
        byte[] Tag() => SHA256.HashData(Encoding.UTF8.GetBytes("CSINGDOM" +
            Convert.ToHexString(image.AsSpan(0, 32)) + policy.Digest.ToHexLower() + live.DirectoryPath));
        if (!RepackWorkspace.Exists(path))
        {
            if (!create) return null;
            string temporary = live.Temp();
            bool owned = false;
            try
            {
                RandomNumberGenerator.Fill(image.AsSpan(0, 32));
                Tag().CopyTo(image, 32);
                using (var output = PublicationFiles.Create(temporary))
                {
                    owned = true;
                    output.Write(image);
                    LocalObjectFile.Flush(output);
                }
                ct.ThrowIfCancellationRequested();
                if (LocalObjectFile.Install(temporary, path)) owned = false;
            }
            finally
            {
                if (owned) File.Delete(temporary);
            }
        }
        if (create) live.Barrier(ct);
        using var input = PublicationFiles.Read(path);
        if (input.Length != image.Length) throw new InvalidDataException("Invalid ingest domain size.");
        input.ReadExactly(image);
        if (!image.AsSpan(32).SequenceEqual(Tag())) throw new InvalidDataException("Invalid ingest domain.");
        return Hash256.FromBytes(image.AsSpan(32));
    }
}
