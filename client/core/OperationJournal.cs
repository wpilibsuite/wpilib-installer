using System.Text.Json.Nodes;

namespace Wpilib.Installer;

public sealed class RecoveryRequiredException(string root, Exception? inner = null)
    : IOException(
        "An interrupted operation needs recovery. Inspect it with --command recovery-status --root \""
            + root
            + "\" before making more changes.",
        inner
    )
{
    public string Root { get; } = root;
}

// Local transaction bookkeeping, not a signing authority. Every path written by
// recovery is derived here; the journal cannot supply an executable or write path.
internal sealed partial class OperationJournal : IDisposable
{
    const string IntentName = "intent.json";

    // Version the proof semantics separately from the checksummed record envelope.
    // Version 10 requires Maven claim reconciliation before the completion proof.
    // Earlier pending journals remain preserved for repair.
    const int ProofVersion = 10;
    readonly string root;
    readonly string directory;
    readonly JsonObject intent;
    readonly JsonObject after;
    readonly JsonObject? before;
    readonly string identity;
    bool started;
    bool retired;

    // Tests can terminate a managed coordinator at real transaction boundaries.
    // The delivered application exposes no flag/environment variable for this hook.
    internal static Action<string>? Checkpoint { get; set; }
    internal static Action<System.Diagnostics.Process>? WorkerStarted { get; set; }

    OperationJournal(
        string root,
        string directory,
        JsonObject intent,
        JsonObject? before,
        JsonObject after
    )
    {
        this.root = root;
        this.directory = directory;
        this.intent = intent;
        this.before = before;
        this.after = after;
        identity = Storage.Hash(Archive.Canonical(intent));
    }

    static string Location(string root) =>
        Path.Combine(Path.GetDirectoryName(root)!, "." + Path.GetFileName(root) + ".operation");

    static bool Exists(string root) => RecoveryFiles.Attributes(Location(root)) is not null;

    string FilePath(string name) => RecoveryFiles.Under(directory, name);

    public IEnumerable<string> QtArguments =>
        QtRegistration.Arguments(intent["before_registration"]);

    string[] Selected => intent["selected"]!.AsArray().Select(Files.Text).ToArray();
    JsonObject BeforePackages => before?["packages"]?.AsObject() ?? new JsonObject();
    JsonObject AfterPackages => after["packages"]!.AsObject();
    IEnumerable<string> Affected => RecoveryFiles.Affected(BeforePackages, AfterPackages, Selected);
    string StatePath => RecoveryFiles.Under(root, ".wpilib-manager.json");
    string? StateHash => RecoveryFiles.Record(StatePath)?["sha256"]?.GetValue<string>();

    static byte[] Bounded(JsonObject value)
    {
        var bytes = Archive.Canonical(value);
        Archive.Require(bytes.Length <= Storage.Limit, "Operation record exceeds 8 MiB");
        return bytes;
    }

    static void Save(string path, JsonObject body) =>
        DurableFile.Write(
            path,
            Bounded(
                new JsonObject
                {
                    ["schema"] = 1,
                    ["sha256"] = Storage.Hash(Bounded(body)),
                    ["body"] = body.DeepClone(),
                }
            )
        );

    static JsonObject Load(string path)
    {
        Files.RejectLink(path);
        var value = Storage.Object(path);
        Archive.Require(
            value.Count == 3
                && value["schema"]?.GetValue<int>() == 1
                && value["body"] is JsonObject,
            "Invalid operation record"
        );
        var body = value["body"]!.AsObject();
        Archive.Require(
            Files.Text(value["sha256"]) == Storage.Hash(Bounded(body)),
            "Corrupt operation record"
        );
        return body;
    }

    static void EnsureDirectory(string path)
    {
        RecoveryFiles.Directory(path);
        if (Directory.Exists(path))
            return;
        EnsureDirectory(Path.GetDirectoryName(path)!);
        if (OperatingSystem.IsWindows())
            Directory.CreateDirectory(path);
        else
            Directory.CreateDirectory(path, (UnixFileMode)448);
        DurableFile.DirectoryBarrier(Path.GetDirectoryName(path)!);
    }

