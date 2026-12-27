using System.Text.Json;

namespace ChunkShift.Cli.Tests;

public sealed class CliIntegrityOnlyTests
{
    [Fact]
    public async Task VerifyIntegrityOnly_ValidAndMismatch_ReportsBoundariesFalse()
    {
        using var work = new CliWorkspace();
        string input = await work.WriteContentAsync("source.bin", length: 256 * 1024);
        string manifest = work.PathFor("source.csm");
        Assert.Equal(0, (await CliProcess.RunAsync(
            work.Root, "manifest", "create", input, "-o", manifest)).ExitCode);

        CliResult grouped = await CliProcess.RunAsync(
            work.Root, "manifest", "verify", manifest, "--content", input, "--integrity-only", "--json");
        Assert.Equal(0, grouped.ExitCode);
        Assert.Empty(grouped.Stderr);
        using (JsonDocument doc = JsonDocument.Parse(grouped.Stdout))
        {
            JsonElement verification = doc.RootElement.GetProperty("verification");
            Assert.True(verification.GetProperty("valid").GetBoolean());
            Assert.False(verification.GetProperty("contentBoundariesVerified").GetBoolean());
        }

        CliResult legacyText = await CliProcess.RunAsync(
            work.Root, "verify", manifest, input, "--integrity-only");
        Assert.Equal(0, legacyText.ExitCode);
        Assert.Contains("valid=true", legacyText.Stdout);
        Assert.Contains("content-boundaries-verified=false", legacyText.Stdout);

        // Full verify reports contentBoundariesVerified = true.
        CliResult full = await CliProcess.RunAsync(
            work.Root, "manifest", "verify", manifest, "--content", input, "--json");
        Assert.Equal(0, full.ExitCode);
        using (JsonDocument doc = JsonDocument.Parse(full.Stdout))
        {
            Assert.True(doc.RootElement.GetProperty("verification")
                .GetProperty("contentBoundariesVerified").GetBoolean());
        }

        // Manifest-only omits contentBoundariesVerified.
        CliResult manifestOnly = await CliProcess.RunAsync(
            work.Root, "manifest", "verify", manifest, "--json");
        Assert.Equal(0, manifestOnly.ExitCode);
        using (JsonDocument doc = JsonDocument.Parse(manifestOnly.Stdout))
        {
            Assert.False(doc.RootElement.GetProperty("verification")
                .TryGetProperty("contentBoundariesVerified", out _));
        }

        // Mismatch returns exit 3.
        byte[] wrong = await File.ReadAllBytesAsync(input);
        wrong[10] ^= 0x01;
        string wrongPath = work.PathFor("wrong.bin");
        await File.WriteAllBytesAsync(wrongPath, wrong);
        CliResult bad = await CliProcess.RunAsync(
            work.Root, "manifest", "verify", manifest, "--content", wrongPath, "--integrity-only", "--json");
        Assert.Equal(3, bad.ExitCode);
        using (JsonDocument doc = JsonDocument.Parse(bad.Stdout))
        {
            JsonElement verification = doc.RootElement.GetProperty("verification");
            Assert.False(verification.GetProperty("valid").GetBoolean());
            Assert.False(verification.GetProperty("contentBoundariesVerified").GetBoolean());
            Assert.Equal("Content", verification.GetProperty("failures").GetString());
        }
    }

    [Fact]
    public async Task VerifyIntegrityOnly_WithoutContentOrDuplicated_IsUsageError()
    {
        using var work = new CliWorkspace();
        string input = await work.WriteContentAsync("source.bin", length: 64 * 1024);
        string manifest = work.PathFor("source.csm");
        Assert.Equal(0, (await CliProcess.RunAsync(
            work.Root, "manifest", "create", input, "-o", manifest)).ExitCode);

        Assert.Equal(2, (await CliProcess.RunAsync(
            work.Root, "manifest", "verify", manifest, "--integrity-only")).ExitCode);
        Assert.Equal(2, (await CliProcess.RunAsync(
            work.Root, "verify", manifest, "--integrity-only")).ExitCode);
        Assert.Equal(2, (await CliProcess.RunAsync(
            work.Root, "verify", manifest, input, "--integrity-only", "--integrity-only")).ExitCode);
    }
}
