using System.IO.Compression;
using System.Security.Cryptography;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;

namespace Wpilib.Installer;

// Manager authority is deliberately separate from package/registry authority.
// A downloaded candidate is only staged here; this layer never executes it or
// replaces the running manager. Handoff must reverify the same approved release.
internal static partial class ManagerUpdates
{
    const long MaximumArchive = 1024L * 1024 * 1024;
    const long MaximumSource = 8L * 1024 * 1024 * 1024;

    internal static string Entrypoint(string target) =>
        target switch
        {
            "windows-x64" => "WPILibManager.exe",
            "linux-x64" => "wpilib-manager",
            "macos-x64" or "macos-arm64" => "WPILib Manager.app/Contents/MacOS/wpilib-manager",
            _ => throw new IOException("Unsupported manager update target"),
        };

    static void Hash(string value, int length = 64) =>
        Archive.Require(
            value.Length == length
                && value.All(c => char.IsAsciiDigit(c) || c is >= 'a' and <= 'f'),
            "Invalid manager release digest"
        );

    internal static JsonNode Trust(JsonObject source)
    {
        var trust = source["client_updates"]
            ?? throw new IOException("This manager has no configured update authority");
        var registry = source["tuf"]
            ?? throw new IOException("Manager update authority requires a package registry");
        var managerKeys = trust["root"]!["signed"]!["keys"]!.AsObject();
        var registryKeys = registry["root"]!["signed"]!["keys"]!.AsObject();
        Archive.Require(
            Files.Text(trust["repository_id"]) != Files.Text(registry["repository_id"])
                && !managerKeys.Any(pair => registryKeys.ContainsKey(pair.Key)),
            "Manager update authority must be independent of package registry authority"
        );
        return trust;
    }

    static string BaseUrl(JsonObject source)
    {
        string url = CatalogStore
            .Url(
                Files.Text(Trust(source)["url"]),
                source["allow_loopback_http"]?.GetValue<bool>() == true
            )
            .AbsoluteUri.TrimEnd('/');
        Archive.Require(
            url.EndsWith("/tuf", StringComparison.Ordinal),
            "Invalid manager update feed URL"
        );
        return url[..^4];
    }

    internal static void Validate(JsonObject source, JsonObject release, JsonNode? previous = null)
    {
        _ = BaseUrl(source);
        string target = Files.Text(source["target"]);
        bool mac = target.StartsWith("macos-", StringComparison.Ordinal);
        string main = Entrypoint(target);
        Archive.Require(
            release.Count == 12
                && Files.Text(release["kind"]) == "manager-release"
                && release["schema"]?.GetValue<int>() == 1
                && release["sequence"]!.GetValue<long>() is >= 1 and <= 9007199254740991
                && Files.Text(release["version"]).Length <= 120
                && VersionPattern().IsMatch(Files.Text(release["version"]))
                && new[] { "target", "season", "channel" }.All(key =>
                    JsonNode.DeepEquals(source[key], release[key])
                )
                && Files.Text(release["bootstrap_sha256"])
                    == Storage.Hash(Archive.Canonical(source))
                && Files.Text(release["platform_signing"])
                    == (
                        mac ? "developer-id-notarized"
                        : target == "windows-x64" ? "windows-authenticode-deferred"
                        : "not-applicable"
                    ),
            "Manager release differs from its approved scope, bootstrap or platform-signing policy"
        );
        Hash(Files.Text(release["source_revision"]), 40);
        var entrypoint = release["entrypoint"]!.AsObject();
        Archive.Require(
            entrypoint.Count == 3
                && Files.Text(entrypoint["path"]) == main
                && entrypoint["size"]!.GetValue<long>() is > 0 and <= MaximumArchive,
            "Invalid manager entry point"
        );
        Hash(Files.Text(entrypoint["sha256"]));
        var artifacts = release["artifacts"]!.AsObject();
        var names = new Dictionary<string, string>
        {
            ["application"] = "manager-application.zip",
            ["bootstrap"] = "bootstrap.json",
            ["provenance"] = "manager-provenance.json",
            ["sbom"] = "manager-sbom.cdx.json",
            ["acceptance"] = "acceptance.json",
        };
        if (mac)
        {
            names.Add("macos_signing", "macos-signing.json");
        }
        if (artifacts.ContainsKey("manager_source"))
        {
            names.Add("manager_source", "manager-source.tar");
        }
        if (artifacts.ContainsKey("source_inputs"))
        {
            Archive.Require(
                artifacts.ContainsKey("manager_source"),
                "Manager source inputs require the build source archive"
            );
            names.Add("source_inputs", "manager-sources.zip");
        }
        Archive.Require(artifacts.Count == names.Count, "Unexpected manager release artifacts");
        string archiveHash = Files.Text(artifacts["application"]!["sha256"]);
        Hash(archiveHash);
        string prefix =
            "releases/" + release["sequence"]!.GetValue<long>() + "/" + archiveHash + "/";
        foreach (var (name, filename) in names)
        {
            var record = artifacts[name]!.AsObject();
            Archive.Require(
                record.Count == 3
                    && Files.Text(record["path"]) == prefix + filename
                    && record["size"]!.GetValue<long>() > 0
                    && record["size"]!.GetValue<long>()
                        <= (
                            name == "application" ? MaximumArchive
                            : name is "manager_source" or "source_inputs" ? MaximumSource
                            : Storage.Limit
                        ),
                "Invalid manager release artifact"
            );
            Hash(Files.Text(record["sha256"]));
        }
        if (previous is not null)
        {
            long sequence = release["sequence"]!.GetValue<long>();
            long prior = previous["sequence"]!.GetValue<long>();
            Archive.Require(
                sequence > prior && !JsonNode.DeepEquals(release["version"], previous["version"])
                    || sequence == prior && JsonNode.DeepEquals(release, previous),
                "Manager release rollback or same-sequence mutation"
            );
        }
    }

