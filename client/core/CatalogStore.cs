using System.Net;
using System.Text.Json.Nodes;

namespace Wpilib.Installer;

public sealed record VerifiedCatalog(
    JsonNode Value,
    JsonNode? Previous,
    string Status,
    int RootVersion,
    string Directory,
    JsonObject Head
)
{
    public void Accept() => CatalogStore.Accept(Directory, Head);
}

public static class CatalogStore
{
    public static Uri Url(string value, bool development)
    {
        var u = new Uri(value, UriKind.Absolute);
        Archive.Require(
            u.Host.Length > 0
                && u.UserInfo.Length == 0
                && u.Query.Length == 0
                && u.Fragment.Length == 0
                && (
                    u.Scheme == "https"
                    || development && u.Scheme == "http" && u.Host is "127.0.0.1" or "[::1]"
                ),
            "Repository requires HTTPS"
        );
        return u;
    }

    static IEnumerable<string> Walk(string directory)
    {
        Files.RejectLink(directory);
        foreach (
            var path in System
                .IO.Directory.EnumerateFileSystemEntries(directory)
                .Order(StringComparer.Ordinal)
        )
        {
            Files.RejectLink(path);
            if (System.IO.Directory.Exists(path))
            {
                foreach (var file in Walk(path))
                {
                    yield return file;
                }
            }
            else
            {
                yield return path;
            }
        }
    }

    static JsonObject FileHashes(string directory)
    {
        var files = new JsonObject();
        foreach (var file in Walk(directory))
        {
            files[Path.GetRelativePath(directory, file).Replace('\\', '/')] = Files.Hash(file);
        }
        return files;
    }

    static JsonNode Historical(JsonNode pin, string roots, string directory, JsonObject head)
    {
        var catalog = TrustHistory.Catalog(
            pin,
            roots,
            Proof(directory, head),
            head["root_version"]!.GetValue<int>(),
            Files.Text(head["generation"])
        );
        return catalog;
    }

    static string Proof(string directory, JsonObject head)
    {
        var generation = Files.Text(head["generation"]);
        var proof = Files.Text(head["proof"]);
        foreach (var h in new[] { generation, proof })
        {
            Archive.Require(
                h.Length == 64 && h.All(c => char.IsAsciiDigit(c) || c is >= 'a' and <= 'f'),
                "Invalid cache proof identity"
            );
        }
        var path = Path.Combine(directory, "generations", generation, proof);
        Archive.Require(
            Storage.Hash(Archive.Canonical(FileHashes(path))) == proof,
            "Corrupt verified metadata cache"
        );
        return path;
    }

    static FileStream Lock(string directory) =>
        new(
            Path.Combine(directory, ".operation-lock"),
            FileMode.OpenOrCreate,
            FileAccess.ReadWrite,
            FileShare.None
        );

    internal static void Accept(string directory, JsonObject head)
    {
        using var gate = Lock(directory);
        Archive.Require(
            JsonNode.DeepEquals(head, Storage.Object(Path.Combine(directory, "current.json"))),
            "Catalog changed during acceptance"
        );
        Proof(directory, head);
        Storage.Write(Path.Combine(directory, "accepted.json"), Archive.Canonical(head));
        Reclaim(directory, head, head);
    }

    // Only remove complete, content-addressed proof directories. Never follow a
    // link, remove root history, or discard the last application-accepted view
    // while a newer TUF view is still being checked by the package resolver.
    static void Reclaim(string directory, JsonObject current, JsonObject? accepted)
    {
        static bool DigestName(string path) =>
            Path.GetFileName(path) is { Length: 64 } name
            && name.All(c => char.IsAsciiDigit(c) || c is >= 'a' and <= 'f');
        var generations = Path.Combine(directory, "generations");
        try
        {
            Files.RejectLink(generations);
            foreach (
                var generation in Directory.EnumerateDirectories(generations).Where(DigestName)
            )
            {
                Files.RejectLink(generation);
                foreach (var path in Directory.EnumerateDirectories(generation).Where(DigestName))
                {
                    bool Matches(JsonObject? pointer) =>
                        pointer is not null
                        && Path.GetFileName(generation) == Files.Text(pointer["generation"])
                        && Path.GetFileName(path) == Files.Text(pointer["proof"]);
                    if (Matches(current) || Matches(accepted))
                        continue;
                    if (Storage.Hash(Archive.Canonical(FileHashes(path))) == Path.GetFileName(path))
                        Directory.Delete(path, true);
                }
                if (!Directory.EnumerateFileSystemEntries(generation).Any())
                    Directory.Delete(generation);
            }
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            // Cleanup is best effort. Retry on the next refresh.
        }
    }