    internal static void Copy(
        string source,
        string destination,
        JsonNode record,
        CancellationToken token
    )
    {
        EnsureDirectory(Path.GetDirectoryName(destination)!);
        var temporary = destination + "." + Guid.NewGuid().ToString("N") + ".copy";
        try
        {
            Files.CopyVerified(source, temporary, record, token);
            using (
                var stream = new FileStream(
                    temporary,
                    FileMode.Open,
                    FileAccess.ReadWrite,
                    FileShare.Read
                )
            )
            {
                // Open the write handle before restoring a read-only source mode.
                if (!OperatingSystem.IsWindows())
                    File.SetUnixFileMode(temporary, (UnixFileMode)record["mode"]!.GetValue<int>());
                DurableFile.Flush(stream);
            }
            DurableFile.Move(temporary, destination, true);
        }
        finally
        {
            File.Delete(temporary);
        }
    }

    string Target(string asset) =>
        asset switch
        {
            "application" => RecoveryFiles.Under(
                root,
                Path.GetRelativePath(root, Installation.AppPath(root)).Replace('\\', '/')
            ),
            _ when OperatingSystem.IsMacOS() && MacManagerAssets.Paths.ContainsKey(asset) =>
                RecoveryFiles.Under(root, MacManagerAssets.Relative(asset)),
            "bundle" => RecoveryFiles.Under(root, ".wpilib-manager/" + BundleHash() + ".zip"),
            _ => throw new IOException("Unsupported staged maintenance asset"),
        };

    string BundleHash()
    {
        var hash = Files.Text(after["bundle_sha256"]);
        Archive.Require(
            hash.Length == 64 && hash.All(c => char.IsAsciiDigit(c) || c is >= 'a' and <= 'f'),
            "Invalid retained bundle identity"
        );
        return hash;
    }