    internal static async Task<VerifiedCatalog> Discover(
        JsonObject source,
        string cache,
        bool cacheOnly,
        Action<string> log,
        CancellationToken token = default
    )
    {
        using var gate = Lock(cache);
        using var mirrors = PackageMirrors.Begin(source, log);
        var catalog = await CatalogStore.Load(
            Trust(source),
            cache,
            source["allow_loopback_http"]?.GetValue<bool>() == true,
            cacheOnly,
            log,
            token
        );
        Validate(source, catalog.Value.AsObject(), catalog.Previous);
        token.ThrowIfCancellationRequested();
        catalog.Accept();
        return catalog;
    }

    internal static async Task Download(
        JsonObject source,
        VerifiedCatalog catalog,
        string cache,
        string archive,
        bool cacheOnly,
        Action<string> log,
        CancellationToken token = default
    )
    {
        using var gate = Lock(cache);
        Validate(source, catalog.Value.AsObject(), catalog.Previous);
        using var mirrors = PackageMirrors.Begin(source, log);
        using var transfers = new TransferBatch();
        var record = catalog.Value["artifacts"]!["application"]!;
        await OnlinePackages.VerifiedFile(
            BaseUrl(source),
            Files.Text(record["path"]),
            record,
            cache,
            archive,
            source["allow_loopback_http"]?.GetValue<bool>() == true,
            cacheOnly,
            transfers,
            token
        );
    }

    static FileStream Lock(string cache)
    {
        RecoveryFiles.Directory(cache);
        Directory.CreateDirectory(cache);
        string path = Path.Combine(cache, ".manager-update-lock");
        if (RecoveryFiles.Attributes(path) is not null)
        {
            Files.RejectLink(path);
        }
        return new FileStream(path, FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None);
    }