    static void CopyEvidence(string from, string to, string generation)
    {
        // Resolve just the authenticated chain, including when migrating an
        // older proof containing responses for many earlier snapshots.
        void Copy(string relative)
        {
            var destination = Storage.Under(to, relative);
            Directory.CreateDirectory(Path.GetDirectoryName(destination)!);
            File.Copy(Storage.Under(from, relative), destination, true);
        }
        const string timestamp = "metadata/timestamp.json";
        Copy(timestamp);
        var snapshotVersion = Storage.Object(Path.Combine(from, timestamp))["signed"]!["meta"]![
            "snapshot.json"
        ]!["version"]!.GetValue<int>();
        var snapshot = $"metadata/{snapshotVersion}.snapshot.json";
        Copy(snapshot);
        var targetsVersion = Storage.Object(Path.Combine(from, snapshot))["signed"]!["meta"]![
            "targets.json"
        ]!["version"]!.GetValue<int>();
        Copy($"metadata/{targetsVersion}.targets.json");
        Copy($"targets/{generation}.catalog.json");
    }

    // Only transport failures permit fallback. Signature, expiry and missing-file failures
    // must stay visible rather than being hidden by an older cached catalog.
    static bool Unavailable(Exception error) =>
        error is TaskCanceledException
        || error is HttpRequestException h
            && (
                h.StatusCode is >= HttpStatusCode.InternalServerError
                || h.HttpRequestError
                    is HttpRequestError.ConnectionError
                        or HttpRequestError.NameResolutionError
            );

