using System.Text.Json;

namespace ChunkShift.Cli.Tests;

/// <summary>
/// CLI140-B1R: all command routes are executed in a separate OS process.
/// Pure ResourceLimit policy tests live in CliPolicyAndSchemaTests.
/// </summary>
public sealed class CliB1RProcessTests
{
    [Theory]
    [InlineData("manifest", "no-such-command")]
    [InlineData("patch", "no-such-command")]
    [InlineData("manifest", "scan")]
    [InlineData("patch", "verify")]
    public async Task UnknownGroupedCommands_DoNotInventJsonOperation(
        string group, string subcommand)
    {
        using var work = new CliWorkspace();
        CliResult result = await CliProcess.RunAsync(
            work.Root, group, subcommand, "--json");
        Assert.Equal(2, result.ExitCode);
        Assert.Empty(result.Stdout);
        using JsonDocument error = JsonDocument.Parse(result.Stderr);
        JsonElement root = error.RootElement;
        Assert.Equal(1, root.GetProperty("schemaVersion").GetInt32());
        Assert.Equal("cli", root.GetProperty("operation").GetString());
        Assert.Equal("usage", root.GetProperty("error").GetProperty("code").GetString());
        Assert.False(root.TryGetProperty("publication", out _));
    }

    [Theory]
    [InlineData("manifest", "inspect")]
    [InlineData("manifest", "create")]
    [InlineData("patch", "plan")]
    [InlineData("patch", "apply")]
    public async Task KnownCommandsWithMissingArguments_KeepCanonicalOperation(
        string group, string subcommand)
    {
        using var work = new CliWorkspace();
        CliResult result = await CliProcess.RunAsync(
            work.Root, group, subcommand, "--json");
        Assert.Equal(2, result.ExitCode);
        Assert.Empty(result.Stdout);
        using JsonDocument doc = JsonDocument.Parse(result.Stderr);
        Assert.Equal(group + "." + subcommand,
            doc.RootElement.GetProperty("operation").GetString());
        Assert.Equal("usage",
            doc.RootElement.GetProperty("error").GetProperty("code").GetString());
    }

    [Theory]
    [InlineData("manifest", "inspect")]
    [InlineData("manifest", "verify")]
    [InlineData("patch", "apply")]
    public async Task EmptyUserPath_IsUsageErrorNotOperationalFailure(
        string group, string subcommand)
    {
        using var work = new CliWorkspace();
        string[] command = group switch
        {
            "manifest" => [group, subcommand, "", "--json"],
            "patch" => [group, subcommand, "", "-o", work.PathFor("out.bin"), "--json"],
            _ => throw new InvalidOperationException(),
        };
        CliResult result = await CliProcess.RunAsync(work.Root, command);
        Assert.Equal(2, result.ExitCode);
        Assert.Empty(result.Stdout);
        using JsonDocument doc = JsonDocument.Parse(result.Stderr);
        Assert.Equal("usage", doc.RootElement.GetProperty("error")
            .GetProperty("code").GetString());
        Assert.Contains("Invalid path", doc.RootElement.GetProperty("error")
            .GetProperty("message").GetString());
    }

    [Theory]
    [InlineData("--bidx")]
    [InlineData("--sha256")]
    [InlineData("--blake3")]
    public async Task FlatCreateAlias_RejectsDuplicateOptionsLikeCanonical(string flag)
    {
        using var work = new CliWorkspace();
        string input = await work.WriteContentAsync("base.bin", length: 32 * 1024);
        string flatOutput = work.PathFor("flat.csm");
        string groupedOutput = work.PathFor("grouped.csm");

        CliResult flat = await CliProcess.RunAsync(work.Root,
            "create", input, flatOutput, flag, flag, "--json");
        CliResult grouped = await CliProcess.RunAsync(work.Root,
            "manifest", "create", input, "-o", groupedOutput, flag, flag, "--json");

        Assert.Equal(2, flat.ExitCode);
        Assert.Equal(2, grouped.ExitCode);
        Assert.Empty(flat.Stdout);
        Assert.Empty(grouped.Stdout);
        Assert.False(File.Exists(flatOutput));
        Assert.False(File.Exists(groupedOutput));
        using JsonDocument flatDoc = JsonDocument.Parse(flat.Stderr);
        using JsonDocument groupedDoc = JsonDocument.Parse(grouped.Stderr);
        Assert.Equal("manifest.create",
            flatDoc.RootElement.GetProperty("operation").GetString());
        Assert.Equal("manifest.create",
            groupedDoc.RootElement.GetProperty("operation").GetString());
        Assert.Equal("usage",
            flatDoc.RootElement.GetProperty("error").GetProperty("code").GetString());
        Assert.Equal("usage",
            groupedDoc.RootElement.GetProperty("error").GetProperty("code").GetString());
    }