    internal static string Stage(
        JsonObject source,
        JsonObject release,
        string archive,
        string destination,
        CancellationToken token = default
    )
    {
        token.ThrowIfCancellationRequested();
        Validate(source, release);
        Archive.Require(
            Files.Text(source["target"]) == Installation.Target,
            "Manager update target differs from host"
        );
        Archive.Require(
            RecoveryFiles.Attributes(destination) is null,
            "Manager staging directory already exists"
        );
        Files.RejectLink(archive);
        using var input = new FileStream(archive, FileMode.Open, FileAccess.Read, FileShare.Read);
        var record = release["artifacts"]!["application"]!;
        Archive.Require(
            input.Length == record["size"]!.GetValue<long>()
                && StreamHash(input, token) == Files.Text(record["sha256"]),
            "Corrupt manager archive"
        );
        input.Position = 0;
        using var zipped = new ZipArchive(input, ZipArchiveMode.Read);
        string target = Files.Text(source["target"]),
            main = Entrypoint(target);
        var permitted = new HashSet<string>(StringComparer.Ordinal) { main, "WPILib-LICENSE.txt" };
        if (target.StartsWith("macos-", StringComparison.Ordinal))
        {
            permitted.UnionWith(
                MacManagerAssets.Paths.Values.Select(path => "WPILib Manager.app/Contents/" + path)
            );
        }
        var entries = new HashSet<string>(StringComparer.Ordinal);
        long total = 0;
        foreach (var item in zipped.Entries)
        {
            Files.Safe(item.FullName);
            int mode = (item.ExternalAttributes >> 16) & 0xffff;
            total = checked(total + item.Length);
            Archive.Require(
                permitted.Contains(item.FullName)
                    && entries.Add(item.FullName)
                    && (mode & 0xf000) is 0 or 0x8000
                    && (mode & 0xe00) == 0
                    && total <= MaximumArchive
                    && (item.FullName == main || item.Length <= Storage.Limit),
                "Unsupported manager archive layout or file type"
            );
            if (target != "windows-x64" && item.FullName == main)
            {
                Archive.Require((mode & 0x49) != 0, "Manager entry point is not executable");
            }
        }
        Archive.Require(
            entries.Contains(main) && entries.Contains("WPILib-LICENSE.txt"),
            "Incomplete manager archive"
        );
        token.ThrowIfCancellationRequested();
        if (OperatingSystem.IsWindows())
        {
            Directory.CreateDirectory(destination);
        }
        else
        {
            Directory.CreateDirectory(destination, (UnixFileMode)448);
        }
        foreach (var item in zipped.Entries)
        {
            token.ThrowIfCancellationRequested();
            string path = RecoveryFiles.Under(destination, item.FullName);
            using var stream = item.Open();
            Files.CopyHashed(
                stream,
                path,
                item.Length,
                item.FullName == main ? Files.Text(release["entrypoint"]!["sha256"]) : null,
                token
            );
            if (!OperatingSystem.IsWindows())
            {
                File.SetUnixFileMode(path, (UnixFileMode)((item.ExternalAttributes >> 16) & 0x1ff));
            }
        }
        string application = RecoveryFiles.Under(destination, main);
        Files.Verify(application, release["entrypoint"]!);
        return application;
    }

    static string StreamHash(Stream input, CancellationToken token)
    {
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        byte[] buffer = new byte[65536];
        int count;
        while ((count = input.Read(buffer)) != 0)
        {
            token.ThrowIfCancellationRequested();
            hash.AppendData(buffer, 0, count);
        }
        return Convert.ToHexStringLower(hash.GetHashAndReset());
    }

    internal static void VerifyStaged(
        JsonObject source,
        JsonObject release,
        string archive,
        string destination,
        CancellationToken token = default
    )
    {
        // Reconstruct the small fixed public layout from the authenticated ZIP.
        // No writable cache receipt can authorize a new executable or companion.
        using var reference = new Workspace();
        string expected = Path.Combine(reference.Path, "manager");
        _ = Stage(source, release, archive, expected, token);
        RecoveryFiles.Directory(destination);
        Archive.Require(Directory.Exists(destination), "Missing staged manager");
        var files = Directory
            .EnumerateFiles(expected, "*", SearchOption.AllDirectories)
            .ToDictionary(
                path => Path.GetRelativePath(expected, path).Replace('\\', '/'),
                path => RecoveryFiles.Record(path, token)!,
                StringComparer.Ordinal
            );
        var directories = Directory
            .EnumerateDirectories(expected, "*", SearchOption.AllDirectories)
            .Select(path => Path.GetRelativePath(expected, path).Replace('\\', '/'))
            .ToHashSet(StringComparer.Ordinal);
        var pending = new Queue<string>();
        pending.Enqueue(destination);
        int found = 0;
        while (pending.TryDequeue(out string? directory))
        {
            foreach (string path in Directory.EnumerateFileSystemEntries(directory))
            {
                token.ThrowIfCancellationRequested();
                string relative = Path.GetRelativePath(destination, path).Replace('\\', '/');
                var attributes = File.GetAttributes(path);
                Archive.Require(
                    (attributes & FileAttributes.ReparsePoint) == 0,
                    "Staged manager contains a link or reparse point"
                );
                if ((attributes & FileAttributes.Directory) != 0)
                {
                    Archive.Require(
                        directories.Contains(relative),
                        "Unexpected staged manager directory"
                    );
                    pending.Enqueue(path);
                }
                else
                {
                    Archive.Require(
                        files.TryGetValue(relative, out var record)
                            && JsonNode.DeepEquals(record, RecoveryFiles.Record(path, token)),
                        "Staged manager differs from its authenticated archive"
                    );
                    found++;
                }
            }
        }
        Archive.Require(found == files.Count, "Incomplete staged manager");
    }

    [GeneratedRegex(
        @"\A(?:[0-9]+\.[0-9]+\.[0-9]+|[0-9]{4}\.[0-9]+-[0-9]+\.[0-9]+)(?:-[A-Za-z0-9.-]+)?\z",
        RegexOptions.CultureInvariant
    )]
    private static partial Regex VersionPattern();
}