    public static OperationJournal Prepare(
        string root,
        JsonObject binding,
        string command,
        JsonObject plan,
        JsonObject? before,
        JsonObject after,
        IReadOnlySet<string> selected,
        string? bundle,
        CancellationToken token,
        bool takeBundleOwnership = false
    )
    {
        Guard(root);
        InstallationCompatibilityLink.Require(root, before, after);
        RunningApplications.RequireClosed(
            root,
            before?["packages"]?.AsObject(),
            after["packages"]!.AsObject(),
            selected
        );
        token.ThrowIfCancellationRequested();
        var active = Location(root);
        var staging = active + ".staging-" + Guid.NewGuid().ToString("N");
        EnsureDirectory(staging);
        var intent = new JsonObject
        {
            ["proof_version"] = ProofVersion,
            ["id"] = Guid.NewGuid().ToString("N"),
            ["root"] = root,
            ["binding"] = binding.DeepClone(),
            ["command"] = command,
            ["plan_id"] = plan["plan_id"]!.DeepClone(),
            ["selected"] = new JsonArray(
                selected
                    .Order(StringComparer.Ordinal)
                    .Select(p => (JsonNode?)JsonValue.Create(p))
                    .ToArray()
            ),
            ["before_sha256"] = null,
            ["after_sha256"] = null,
            ["before_files"] = null,
            ["before_qt"] = null,
            ["before_registration"] = null,
            ["snapshot_sha256"] = null,
            ["assets"] = new JsonObject(),
        };
        if (command is "install" or "update" && plan["changes"]!.AsArray().Count != selected.Count)
        {
            // Preserve keeps in the approval fingerprint without snapshotting
            // or restoring packages that the worker never mutates.
            intent["reviewed"] = new JsonArray(
                plan["changes"]!.AsArray().Select(c => c!["id"]!.DeepClone()).ToArray()
            );
        }
        var journal = new OperationJournal(root, staging, intent, before, after);
        try
        {
            var afterBytes = InstallationState.Encode(after);
            DurableFile.Write(journal.FilePath("after.json"), afterBytes);
            intent["after_sha256"] = Storage.Hash(afterBytes);
            if (before is not null)
            {
                Files.RejectLink(journal.StatePath);
                var bytes = Storage.ReadBounded(
                    journal.StatePath,
                    InstallationState.Limit,
                    "installation state"
                );
                Archive.Require(
                    JsonNode.DeepEquals(Storage.Object(bytes), before),
                    "Installation state changed while preparing recovery data"
                );
                DurableFile.Write(journal.FilePath("before.json"), bytes);
                intent["before_sha256"] = Storage.Hash(bytes);
            }
            else
                Archive.Require(
                    RecoveryFiles.Attributes(journal.StatePath) is null,
                    "Installation state appeared during preparation"
                );
            intent["before_files"] = RecoveryFiles.Fingerprint(root, journal.Affected, token);
            intent["before_qt"] = RecoveryFiles.QtFingerprint(root, token);
            intent["before_registration"] = QtRegistration.Prepare(root, before is null, token);
            void Stage(string name, string source)
            {
                var record = RecoveryFiles.Record(source, token)
                    ?? throw new IOException("Missing maintenance asset: " + source);
                if (name == "bundle" && takeBundleOwnership)
                {
                    // The caller owns this verified snapshot on the same
                    // filesystem. Transfer it into recovery without rewriting it.
                    token.ThrowIfCancellationRequested();
                    using (var file = new FileStream(source, FileMode.Open, FileAccess.ReadWrite))
                    {
                        DurableFile.Flush(file);
                    }
                    DurableFile.Move(source, journal.FilePath(name));
                    RecoveryFiles.Verify(journal.FilePath(name), record);
                }
                else
                {
                    Copy(source, journal.FilePath(name), record, token);
                }
                intent["assets"]![name] = new JsonObject
                {
                    ["record"] = record.DeepClone(),
                    ["before"] = RecoveryFiles.Record(journal.Target(name)),
                };
            }
            if (command is "install" or "update" or "update-manager")
            {
                // Package publishers cannot advance or downgrade manager code.
                // Once self-updated, only the independent manager path replaces it.
                if (command == "update-manager" || before?[ManagerMaintenance.StateKey] is null)
                {
                    Stage("application", Installation.PublicApplication);
                }
                if (
                    OperatingSystem.IsMacOS()
                    && (command == "update-manager" || before?[ManagerMaintenance.StateKey] is null)
                )
                    foreach (
                        var (name, source) in MacManagerAssets.Collect(
                            Installation.PublicApplication,
                            root
                        )
                    )
                        Stage(name, source);
                if (bundle is not null)
                {
                    Stage("bundle", bundle);
                    Archive.Require(
                        Files.Text(intent["assets"]!["bundle"]!["record"]!["sha256"])
                            == journal.BundleHash(),
                        "Recovery bundle differs from authenticated media"
                    );
                }
            }
            if (command == "update-manager")
            {
                ManagerMaintenance.RequireStateChange(before, after, selected, bundle);
                Archive.Require(
                    JsonNode.DeepEquals(
                        plan,
                        ManagerMaintenance.Plan(
                            root,
                            before!,
                            after[ManagerMaintenance.StateKey]!.AsObject(),
                            intent["assets"]!["application"]!["before"]
                        )
                    ),
                    "Manager update differs from its reviewed plan"
                );
                if (OperatingSystem.IsMacOS())
                {
                    ManagerBundle.Prepare(root, staging, intent["assets"]!.AsObject(), token);
                }
            }
            var snapshotPaths = RecoverySnapshot.Paths(
                root,
                journal.BeforePackages,
                journal.AfterPackages,
                selected,
                intent["assets"]!
                    .AsObject()
                    .Select(asset =>
                        Path.GetRelativePath(root, journal.Target(asset.Key)).Replace('\\', '/')
                    ),
                token
            );
            // Recheck actual allocations immediately before making backups. The
            // reviewed publisher sizes may understate modified installed files.
            DiskSpace.RequireEnough(
                DiskSpace.Assess([
                    new SpaceRequest(
                        "Interrupted-operation recovery backup",
                        Path.GetDirectoryName(root)!,
                        checked(
                            RecoverySnapshot.StorageBytes(root, snapshotPaths, token)
                            + Bounded(intent).LongLength
                        )
                    ),
                ])
            );
            intent["snapshot_sha256"] = RecoverySnapshot.Create(
                root,
                staging,
                snapshotPaths,
                token
            );
            Save(journal.FilePath(IntentName), intent);
            token.ThrowIfCancellationRequested();
            // Publish only a complete prepared record. A crash during staging
            // cannot have invoked Qt and leaves no ambiguous active transaction.
            DurableFile.Move(staging, active);
            var ready = new OperationJournal(root, active, intent, before, after);
            Checkpoint?.Invoke("prepared");
            return ready;
        }
        catch
        {
            // Never delete an active record after a publication/barrier failure.
            // Only this invocation's unpublished, flat staging files are removed.
            if (Directory.Exists(staging))
                RemoveKnown(staging, intent["snapshot_sha256"]?.GetValue<string>());
            throw;
        }
    }