    [Theory]
    [InlineData("grouped-inspect")]
    [InlineData("flat-inspect")]
    [InlineData("flat-verify-single-dash")]
    [InlineData("flat-verify-double-dash")]
    [InlineData("flat-plan-base")]
    [InlineData("flat-plan-target")]
    [InlineData("flat-create-content")]
    [InlineData("flat-create-output")]
    public async Task DashPrefixedPath_RequiresExplicitRelativeSpelling(string scenario)
    {
        using var work = new CliWorkspace();
        string content = await work.WriteContentAsync("--content", length: 32 * 1024);
        string manifest = work.PathFor("base.csm");
        Assert.Equal(0, (await CliProcess.RunAsync(work.Root,
            "manifest", "create", content, "-o", manifest)).ExitCode);
        File.Copy(manifest, work.PathFor("--manifest"));
        File.Copy(manifest, work.PathFor("-manifest"));
        File.WriteAllBytes(work.PathFor("--out"), [1, 2, 3]);
        string output = work.PathFor("output.csm");

        // All option-looking paths actually exist. Malformed commands must
        // not succeed merely because a file happens to be named like a flag.
        (string Operation, string[] Malformed, string[] Escaped) testCase = scenario switch
        {
            "grouped-inspect" => ("manifest.inspect", ["manifest", "inspect", "--manifest"],
                ["manifest", "inspect", "./--manifest"]),
            "flat-inspect" => ("manifest.inspect", ["inspect", "--manifest"], ["inspect", "./--manifest"]),
            "flat-verify-single-dash" => ("manifest.verify", ["verify", "-manifest"], ["verify", "./-manifest"]),
            "flat-verify-double-dash" => ("manifest.verify", ["verify", "--manifest"], ["verify", "./--manifest"]),
            "flat-plan-base" => ("patch.plan", ["plan", "--base", "--manifest", "--target", manifest],
                ["plan", "--base", "./--manifest", "--target", manifest]),
            "flat-plan-target" => ("patch.plan", ["plan", "--base", manifest, "--target", "--manifest"],
                ["plan", "--base", manifest, "--target", "./--manifest"]),
            "flat-create-content" => ("manifest.create", ["create", "--content", output],
                ["create", "./--content", output]),
            "flat-create-output" => ("manifest.create", ["create", content, "--out", "--overwrite"],
                ["create", content, "./--out", "--overwrite"]),
            _ => throw new ArgumentOutOfRangeException(nameof(scenario)),
        };

        var (operation, malformed, escaped) = testCase;
        var before = Directory.GetFiles(work.Root).ToDictionary(path => path, File.ReadAllBytes);
        CliResult invalid = await CliProcess.RunAsync(work.Root, [.. malformed, "--json"]);
        Assert.Equal(2, invalid.ExitCode);
        Assert.Empty(invalid.Stdout);
        using (JsonDocument doc = JsonDocument.Parse(invalid.Stderr))
        {
            JsonElement root = doc.RootElement;
            Assert.Equal(1, root.GetProperty("schemaVersion").GetInt32());
            Assert.Equal(operation, root.GetProperty("operation").GetString());
            Assert.Equal("usage", root.GetProperty("error").GetProperty("code").GetString());
            Assert.False(root.TryGetProperty("publication", out _));
        }
        Assert.Equal(before.Keys.Order(), Directory.GetFiles(work.Root).Order());
        foreach ((string path, byte[] bytes) in before)
        {
            Assert.Equal(bytes, File.ReadAllBytes(path));
        }

        CliResult valid = await CliProcess.RunAsync(work.Root, [.. escaped, "--json"]);
        Assert.True(valid.ExitCode == 0, valid.Stderr);
        Assert.Empty(valid.Stderr);
        using (JsonDocument doc = JsonDocument.Parse(valid.Stdout))
        {
            Assert.Equal(operation, doc.RootElement.GetProperty("operation").GetString());
        }
        if (operation == "manifest.create")
        {
            string created = scenario == "flat-create-output" ? work.PathFor("--out") : output;
            Assert.Equal(0, (await CliProcess.RunAsync(work.Root,
                "manifest", "verify", created, "--content", content)).ExitCode);
        }
        Assert.Empty(Directory.GetFiles(work.Root, "*.tmp"));
        Assert.Empty(Directory.GetFiles(work.Root, "*.cli-stage"));
    }

    [Fact]
    public async Task HumanUsageError_EmitsOnlyStderrAndExplicitHelpUsesStdout()
    {
        using var work = new CliWorkspace();
        CliResult error = await CliProcess.RunAsync(
            work.Root, "manifest", "not-a-command");
        Assert.Equal(2, error.ExitCode);
        Assert.Empty(error.Stdout);
        Assert.Contains("error:", error.Stderr);
        Assert.Contains("Usage:", error.Stderr);

        CliResult help = await CliProcess.RunAsync(
            work.Root, "manifest", "--help");
        Assert.Equal(0, help.ExitCode);
        Assert.Empty(help.Stderr);
        Assert.Contains("Usage:", help.Stdout);
    }

    [Fact]
    public async Task JsonUnknownRoot_HasReservedCliOperationAndNoSuccessSections()
    {
        using var work = new CliWorkspace();
        CliResult result = await CliProcess.RunAsync(
            work.Root, "not-a-command", "--json");
        Assert.Equal(2, result.ExitCode);
        Assert.Empty(result.Stdout);
        using JsonDocument doc = JsonDocument.Parse(result.Stderr);
        Assert.Equal("cli", doc.RootElement.GetProperty("operation").GetString());
        Assert.False(doc.RootElement.TryGetProperty("manifest", out _));
        Assert.False(doc.RootElement.TryGetProperty("verification", out _));
        Assert.False(doc.RootElement.TryGetProperty("patch", out _));
        Assert.False(doc.RootElement.TryGetProperty("apply", out _));
        Assert.False(doc.RootElement.TryGetProperty("publication", out _));
    }
}
