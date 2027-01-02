using System.Text.Json;

namespace ChunkShift.Cli.Tests;

public sealed class CliRootPathTests
{
    [Theory]
    [InlineData("flat-create", false)]
    [InlineData("flat-create", true)]
    [InlineData("manifest.create", false)]
    [InlineData("manifest.create", true)]
    [InlineData("patch.create", false)]
    [InlineData("patch.create", true)]
    [InlineData("patch.apply", false)]
    [InlineData("patch.apply", true)]
    public async Task RootDestination_IsUsageErrorJustLikeOrdinaryDirectory(
        string command, bool overwrite)
    {
        using var work = new CliWorkspace();
        string content = await work.WriteContentAsync("content.bin", length: 32 * 1024);
        string manifest = work.PathFor("content.csm");
        string patch = work.PathFor("content.csp");
        if (command is "patch.create" or "patch.apply")
        {
            Assert.Equal(0, (await CliProcess.RunAsync(work.Root,
                "manifest", "create", content, "-o", manifest)).ExitCode);
        }
        if (command == "patch.apply")
        {
            Assert.Equal(0, (await CliProcess.RunAsync(work.Root,
                "patch", "create", "--target-manifest", manifest, "--target", content,
                "-o", patch)).ExitCode);
        }

        string operation = command == "flat-create" ? "manifest.create" : command;
        string ordinaryDirectory = work.PathFor("directory");
        Directory.CreateDirectory(ordinaryDirectory);
        string root = Path.GetPathRoot(work.Root)!;
        var before = Directory.GetFiles(work.Root).ToDictionary(path => path, File.ReadAllBytes);

        foreach (string output in new[] { ordinaryDirectory, root })
        {
            string[] arguments = command switch
            {
                "flat-create" => ["create", content, output],
                "manifest.create" => ["manifest", "create", content, "-o", output],
                "patch.create" => ["patch", "create", "--target-manifest", manifest,
                    "--target", content, "-o", output],
                "patch.apply" => ["patch", "apply", patch, "-o", output],
                _ => throw new ArgumentOutOfRangeException(nameof(command)),
            };
            CliResult result = await CliProcess.RunAsync(work.Root,
                overwrite ? [.. arguments, "--overwrite", "--json"] : [.. arguments, "--json"]);
            Assert.Equal(2, result.ExitCode);
            Assert.Empty(result.Stdout);
            using JsonDocument doc = JsonDocument.Parse(result.Stderr);
            JsonElement reply = doc.RootElement;
            Assert.Equal(1, reply.GetProperty("schemaVersion").GetInt32());
            Assert.Equal(operation, reply.GetProperty("operation").GetString());
            Assert.False(reply.TryGetProperty("publication", out _));
            JsonElement error = reply.GetProperty("error");
            Assert.Equal("usage", error.GetProperty("code").GetString());
            Assert.Contains("destination is a directory", error.GetProperty("message").GetString());
        }

        Assert.Equal(before.Keys.Order(), Directory.GetFiles(work.Root).Order());
        foreach ((string path, byte[] bytes) in before)
        {
            Assert.Equal(bytes, File.ReadAllBytes(path));
        }
        Assert.Empty(Directory.GetFileSystemEntries(ordinaryDirectory));
    }

    [Fact]
    public async Task RootSource_ReportsFilesystemFailureNotNullParent()
    {
        using var work = new CliWorkspace();
        string destination = work.PathFor("output.csm");
        string ordinaryDirectory = work.PathFor("directory");
        Directory.CreateDirectory(ordinaryDirectory);

        foreach (string source in new[] { ordinaryDirectory, Path.GetPathRoot(work.Root)! })
        {
            CliResult result = await CliProcess.RunAsync(work.Root,
                "manifest", "create", source, "-o", destination, "--json");
            Assert.Equal(1, result.ExitCode);
            Assert.Empty(result.Stdout);
            using JsonDocument doc = JsonDocument.Parse(result.Stderr);
            JsonElement reply = doc.RootElement;
            Assert.Equal("manifest.create", reply.GetProperty("operation").GetString());
            Assert.False(reply.TryGetProperty("publication", out _));
            string? code = reply.GetProperty("error").GetProperty("code").GetString();
            Assert.True(code is "access_denied" or "io_failure", result.Stderr);
        }

        Assert.Empty(Directory.GetFiles(work.Root, "*", SearchOption.AllDirectories));
    }
}