    public void Start()
    {
        VerifyPrepared();
        RunningApplications.RequireClosed(root, BeforePackages, AfterPackages, Selected);
        RecoverySnapshot.VerifySaved(directory, Files.Text(intent["snapshot_sha256"]));
        started = true; // A failed barrier must preserve the evidence conservatively.
        Save(FilePath("started.json"), new JsonObject { ["intent"] = identity });
        Checkpoint?.Invoke("started");
    }

    public void Complete()
    {
        Archive.Require(started, "Cannot complete an operation that was not started");
        Archive.Require(
            JsonNode.DeepEquals(Files.Json(Files.Inventory(root)), after["inventory"]),
            "Qt inventory differs from the approved package set"
        );
        RecoveryFiles.VerifyQtMaintenance(root);
        MavenArtifacts.Reconcile(
            root,
            BeforePackages,
            AfterPackages,
            Affected,
            RecoverySnapshot.ClaimedFileRestorer(
                root,
                directory,
                Files.Text(intent["snapshot_sha256"])
            ),
            Checkpoint
        );
        Checkpoint?.Invoke("maven-reconciled");
        RecoveryFiles.VerifyInstalled(root, AfterPackages, Selected);
        Checkpoint?.Invoke("worker-unrecorded");
        Save(
            FilePath("completed.json"),
            new JsonObject
            {
                ["intent"] = identity,
                ["files"] = RecoveryFiles.Fingerprint(root, Affected),
                ["qt"] = RecoveryFiles.QtFingerprint(root),
                ["registration"] = QtRegistration.Completed(
                    root,
                    before is null,
                    intent["before_registration"]
                ),
            }
        );
        Checkpoint?.Invoke("completed");
    }

    void VerifyCompletion()
    {
        InstallationCompatibilityLink.Require(root, before, after);
        var beginning = Load(FilePath("started.json"));
        var completion = Load(FilePath("completed.json"));
        Archive.Require(
            beginning.Count == 1
                && Files.Text(beginning["intent"]) == identity
                && completion.Count == 4
                && Files.Text(completion["intent"]) == identity,
            "Completion receipt does not belong to this operation"
        );
        Archive.Require(
            JsonNode.DeepEquals(Files.Json(Files.Inventory(root)), after["inventory"]),
            "Recovery inventory changed after Qt completed"
        );
        RecoveryFiles.VerifyQtMaintenance(root);
        RecoveryFiles.VerifyInstalled(root, AfterPackages, Selected);
        Archive.Require(
            Files.Text(completion["files"]) == RecoveryFiles.Fingerprint(root, Affected)
                && Files.Text(completion["qt"]) == RecoveryFiles.QtFingerprint(root),
            "Installed files or maintenance data changed after completion"
        );
        MaintenanceRegistration.VerifyProgress(
            root,
            completion["registration"],
            QtRegistration.Completed(root, before is null, intent["before_registration"])
        );
        Archive.Require(
            StateHash == intent["before_sha256"]?.GetValue<string>()
                || StateHash == Files.Text(intent["after_sha256"]),
            "Manager state changed after the interrupted operation"
        );
        foreach (var (name, value) in intent["assets"]!.AsObject())
        {
            var asset = value!.AsObject();
            Archive.Require(asset.Count == 2, "Invalid staged maintenance asset");
            RecoveryFiles.Verify(FilePath(name), asset["record"]!);
            var actual = RecoveryFiles.Record(Target(name));
            Archive.Require(
                JsonNode.DeepEquals(actual, asset["before"])
                    || JsonNode.DeepEquals(actual, asset["record"]),
                "A retained maintenance file changed after interruption: " + name
            );
        }
    }