    public static async Task<VerifiedCatalog> Load(
        JsonNode trust,
        string cache,
        bool development,
        bool cacheOnly,
        Action<string> log,
        CancellationToken cancellationToken = default
    )
    {
        cancellationToken.ThrowIfCancellationRequested();
        var id = Files.Text(trust["repository_id"]);
        Archive.Require(
            id.Length is > 0 and <= 160
                && id.All(c => char.IsAsciiLetterOrDigit(c) || c is '_' or '-'),
            "Invalid TUF repository identity"
        );
        Archive.Require(
            trust["root"]!["signed"]!["consistent_snapshot"]!.GetValue<bool>(),
            "Consistent snapshots required"
        );
        var identity = new JsonObject { ["id"] = id, ["root"] = trust["root"]!.DeepClone() };
        var directory = Path.Combine(cache, "tuf", Storage.Hash(Archive.Canonical(identity)));
        System.IO.Directory.CreateDirectory(directory);
        using var gate = Lock(directory);
        var roots = Path.Combine(directory, "roots");
        System.IO.Directory.CreateDirectory(roots);
        var pin = trust["root"]!;
        var headPath = Path.Combine(directory, "current.json");
        var checkpointPath = Path.Combine(directory, "checkpoint.json");
        var head = File.Exists(headPath) ? Storage.Object(headPath) : null;
        var checkpoint = File.Exists(checkpointPath)
            ? Storage.Object(checkpointPath)
            : new JsonObject { ["root.json"] = pin.DeepClone() };
        Archive.Require(
            head is null || File.Exists(checkpointPath),
            "Missing authenticated checkpoint"
        );
        // Local cache files are evidence, not trust anchors. Authenticate their history
        // from the original pin before using any saved rollback floors.
        TrustHistory.Checkpoint(pin, roots, checkpoint);
        JsonNode? previous = null;
        if (head is not null)
        {
            Historical(pin, roots, directory, head);
        }
        var acceptedPath = Path.Combine(directory, "accepted.json");
        JsonObject? accepted = null;
        if (File.Exists(acceptedPath))
        {
            Archive.Require(head is not null, "Missing high-water view");
            accepted = Storage.Object(acceptedPath);
            previous = Historical(pin, roots, directory, accepted);
        }
        var origin = Url(Files.Text(trust["url"]), development).AbsoluteUri;
        bool cached = cacheOnly;
        for (int attempt = 0; attempt < 2; attempt++)
        {
            using var work = new Workspace();
            var metadata = Path.Combine(work.Path, "metadata");
            System.IO.Directory.CreateDirectory(metadata);
            var responses = Path.Combine(work.Path, "responses");
            System.IO.Directory.CreateDirectory(responses);
            if (head is not null)
            {
                CopyEvidence(Proof(directory, head), responses, Files.Text(head["generation"]));
            }
            var cachedRoots = Path.Combine(responses, "metadata");
            System.IO.Directory.CreateDirectory(cachedRoots);
            var floors = new JsonObject();
            foreach (var (name, role) in checkpoint)
            {
                if (role is null)
                {
                    continue;
                }
                var nameWithoutExtension = Path.GetFileNameWithoutExtension(name);
                floors[nameWithoutExtension] = role["signed"]!["version"]!.DeepClone();
                Storage.Write(Path.Combine(metadata, name), Archive.Canonical(role));
            }
            Storage.Write(Path.Combine(work.Path, "floors.json"), Archive.Canonical(floors));
            if (cached)
            {
                Archive.Require(
                    head is not null
                        && JsonNode.DeepEquals(
                            head["root_version"],
                            checkpoint["root.json"]!["signed"]!["version"]
                        ),
                    "Cached view predates verified root progress"
                );
            }
            JsonObject? result = null;
            Exception? failure = null;
            try
            {
                // Bound newly downloaded roots per operation; verified progress survives
                // retries. Every replay still verifies the complete chain from the pin.
                using var online = new Online(
                    Archive.Canonical(pin),
                    origin,
                    work.Path,
                    cached ? "cache" : "live",
                    1024,
                    roots
                );
                result = await online.Fetch(cancellationToken: cancellationToken);
            }
            catch (Exception e)
            {
                failure = e;
            }
            // Persist only library-accepted roots/metadata, including partial refresh floors.
            var next = new JsonObject
            {
                ["root.json"] = File.Exists(Path.Combine(metadata, "root.json"))
                    ? Storage.Object(Path.Combine(metadata, "root.json"))
                    : checkpoint["root.json"]!.DeepClone(),
            };
            foreach (var role in new[] { "timestamp", "snapshot", "targets" })
            {
                var path = Path.Combine(metadata, role + ".json");
                if (!File.Exists(path))
                {
                    continue;
                }
                var value = Storage.Object(path);
                try
                {
                    TrustHistory.Verify(value, next["root.json"]!.AsObject(), role);
                    next[role + ".json"] = value;
                }
                catch (IOException)
                { /* Role-key rotation invalidates the previous role's checkpoint. */
                }
            }
            TrustHistory.Checkpoint(pin, roots, next);
            Archive.Require(
                next["root.json"]!["signed"]!["version"]!.GetValue<int>()
                    >= checkpoint["root.json"]!["signed"]!["version"]!.GetValue<int>(),
                "Root checkpoint rollback"
            );
            checkpoint = next;
            Storage.Write(checkpointPath, Archive.Canonical(checkpoint));
            // User cancellation is never a transport outage. Preserve authenticated
            // rotation progress above, then stop instead of falling back to a cache.
            cancellationToken.ThrowIfCancellationRequested();
            if (failure is not null)
            {
                if (!cached && head is not null && Unavailable(failure))
                {
                    cached = true;
                    log(
                        id
                            + ": transport unavailable; revalidating cached metadata at the current clock"
                    );
                    continue;
                }
                throw failure;
            }
            var catalog = result!["catalog"]!;
            JsonObject newHead;
            if (cached)
            {
                newHead = head!;
            }
            else
            {
                var generation = Files.Text(result["catalog_sha256"]);
                using var staging = new Workspace(directory);
                var evidence = Path.Combine(staging.Path, "evidence");
                CopyEvidence(responses, evidence, generation);
                var proof = Storage.Hash(Archive.Canonical(FileHashes(evidence)));
                var generations = Path.Combine(directory, "generations");
                Directory.CreateDirectory(generations);
                Files.RejectLink(generations);
                var parent = Path.Combine(generations, generation);
                Directory.CreateDirectory(parent);
                Files.RejectLink(parent);
                var dest = Path.Combine(parent, proof);
                if (!Directory.Exists(dest))
                    Directory.Move(evidence, dest);
                newHead = new JsonObject
                {
                    ["generation"] = generation,
                    ["proof"] = proof,
                    ["root_version"] = result["root_version"]!.DeepClone(),
                };
                Proof(directory, newHead);
                Storage.Write(headPath, Archive.Canonical(newHead));
                Reclaim(directory, newHead, accepted);
            }
            return new VerifiedCatalog(
                catalog.DeepClone(),
                previous,
                cached ? "verified-cache" : "verified-online",
                result["root_version"]!.GetValue<int>(),
                directory,
                newHead
            );
        }
        throw new IOException("No verified cache available");
    }
}
