namespace ChunkShift;

/// <summary>
/// Reports CSM verification without turning integrity mismatches into exceptions.
/// </summary>
public sealed class ManifestVerificationResult
{
    internal ManifestVerificationResult(
        ManifestInfo manifest,
        ManifestVerificationFailure failures,
        bool contentBoundariesVerified = false)
    {
        Manifest = manifest;
        Failures = failures;
        ContentBoundariesVerified = contentBoundariesVerified;
    }

    /// <summary>Gets the parsed manifest information.</summary>
    public ManifestInfo Manifest { get; }

    /// <summary>Gets all detected integrity mismatches.</summary>
    public ManifestVerificationFailure Failures { get; }

    /// <summary>
    /// Gets whether the supplied content was re-chunked with the manifest's
    /// chunking profile to verify boundary conformance.
    /// </summary>
    /// <remarks>
    /// The flag records which check ran. A content mismatch can still have
    /// <see langword="true"/> here. Check <see cref="IsValid"/> as well.
    /// Manifest-only verification, checking slices of recorded lengths, and
    /// skipping content because of <see cref="ManifestVerificationFailure.ProfileSemantics"/>
    /// all leave this flag <see langword="false"/>.
    /// </remarks>
    public bool ContentBoundariesVerified { get; }

    /// <summary>Gets whether no integrity mismatch was detected.</summary>
    public bool IsValid => Failures == ManifestVerificationFailure.None;
}