    public void Commit()
    {
        VerifyCompletion();
        if (OperatingSystem.IsMacOS() && Files.Text(intent["command"]) == "update-manager")
        {
            ManagerBundle.Commit(root, directory, intent["assets"]!.AsObject());
        }
        foreach (var (name, asset) in intent["assets"]!.AsObject())
        {
            var record = asset!["record"]!;
            if (!JsonNode.DeepEquals(RecoveryFiles.Record(Target(name)), record))
                Copy(FilePath(name), Target(name), record, CancellationToken.None);
            Checkpoint?.Invoke("saved-" + name);
        }
        // Publish only after the independently staged public application exists.
        // The completed receipt authorizes exactly the fixed sequence of values;
        // a crash after any write can resume without adopting unrelated edits.
        MaintenanceRegistration.Publish(
            root,
            Load(FilePath("completed.json"))["registration"],
            point => Checkpoint?.Invoke(point)
        );
        InstallationCompatibilityLink.Publish(root, before, after, point =>
            Checkpoint?.Invoke(point)
        );
        var bytes = ReadStateBytes("after.json", Files.Text(intent["after_sha256"]));
        DurableFile.Write(StatePath, bytes);
        Checkpoint?.Invoke("state-saved");
        Retire();
    }

    void Retire()
    {
        // Atomically stop advertising a pending transaction only after state is
        // committed. A crash during garbage collection cannot block maintenance.
        RecoveryFiles.Directory(directory);
        var completed = Location(root) + ".done-" + Guid.NewGuid().ToString("N");
        DurableFile.Move(directory, completed);
        retired = true;
        RemoveKnown(completed, Files.Text(intent["snapshot_sha256"]));
    }

