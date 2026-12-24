using System.IO.Compression;
using System.Text.Json.Nodes;
using Wpilib.Installer;

static class ManagerUpdateTests
{
    static void Reject(Action action, string reason)
    {
        try
        {
            action();
        }
        catch (IOException)
        {
            return;
        }
        throw new Exception("Manager update accepted " + reason);
    }

    public static void Run()
    {
        string root = Directory.CreateTempSubdirectory("wpilib-manager-update-").FullName;
        try
        {
            JsonObject Trust(string identity) =>
                new()
                {
                    ["repository_id"] = identity,
                    ["url"] = "https://example.invalid/" + identity + "/tuf",
                    ["root"] = new JsonObject
                    {
                        ["signed"] = new JsonObject
                        {
                            ["keys"] = new JsonObject { [identity] = new JsonObject() },
                        },
                    },
                };
            var source = new JsonObject
            {
                ["target"] = Installation.Target,
                ["season"] = "2027",
                ["channel"] = "alpha",
                ["tuf"] = Trust("packages"),
                ["client_updates"] = Trust("manager"),
            };
            string main = ManagerUpdates.Entrypoint(Installation.Target);
            byte[] executable = [1, 2, 3, 4];
            string archive = Path.Combine(root, "candidate.zip");
            void Zip(string? extra = null, int mode = 0x81ed)
            {
                using var zipped = ZipFile.Open(archive, ZipArchiveMode.Create);
                var entry = zipped.CreateEntry(main);
                entry.ExternalAttributes = mode << 16;
                using (var stream = entry.Open())
                {
                    stream.Write(executable);
                }
                using (var stream = zipped.CreateEntry("WPILib-LICENSE.txt").Open())
                {
                    stream.WriteByte(42);
                }
                if (extra is not null)
                {
                    using var stream = zipped.CreateEntry(extra).Open();
                    stream.WriteByte(42);
                }
            }
            Zip();
            JsonObject Release()
            {
                string archiveHash = Files.Hash(archive);
                JsonObject Record(string filename, long size = 1, string? digest = null) =>
                    new()
                    {
                        ["path"] = "releases/1/" + archiveHash + "/" + filename,
                        ["size"] = size,
                        ["sha256"] = digest ?? new string('e', 64),
                    };
                var artifacts = new JsonObject
                {
                    ["application"] = Record(
                        "manager-application.zip",
                        new FileInfo(archive).Length,
                        archiveHash
                    ),
                    ["bootstrap"] = Record("bootstrap.json"),
                    ["provenance"] = Record("manager-provenance.json"),
                    ["sbom"] = Record("manager-sbom.cdx.json"),
                    ["acceptance"] = Record("acceptance.json"),
                };
                if (OperatingSystem.IsMacOS())
                {
                    artifacts["macos_signing"] = Record("macos-signing.json");
                }
                return new JsonObject
                {
                    ["kind"] = "manager-release",
                    ["schema"] = 1,
                    ["sequence"] = 1L,
                    ["version"] = "1.0.0",
                    ["target"] = Installation.Target,
                    ["season"] = "2027",
                    ["channel"] = "alpha",
                    ["bootstrap_sha256"] = Storage.Hash(Archive.Canonical(source)),
                    ["source_revision"] = new string('a', 40),
                    ["entrypoint"] = new JsonObject
                    {
                        ["path"] = main,
                        ["size"] = (long)executable.Length,
                        ["sha256"] = Storage.Hash(executable),
                    },
                    ["platform_signing"] =
                        OperatingSystem.IsMacOS() ? "developer-id-notarized"
                        : OperatingSystem.IsWindows() ? "windows-authenticode-deferred"
                        : "not-applicable",
                    ["artifacts"] = artifacts,
                };
            }
            var beta = Release();
            beta["version"] = "2027.1-1.0-beta";
            ManagerUpdates.Validate(source, beta);
            beta["version"] = "2027.1-1-beta";
            Reject(() => ManagerUpdates.Validate(source, beta), "missing software minor version");
            var release = Release();
            ManagerUpdates.Validate(source, release, release.DeepClone());
            var sourceArtifacts = release["artifacts"]!.AsObject();
            foreach (
                var (key, file) in new[]
                {
                    ("manager_source", "manager-source.tar"),
                    ("source_inputs", "manager-sources.zip"),
                }
            )
            {
                var record = sourceArtifacts["application"]!.DeepClone().AsObject();
                record["path"] = Files
                    .Text(record["path"])
                    .Replace("manager-application.zip", file);
                record["size"] = 2L * 1024 * 1024 * 1024;
                sourceArtifacts[key] = record;
            }
            ManagerUpdates.Validate(source, release);
            var unboundSources = release.DeepClone().AsObject();
            unboundSources["artifacts"]!.AsObject().Remove("manager_source");
            Reject(() => ManagerUpdates.Validate(source, unboundSources), "unbound source inputs");
            var oversizedSources = release.DeepClone().AsObject();
            oversizedSources["artifacts"]!["source_inputs"]!["size"] = 8L * 1024 * 1024 * 1024 + 1;
            Reject(
                () => ManagerUpdates.Validate(source, oversizedSources),
                "oversized source inputs"
            );
            foreach (
                var (name, value) in new[]
                {
                    ("channel", "other"),
                    ("bootstrap_sha256", new string('b', 64)),
                    ("platform_signing", "adhoc"),
                    ("version", "1.0.0\n"),
                }
            )
            {
                var changed = release.DeepClone().AsObject();
                changed[name] = value;
                Reject(() => ManagerUpdates.Validate(source, changed), name);
            }
            var otherAuthority = source.DeepClone().AsObject();
            otherAuthority["client_updates"] = otherAuthority["tuf"]!.DeepClone();
            Reject(() => ManagerUpdates.Validate(otherAuthority, release), "package authority");
            var mutated = release.DeepClone().AsObject();
            mutated["source_revision"] = new string('b', 40);
            Reject(
                () => ManagerUpdates.Validate(source, mutated, release),
                "same-sequence mutation"
            );
            var newer = release.DeepClone().AsObject();
            newer["sequence"] = 2L;
            Reject(() => ManagerUpdates.Validate(source, release, newer), "rollback");
            var destination = Path.Combine(root, "staged");
            string application = ManagerUpdates.Stage(source, release, archive, destination);
            if (!File.ReadAllBytes(application).SequenceEqual(executable))
            {
                throw new Exception("Manager staging changed the executable");
            }
            ManagerUpdates.VerifyStaged(source, release, archive, destination);
            string foreign = Path.Combine(destination, "foreign.dll");
            File.WriteAllText(foreign, "not in the authenticated archive");
            Reject(
                () => ManagerUpdates.VerifyStaged(source, release, archive, destination),
                "an extra staged library"
            );
            File.Delete(foreign);
            File.AppendAllText(application, "changed after staging");
            Reject(
                () => ManagerUpdates.VerifyStaged(source, release, archive, destination),
                "changed staged executable"
            );
            File.WriteAllBytes(application, executable);
            Reject(
                () => ManagerUpdates.Stage(source, release, archive, destination),
                "existing staging directory"
            );
            foreach (string extra in new[] { "../escape", "unexpected.exe", main })
            {
                File.Delete(archive);
                Zip(extra);
                var bad = Release();
                string rejected = Path.Combine(root, "rejected");
                Reject(
                    () => ManagerUpdates.Stage(source, bad, archive, rejected),
                    "unsafe archive layout"
                );
                if (Directory.Exists(rejected))
                {
                    throw new Exception("Unsafe archive was extracted before validation");
                }
            }
            File.Delete(archive);
            Zip(mode: 0xa1ed);
            Reject(
                () =>
                    ManagerUpdates.Stage(source, Release(), archive, Path.Combine(root, "linked")),
                "archive symlink"
            );
            File.Delete(archive);
            Zip();
            release = Release();
            File.AppendAllText(archive, "tampered");
            Reject(
                () =>
                    ManagerUpdates.Stage(source, release, archive, Path.Combine(root, "tampered")),
                "changed archive bytes"
            );
        }
        finally
        {
            Directory.Delete(root, true);
        }
        Console.WriteLine(
            "Passed manager release scope, sequence, exact archive and staging contracts"
        );
    }
}