    static void RemoveKnown(string directory, string? snapshotHash = null)
    {
        RecoveryFiles.Directory(directory);
        if (OperatingSystem.IsMacOS())
        {
            try
            {
                ManagerBundle.RemoveStaged(directory);
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
        if (snapshotHash is not null)
        {
            try
            {
                RecoverySnapshot.Remove(directory, snapshotHash);
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
        // Do not recurse or delete unknown entries left by another actor.
        foreach (
            var name in new[]
            {
                IntentName,
                "before.json",
                "after.json",
                "started.json",
                "completed.json",
                "application",
                "plist",
                "mac-icon",
                "mac-signature",
                "mac-ticket",
                "bundle",
            }
        )
        {
            var path = Path.Combine(directory, name);
            try
            {
                if (
                    RecoveryFiles.Attributes(path) is { } attributes
                    && (attributes & (FileAttributes.ReparsePoint | FileAttributes.Directory)) == 0
                )
                    File.Delete(path);
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
        try
        {
            Directory.Delete(directory);
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    byte[] ReadStateBytes(string name, string hash)
    {
        var path = FilePath(name);
        Files.RejectLink(path);
        var bytes = Storage.ReadBounded(path, InstallationState.Limit, "staged installation state");
        Archive.Require(Storage.Hash(bytes) == hash, "Corrupt staged installation state");
        return bytes;
    }

    static OperationJournal Open(string root, JsonObject binding)
    {
        var location = Location(root);
        RecoveryFiles.Directory(location);
        var intent = Load(RecoveryFiles.Under(location, IntentName));
        Archive.Require(
            intent["proof_version"]?.GetValue<int>() == ProofVersion,
            "Unsupported recovery proof version; preserve the journal for repair"
        );
        Archive.Require(
            intent.Count == (intent.ContainsKey("reviewed") ? 15 : 14)
                && Files.Text(intent["root"]) == root
                && JsonNode.DeepEquals(intent["binding"], binding)
                && Guid.TryParseExact(Files.Text(intent["id"]), "N", out _)
                && Files.Text(intent["command"])
                    is "install"
                        or "update"
                        or "remove"
                        or "uninstall"
                        or "update-manager",
            "Operation record belongs to a different installation or trust scope"
        );
        Archive.Require(
            intent["selected"] is JsonArray selection
                && selection.Count <= 4096
                && selection.Select(Files.Text).Distinct(StringComparer.Ordinal).Count()
                    == selection.Count,
            "Invalid recovery selection"
        );
        if (intent.ContainsKey("reviewed"))
        {
            Archive.Require(
                Files.Text(intent["command"]) is "install" or "update"
                    && intent["reviewed"] is JsonArray reviewed
                    && reviewed.Count <= 4096
                    && reviewed.Select(Files.Text).Distinct(StringComparer.Ordinal).Count()
                        == reviewed.Count
                    && !intent["selected"]!
                        .AsArray()
                        .Select(Files.Text)
                        .Except(reviewed.Select(Files.Text))
                        .Any(),
                "Invalid reviewed recovery selection"
            );
        }
        var partial = new OperationJournal(root, location, intent, null, new JsonObject());
        var after = Storage.Object(
            partial.ReadStateBytes("after.json", Files.Text(intent["after_sha256"]))
        );
        var before = intent["before_sha256"] is null
            ? null
            : Storage.Object(
                partial.ReadStateBytes("before.json", Files.Text(intent["before_sha256"]))
            );
        Archive.Require(
            JsonNode.DeepEquals(after["binding"], binding)
                && (before is null || JsonNode.DeepEquals(before["binding"], binding)),
            "Staged state has another trust scope"
        );
        var journal = new OperationJournal(root, location, intent, before, after);
        if (Files.Text(intent["command"]) == "update-manager")
        {
            ManagerMaintenance.RequireStateChange(before, after, journal.Selected, null);
        }
        var plan =
            Files.Text(intent["command"]) == "update-manager"
                ? ManagerMaintenance.Plan(
                    root,
                    before!,
                    after[ManagerMaintenance.StateKey]!.AsObject(),
                    intent["assets"]!["application"]!["before"]
                )
                : PlanPreview.Create(
                    root,
                    Files.Text(intent["command"]),
                    journal.BeforePackages,
                    journal.AfterPackages,
                    intent["reviewed"]?.AsArray().Select(Files.Text) ?? journal.Selected,
                    after["registry"]
                );
        Archive.Require(
            Files.Text(plan["plan_id"]) == Files.Text(intent["plan_id"]),
            "Staged state differs from the approved plan"
        );
        if (intent["reviewed"] is not null)
        {
            var changed = plan["changes"]!
                .AsArray()
                .Where(c => Files.Text(c!["action"]) != "keep")
                .Select(c => Files.Text(c!["id"]));
            Archive.Require(
                changed.ToHashSet(StringComparer.Ordinal).SetEquals(journal.Selected),
                "Recovery selection differs from the approved changes"
            );
        }
        foreach (var (name, _) in intent["assets"]!.AsObject())
            _ = journal.Target(name);
        RecoverySnapshot.VerifySaved(location, Files.Text(intent["snapshot_sha256"]));
        QtRegistration.Validate(root, intent["before_registration"], before is null);
        InstallationCompatibilityLink.Require(root, before, after);
        return journal;
    }

    public static void Guard(string root)
    {
        if (Exists(root))
            throw new RecoveryRequiredException(root);
    }

    void VerifyPrepared()
    {
        Archive.Require(
            RecoveryFiles.Attributes(FilePath("started.json")) is null
                && RecoveryFiles.Attributes(FilePath("completed.json")) is null,
            "Package mutation may have started"
        );
        VerifyOriginalState();
    }

    void VerifyUnchangedStarted()
    {
        var beginning = Load(FilePath("started.json"));
        Archive.Require(
            beginning.Count == 1
                && Files.Text(beginning["intent"]) == identity
                && RecoveryFiles.Attributes(FilePath("completed.json")) is null,
            "Started operation does not have intact recovery evidence"
        );
        VerifyOriginalState();
    }

    void VerifyOriginalState()
    {
        QtRegistration.VerifyPrepared(root, before is null, intent["before_registration"]);
        RecoverySnapshot.VerifyOriginal(root, directory, Files.Text(intent["snapshot_sha256"]));
        Archive.Require(
            StateHash == intent["before_sha256"]?.GetValue<string>()
                && RecoveryFiles.Fingerprint(root, Affected) == Files.Text(intent["before_files"])
                && RecoveryFiles.QtFingerprint(root) == Files.Text(intent["before_qt"]),
            "Installation changed after operation preparation"
        );
        foreach (var (name, asset) in intent["assets"]!.AsObject())
            Archive.Require(
                JsonNode.DeepEquals(RecoveryFiles.Record(Target(name)), asset!["before"]),
                "A maintenance file changed after operation preparation"
            );
    }

    public static JsonObject Inspect(string root, JsonObject binding)
    {
        if (!Exists(root))
            return new JsonObject
            {
                ["status"] = "ok",
                ["pending"] = false,
                ["installation"] = root,
            };
        try
        {
            return InspectPending(root, binding);
        }
        catch (Exception error)
            when (error
                    is IOException
                        or UnauthorizedAccessException
                        or System.Text.Json.JsonException
                        or InvalidOperationException
                        or ArgumentException
                        or FormatException
            )
        {
            // Malformed local bookkeeping is evidence to preserve, never permission
            // to bypass recovery or select a write path from partially parsed data.
            return new JsonObject
            {
                ["status"] = "ok",
                ["pending"] = true,
                ["installation"] = root,
                ["operation"] = "unknown",
                ["phase"] = "invalid-record",
                ["action"] = "none",
                ["can_finish"] = false,
                ["can_recover"] = false,
                ["message"] = "The saved operation could not be verified: " + error.Message,
            };
        }
    }

    static JsonObject InspectPending(string root, JsonObject binding)
    {
        var journal = Open(root, binding);
        var complete = RecoveryFiles.Attributes(journal.FilePath("completed.json")) is not null;
        var prepared =
            !complete && RecoveryFiles.Attributes(journal.FilePath("started.json")) is null;
        string? failure = null;
        bool originalIntact = false;
        JsonObject? rollback = null;
        try
        {
            if (complete)
                journal.VerifyCompletion();
            else if (prepared)
                journal.VerifyPrepared();
            else
            {
                // A start marker is not proof of mutation or rollback. The whole
                // saved preimage must match, including user-edited file contents,
                // metadata, Qt state, retained assets and Windows registration.
                if (RecoveryFiles.Attributes(journal.FilePath("restoring.json")) is not null)
                    rollback = journal.RollbackPlan();
                else
                {
                    journal.VerifyUnchangedStarted();
                    originalIntact = true;
                }
            }
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            failure = error.Message;
        }
        if (failure is not null && !complete && !prepared)
        {
            try
            {
                rollback = journal.RollbackPlan();
                failure = null;
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException)
            {
                failure = error.Message;
            }
        }
        var recoveryId = Storage.Hash(
            Archive.Canonical(
                new JsonObject
                {
                    ["intent"] = journal.identity,
                    ["started"] = RecoveryFiles.Record(journal.FilePath("started.json")),
                    ["restoring"] = RecoveryFiles.Record(journal.FilePath("restoring.json")),
                    ["receipt"] = complete
                        ? RecoveryFiles.Record(journal.FilePath("completed.json"))
                        : null,
                    ["state"] = journal.StateHash,
                    ["rollback"] = rollback is null
                        ? null
                        : Storage.Hash(Archive.Canonical(rollback)),
                }
            )
        );
        return new JsonObject
        {
            ["status"] = "ok",
            ["pending"] = true,
            ["installation"] = root,
            ["operation"] = journal.intent["command"]!.DeepClone(),
            ["plan_id"] = recoveryId,
            ["can_finish"] = complete && failure is null,
            ["can_recover"] =
                (complete || prepared || originalIntact || rollback is not null) && failure is null,
            ["running_applications"] = rollback?["running_applications"]?.DeepClone()
                ?? new JsonArray(),
            ["storage"] = rollback is null ? null : journal.RollbackStorage(rollback),
            ["preserves_interrupted_files"] = rollback is not null,
            ["rollback_id"] = rollback is null ? null : Storage.Hash(Archive.Canonical(rollback)),
            ["action"] =
                failure is not null ? "none"
                : complete ? "finish"
                : rollback is not null ? "rollback"
                : prepared || originalIntact ? "discard"
                : "none",
            ["phase"] =
                complete ? "worker-completed"
                : originalIntact ? "original-intact"
                : RecoveryFiles.Attributes(journal.FilePath("started.json")) is null ? "prepared"
                : "interrupted",
            ["message"] = failure
                ?? (
                    complete
                        ? "Qt completed. Verified maintenance files and manager state can be saved without changing packages."
                    : prepared
                        ? "No package mutation began. Verified preparation records can be cleared without changing the installation."
                    : rollback is not null
                        ? "Restore the verified pre-operation installation. Preserve interrupted files in a recovery archive and retain unrelated user files."
                    : originalIntact
                        ? "The installation matches its verified pre-operation snapshot. The saved operation can be cleared without changing installed files."
                    : "Completion is unproven. Preserve the installation and operation record for repair; matching component versions alone are insufficient."
                ),
        };
    }

    public static JsonObject Recover(
        string root,
        JsonObject binding,
        string? expected,
        bool confirmed,
        OperationControl control
    ) =>
        RecoverAsync(root, binding, expected, confirmed, control, [], _ => { })
            .GetAwaiter()
            .GetResult();

    public static async Task<JsonObject> RecoverAsync(
        string root,
        JsonObject binding,
        string? expected,
        bool confirmed,
        OperationControl control,
        IEnumerable<string> closeApplications,
        Action<string> log
    )
    {
        var status = Inspect(root, binding);
        Archive.Require(
            status["pending"]!.GetValue<bool>() && status["can_recover"]!.GetValue<bool>(),
            "The interrupted operation cannot be recovered safely"
        );
        Archive.Require(
            confirmed && expected is not null && expected == Files.Text(status["plan_id"]),
            "Review recovery-status and pass its plan_id with --expected-plan and --confirm-recovery"
        );
        var journal = Open(root, binding);
        string action = Files.Text(status["action"]);
        string? archive = null;
        if (action == "rollback")
        {
            var plan = journal.RollbackPlan();
            Archive.Require(
                Storage.Hash(Archive.Canonical(plan)) == Files.Text(status["rollback_id"]),
                "Installation changed after rollback review"
            );
            archive = await journal.Rollback(plan, closeApplications, log, control);
        }
        else
        {
            Archive.Require(
                !closeApplications.Any(),
                "Application shutdown approval is only used for rollback"
            );
            bool discard = action == "discard";
            if (discard)
            {
                if (Files.Text(status["phase"]) == "original-intact")
                    journal.VerifyUnchangedStarted();
                else
                    journal.VerifyPrepared();
            }
            else
                journal.VerifyCompletion();
            control.BeginApply();
            control.Stage(OperationStage.SavingInstallation);
            if (discard)
                journal.Retire();
            else
                journal.Commit();
        }
        return new JsonObject
        {
            ["status"] = "ok",
            ["installation"] = root,
            ["inventory"] = Files.Json(Files.Inventory(root)),
            ["recovered"] = true,
            ["action"] = action,
            ["recovery_archive"] = archive,
        };
    }

    public void Dispose()
    {
        if (started || retired)
            return;
        // Normal preparation cancellation can discard its staging only while the
        // original state, package bytes and Qt data still match the snapshot.
        VerifyPrepared();
        Retire();
    }
}
