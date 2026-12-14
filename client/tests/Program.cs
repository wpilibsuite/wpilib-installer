using System.Text.Json.Nodes;
using Wpilib.Installer;

if (args.FirstOrDefault() == "--post-quantum-tests")
{
    await PostQuantumTests.Run(args[1]);
    return;
}

if (args.FirstOrDefault() == "--online-catalog-tests")
{
    await OnlineCatalogTests.Run();
    return;
}

if (args.FirstOrDefault() == "--maven-artifact-tests")
{
    MavenArtifactsTests.Run();
    return;
}
if (args.FirstOrDefault() == "--maven-metadata-tests")
{
    MavenMetadataTests.Run();
    return;
}
if (args.FirstOrDefault() == "--maven-metadata-probe")
{
    var response = MavenMetadata.Refresh(
        Path.GetFullPath(args[1]),
        new JsonObject(),
        args.Contains("--replace")
    );
    Console.WriteLine(response.ToJsonString());
    return;
}

if (args.FirstOrDefault() == "--workload-selection-tests")
{
    WorkloadSelectionTests.Run();
    return;
}

if (args.FirstOrDefault() == "--download-progress-tests")
{
    OperationProgressTests.Run();
    await DownloadTests.Run();
    await CancellationTests.Run();
    return;
}

if (args.FirstOrDefault() == "--disk-space-tests")
{
    DiskSpaceTests.Run();
    return;
}

if (args.FirstOrDefault() == "--linux-sandbox-tests")
{
    LinuxSandboxPolicyTests.Run(args.Length == 2 ? args[1] : null);
    await LinuxSandboxSetupTests.Run();
    return;
}
if (args.FirstOrDefault() == "--manager-update-probe")
{
    try
    {
        var source = Storage.Object(args[1]);
        bool managerCached = args[3] == "cache";
        var managerCatalog = await ManagerUpdates.Discover(
            source,
            args[2],
            managerCached,
            Console.Error.WriteLine
        );
        string archive = args[4] + ".zip";
        await ManagerUpdates.Download(
            source,
            managerCatalog,
            args[2],
            archive,
            managerCached,
            Console.Error.WriteLine
        );
        string application = ManagerUpdates.Stage(
            source,
            managerCatalog.Value.AsObject(),
            archive,
            args[4]
        );
        Console.WriteLine(
            new JsonObject
            {
                ["status"] = managerCatalog.Status,
                ["sequence"] = managerCatalog.Value["sequence"]!.DeepClone(),
                ["sha256"] = Files.Hash(application),
            }.ToJsonString()
        );
    }
    catch (Exception error)
    {
        Console.Error.WriteLine(error.Message);
        Environment.ExitCode = 1;
    }
    return;
}
if (args.FirstOrDefault() == "--manager-update-tests")
{
    ManagerUpdateTests.Run();
    return;
}
if (args.FirstOrDefault() == "--installation-lease")
{
    Environment.ExitCode = await InstallationLeaseTests.Probe(args);
    return;
}
if (args.FirstOrDefault() == "--shortcut-tests")
{
    ShortcutTests.Run();
    return;
}
if (args.FirstOrDefault() == "--running-application-description")
{
    Console.WriteLine(
        RunningApplications
            .Describe(args[1], Storage.Object(args[2]), new JsonObject(), ["tool"])
            .ToJsonString()
    );
    return;
}
if (args.FirstOrDefault() == "--gradle-daemon-probe")
{
    await GradleDaemonProbe.Run(args[1], args[2]);
    return;
}
if (args.FirstOrDefault() == "--running-applications-tests")
{
    RunningApplicationsTests.Run();
    return;
}
if (args.FirstOrDefault() == "--installation-lease-tests")
{
    await InstallationLeaseTests.Run();
    return;
}

if (args.FirstOrDefault() == "--coordinator-tests")
{
    await CoordinatorTests.Run();
    return;
}

if (args.FirstOrDefault() == "--external-asset-tests")
{
    await ExternalAssetTests.Run();
    RetryTests.Run();
    return;
}

if (args.FirstOrDefault() == "--coordinator-process")
{
    Environment.ExitCode = await CoordinatorProcessTests.Probe(args);
    return;
}
if (args.FirstOrDefault() == "--coordinator-process-tests")
{
    await CoordinatorProcessTests.Run();
    return;
}

if (args.FirstOrDefault() == "--qt-settings-tests")
{
    QtSavedVariablesTests.Run(args.Skip(1).FirstOrDefault());
    return;
}

if (args.FirstOrDefault() == "--recovery-registration-tests")
{
    RecoveryRegistrationTests.Run();
    return;
}

if (args.FirstOrDefault() == "--recovery-structure-tests")
{
    RecoveryStructureTests.Run();
    return;
}

if (args.FirstOrDefault() == "--recovery-copy-tests")
{
    RecoveryCopyTests.Run();
    return;
}

if (args.FirstOrDefault() == "--mac-metadata-tests")
{
    MacManagerAssetsTests.Run();
    MacMetadataTests.Run();
    return;
}

if (args.FirstOrDefault() == "--recovery-tests")
{
    MaintenanceEntryTests.Run();
    QtSavedVariablesTests.Run();
    RecoveryRegistrationTests.Run();
    RecoveryStructureTests.Run();
    RecoverySnapshotTests.Run();
    MacManagerAssetsTests.Run();
    MacMetadataTests.Run();
    OperationJournalTests.Run();
    return;
}

if (args.FirstOrDefault() == "--recovery-registration-identity")
{
    var identity = QtRegistration.SavedIdentity(Path.GetFullPath(args[1]));
    Console.WriteLine(
        new JsonObject
        {
            ["product_uuid"] = identity.ProductId.ToString("B"),
            ["all_users"] = identity.AllUsers,
        }.ToJsonString()
    );
    return;
}

if (args.FirstOrDefault() == "--recovery-operation")
{
    // Development-only fault driver: the shipped application has no injection hook.
    var assets = Path.GetFullPath(args[1]);
    Installation.Resource = name => File.OpenRead(Path.Combine(assets, name));
    Environment.SetEnvironmentVariable("WPILIB_MANAGER_APPLICATION", Path.GetFullPath(args[2]));
    var checkpoint = args[3];
    var marker = args[4];
    OperationJournal.Checkpoint = point =>
    {
        if (point != checkpoint)
            return;
        File.WriteAllText(marker, point);
        Thread.Sleep(Timeout.Infinite); // The harness terminates only its owned process.
    };
    var request = Request.Parse(args[5..]);
    if (checkpoint == "qt-partial")
    {
        OperationJournal.WorkerStarted = worker =>
        {
            // This strong Process reference owns the actual worker we just
            // started. No persisted PID or unrelated process can be targeted.
            var root = Path.GetFullPath(request.Root!);
            var directory = Path.Combine(
                Path.GetDirectoryName(root)!,
                "." + Path.GetFileName(root) + ".operation"
            );
            var snapshot = Storage.Object(Path.Combine(directory, "snapshot.json"))[
                "entries"
            ]!.AsObject();
            var intent = Storage.Object(Path.Combine(directory, "intent.json"))["body"]!;
            var after = Storage.Object(Path.Combine(directory, "after.json"))[
                "packages"
            ]!.AsObject();
            var beforePath = Path.Combine(directory, "before.json");
            var before = File.Exists(beforePath)
                ? Storage.Object(beforePath)["packages"]!.AsObject()
                : new JsonObject();
            var names = RecoveryFiles
                .Affected(before, after, intent["selected"]!.AsArray().Select(Files.Text))
                .ToArray();
            void Missed(bool changed)
            {
                DurableFile.Write(
                    Path.ChangeExtension(marker, ".missed.json"),
                    Archive.Canonical(
                        new JsonObject
                        {
                            ["worker_finished"] = true,
                            ["owned_change_observed"] = changed,
                        }
                    )
                );
                Thread.Sleep(Timeout.Infinite);
            }
            bool observedChange = false;
            var deadline = System.Diagnostics.Stopwatch.StartNew();
            while (deadline.Elapsed < TimeSpan.FromSeconds(60) && !worker.HasExited)
            {
                foreach (string name in names)
                {
                    bool changed;
                    try
                    {
                        var current = RecoveryFiles.Record(RecoveryFiles.Under(root, name));
                        var original = snapshot[name];
                        changed =
                            Files.Text(original?["kind"]) == "absent"
                                ? current is not null
                                : Files.Text(original?["kind"]) == "file"
                                    && (
                                        current is null
                                        || Files.Text(current["sha256"])
                                            != Files.Text(original?["record"]?["sha256"])
                                    );
                    }
                    catch (Exception error)
                        when (error is IOException or UnauthorizedAccessException)
                    {
                        // Windows can deny opens while Qt marks a file for
                        // deletion. Retry until bytes/absence are observable;
                        // an unreadable file alone is not mutation evidence.
                        continue;
                    }
                    observedChange |= changed;
                    if (!changed || worker.HasExited)
                        continue;
                    // Fixture Qt operations use extraction threads, not child
                    // commands. Tree enumeration can outlast this tiny update;
                    // terminate the directly owned worker immediately.
                    try
                    {
                        worker.Kill();
                    }
                    catch (InvalidOperationException)
                        when (worker.HasExited && worker.ExitCode == 0)
                    {
                        Missed(changed: true);
                    }
                    worker.WaitForExit();
                    if (worker.ExitCode == 0)
                        Missed(changed: true);
                    File.WriteAllText(
                        Path.ChangeExtension(marker, ".partial.json"),
                        new JsonObject
                        {
                            ["owned_path"] = name,
                            ["worker_exit_code"] = worker.ExitCode,
                            ["worker_was_running"] = true,
                        }.ToJsonString()
                    );
                    File.WriteAllText(marker, checkpoint);
                    Thread.Sleep(Timeout.Infinite);
                }
                Thread.Yield();
            }
            if (worker.HasExited && worker.ExitCode == 0)
                Missed(observedChange);
            throw new IOException(
                "Qt did not remain running after an observable owned-file mutation"
            );
        };
    }
    var result = await Installation.Execute(request, Console.Error.WriteLine);
    Console.WriteLine(result.ToJsonString());
    return;
}

if (args.FirstOrDefault() == "--mirror-tests")
{
    await PackageMirrorTests.Run();
    return;
}

if (args.FirstOrDefault() == "--tool-integration-tests")
{
    ToolIntegrationTests.Run();
    return;
}

if (args.FirstOrDefault() == "--editor-integration-tests")
{
    EditorIntegrationTests.Run();
    return;
}

if (args.FirstOrDefault() == "--prepare-editor-profile")
{
    var launch = EditorIntegration.Prepare(args[1], InstallationState.Read(args[2]), args[3]);
    Console.WriteLine(
        new JsonObject
        {
            ["executable"] = launch.FileName,
            ["java_home"] = launch.Environment["JAVA_HOME"],
            ["gradle_user_home"] = launch.Environment["GRADLE_USER_HOME"],
        }.ToJsonString()
    );
    return;
}

if (args.FirstOrDefault() == "--destination-tests")
{
    await InstallationDestinationTests.Run();
    return;
}

if (args.FirstOrDefault() == "--empty-removal-tests")
{
    await EmptyRemovalTests.Run();
    return;
}

// No test framework/runtime is shipped with the application. These focused core
// contract checks run before the native build and complement process-level tests.
static JsonObject Package(string text) =>
    new()
    {
        ["id"] = "org.example.sdk",
        ["name"] = "SDK",
        ["version"] = "1.0.0",
        ["owned_files"] = new JsonArray("sdk.txt"),
        ["licenses"] = new JsonArray(
            (JsonNode)new JsonObject { ["name"] = "Terms", ["text"] = text }
        ),
    };

static void Require(bool condition, string message)
{
    if (!condition)
        throw new Exception(message);
}

static void Reject(Action action, string message)
{
    try
    {
        action();
    }
    catch (IOException)
    {
        return;
    }
    throw new Exception(message);
}

{
    var baselineVersions = new Dictionary<string, string>
    {
        ["runtime"] = "1",
        ["sdk"] = "1",
        ["retired"] = "1",
    };
    var mixed = new PackagePlan(
        JsonNode
            .Parse(
                """{"runtime":{"version":"2"},"sdk":{"version":"2"},"retired":{"version":"1"},"tool":{"version":"1"}}"""
            )!
            .AsObject(),
        ["runtime", "sdk", "tool"],
        ["runtime", "sdk", "tool"]
    );
    var actual = new Dictionary<string, string>(baselineVersions)
    {
        ["runtime"] = "2",
        ["tool"] = "1",
    };
    Require(
        PackageWorker.RemainingUpgrades(baselineVersions, mixed, actual).SequenceEqual(["sdk"]),
        "Qt already upgraded the runtime while installing the tool"
    );
    actual["sdk"] = "2";
    Require(
        PackageWorker.RemainingUpgrades(baselineVersions, mixed, actual).Length == 0,
        "An empty Qt update would target all packages"
    );
    foreach (var id in actual.Keys)
    {
        var unexpected = new Dictionary<string, string>(actual) { [id] = "3" };
        Reject(
            () => PackageWorker.RemainingUpgrades(baselineVersions, mixed, unexpected),
            "Unapproved intermediate package version"
        );
    }
}
var package = Package("Original license terms");
LicenseMetadata.Validate(package["licenses"]);
LicenseMetadata.Validate(null);
LicenseMetadata.Validate(Package("Upstream page\fbreak")["licenses"]);
var packages = new JsonObject { ["org.example.sdk"] = package };
var catalog = new JsonObject
{
    ["registry_id"] = "test",
    ["registry_revision"] = 1,
    ["registry_sha256"] = "trusted-catalog",
    ["status"] = "verified-online",
};
var plan = PlanPreview.Create(
    "/installation",
    "install",
    new JsonObject(),
    packages,
    ["org.example.sdk"],
    catalog
);
Require(plan["licenses"]!.AsArray().Count == 1, "Plan must include the selected terms");
Require(
    Files.Text(plan["licenses"]![0]!["text"]) == "Original license terms",
    "Text changed during review"
);
Require(
    plan["licenses"]![0]!["available"]!.GetValue<bool>(),
    "New metadata must be available for review"
);
var originalId = Files.Text(plan["plan_id"]);
catalog["status"] = "verified-cache";
var cached = PlanPreview.Create(
    "/installation",
    "install",
    new JsonObject(),
    packages,
    ["org.example.sdk"],
    catalog
);
Require(Files.Text(cached["plan_id"]) == originalId, "Cache diagnostics changed approval");
package["licenses"]![0]!["text"] = "Changed license terms";
var changed = PlanPreview.Create(
    "/installation",
    "install",
    new JsonObject(),
    packages,
    ["org.example.sdk"],
    catalog
);
Reject(
    () => PlanPreview.RequireApproval(changed, originalId),
    "Changed terms reused an approved plan"
);
package.Remove("licenses");
var archived = LicenseMetadata.ForReview(packages, ["org.example.sdk"]);
Require(!archived[0]!["available"]!.GetValue<bool>(), "Missing archived text must be explicit");
Require(
    Files.Text(archived[0]!["text"]).Contains("does not include inline license text"),
    "Missing terms need clear explanation"
);

foreach (
    var invalid in new JsonNode[]
    {
        new JsonObject(),
        new JsonArray((JsonNode)new JsonObject { ["name"] = "Terms", ["text"] = "" }),
        new JsonArray(
            (JsonNode)
                new JsonObject
                {
                    ["name"] = "Terms",
                    ["text"] = "x",
                    ["markup"] = true,
                }
        ),
        new JsonArray(
            (JsonNode)
                new JsonObject { ["name"] = "Terms", ["text"] = new string('x', 256 * 1024 + 1) }
        ),
        new JsonArray((JsonNode)new JsonObject { ["name"] = "Terms", ["text"] = "hidden\0terms" }),
        new JsonArray(
            (JsonNode)new JsonObject { ["name"] = new string('é', 513), ["text"] = "Terms" }
        ),
        new JsonArray((JsonNode)new JsonObject { ["name"] = "Terms", ["text"] = "\ud800" }),
    }
)
{
    Reject(() => LicenseMetadata.Validate(invalid), "Invalid license metadata was accepted");
}
var tooMany = new JsonArray();
for (int i = 0; i < 257; i++)
    tooMany.Add((JsonNode)new JsonObject { ["name"] = "Terms", ["text"] = "Text" });
Reject(() => LicenseMetadata.Validate(tooMany), "Too many notices were accepted");
var tooLarge = new JsonArray();
for (int i = 0; i < 9; i++)
    tooLarge.Add(
        (JsonNode)new JsonObject { ["name"] = "Terms", ["text"] = new string('x', 256 * 1024) }
    );
Reject(() => LicenseMetadata.Validate(tooLarge), "Combined notice limit was ignored");
Console.WriteLine("Passed core plan approval and license contract checks");

// Both implementations consume these vectors so boundary semantics cannot drift.
var vectors = JsonNode.Parse(
    File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "dependencies.json"))
)!;
foreach (var item in vectors["valid"]!.AsArray())
{
    Require(
        Dependencies.Satisfies(Files.Text(item!["actual"]), item["constraint"])
            == item["satisfies"]!.GetValue<bool>(),
        "Dependency boundary mismatch"
    );
    var map = new JsonObject { ["org.example.runtime"] = item["constraint"]!.DeepClone() };
    Require(
        Dependencies.QtExpressions(map).SequenceEqual(item["qt"]!.AsArray().Select(Files.Text)),
        "Qt dependency expression mismatch"
    );
}
foreach (var invalid in vectors["invalid"]!.AsArray())
    Reject(() => Dependencies.Bounds(invalid), "Invalid dependency constraint was accepted");

static JsonObject Runtime(string version) =>
    new()
    {
        ["id"] = "org.example.runtime",
        ["version"] = version,
        ["owned_files"] = new JsonArray("runtime.txt"),
    };
var oldApp = Package("Terms");
oldApp["dependencies"] = new JsonObject
{
    ["org.example.runtime"] = new JsonObject { ["exact"] = "1" },
};
var installed = new JsonObject
{
    ["org.example.sdk"] = oldApp,
    ["org.example.runtime"] = Runtime("1"),
};
Bundle.ValidatePlan(installed);
installed["org.example.runtime"] = Runtime("2");
Reject(
    () => Bundle.ValidatePlan(installed),
    "Partial runtime upgrade broke an installed dependent"
);
oldApp["dependencies"]!["org.example.runtime"] = new JsonObject
{
    ["minimum"] = "2",
    ["maximum_exclusive"] = "3",
};
Bundle.ValidatePlan(installed);
Console.WriteLine("Passed shared dependency bounds and partial upgrade checks");

var selectionPackages = new JsonObject
{
    ["org.example.app"] = new JsonObject
    {
        ["dependencies"] = new JsonObject { ["org.example.runtime"] = "1" },
    },
    ["org.example.runtime"] = new JsonObject(),
    ["org.community.tool"] = new JsonObject(),
};
var profiles = new JsonObject
{
    ["new-use-case"] = new JsonArray("org.example.app", "org.community.tool"),
};
var selection = new PackageSelection(selectionPackages, []);
selection.ChooseProfile(profiles, "new-use-case");
Require(
    selection.Roots.SetEquals(["org.example.app", "org.community.tool"]),
    "Profile choices were not preserved"
);
Require(
    selection.Required.SetEquals(["org.example.runtime"]),
    "Required dependency not identified"
);
Reject(() => selection.Set("org.example.runtime", false), "Required package was deselected");
selection.Set("org.community.tool", false);
Require(selection.Roots.SetEquals(["org.example.app"]), "Customizing a profile lost other choices");
selection.Set("org.example.app", false);
Require(selection.Included.Count == 0, "Unused dependency remained selected");
selection.Set("org.community.tool", true);
Reject(
    () =>
        selection.ChooseProfile(new JsonObject { ["broken"] = new JsonArray("missing") }, "broken"),
    "Missing profile component was accepted"
);
Require(selection.Roots.SetEquals(["org.community.tool"]), "Rejected profile changed selection");
Require(
    PackageSelection
        .Expand(selectionPackages, ["org.example.app"])
        .SetEquals(["org.example.app", "org.example.runtime"]),
    "CLI/GUI closure differs"
);
Console.WriteLine("Passed editable profile and required dependency checks");

var workloadProfiles = new JsonObject
{
    ["java"] = new JsonArray("org.example.app"),
    ["cpp"] = new JsonArray("org.example.app", "org.example.runtime"),
    ["tools"] = new JsonArray("org.community.tool"),
};
string[] workloads = ["java", "cpp", "tools"];
for (int mask = 0; mask < 8; mask++)
{
    var names = workloads.Where((_, bit) => (mask & (1 << bit)) != 0).ToArray();
    selection.ChooseProfiles(workloadProfiles, names);
    Require(
        selection.Included.Contains("org.community.tool") == ((mask & 4) != 0),
        "Language workload silently selected tools"
    );
    Require(
        selection.Included.Contains("org.example.runtime") == ((mask & 3) != 0),
        "Combined workloads lost a shared dependency"
    );
}
selection.Set("org.community.tool", false);
Reject(
    () => selection.ChooseProfiles(workloadProfiles, ["java", "missing"]),
    "Invalid workload union was accepted"
);
Require(
    !selection.Roots.Contains("org.community.tool"),
    "Failed workload union reset customization"
);
Console.WriteLine("Passed all workload combinations and atomic profile union checks");

var pathTest = Path.Combine(Path.GetTempPath(), "wpilib-path-test-" + Guid.NewGuid().ToString("N"));
Directory.CreateDirectory(pathTest);
try
{
    var root = Path.Combine(pathTest, "installation");
    Directory.CreateDirectory(Path.Combine(root, "tools"));
    var pathPackage = new JsonObject
    {
        ["id"] = "org.example.tool",
        ["version"] = "1",
        ["owned_files"] = new JsonArray("tools/file.txt"),
        ["file_records"] = new JsonObject
        {
            ["tools/file.txt"] = new JsonObject { ["type"] = "file" },
        },
    };
    var planned = new JsonObject { ["org.example.tool"] = pathPackage };
    var file = Path.Combine(root, "tools/file.txt");
    File.WriteAllText(file, "User file");
    Reject(
        () => InstallationPaths.Check(root, new JsonObject(), planned, ["org.example.tool"]),
        "User-owned file was overwritten"
    );
    Require(File.ReadAllText(file) == "User file", "Preflight modified a user file");
    InstallationPaths.Check(root, planned, planned, ["org.example.tool"]);
    File.Delete(file);
    InstallationPaths.Check(root, new JsonObject(), planned, ["org.example.tool"]);
    Directory.CreateDirectory(file);
    Reject(
        () => InstallationPaths.Check(root, planned, planned, ["org.example.tool"]),
        "Directory replacing an owned file was accepted"
    );
    Directory.Delete(file);
    foreach (
        var name in new[]
        {
            ".wpilib-manager.json",
            "Components.xml",
            "installerResources/file",
            "InstallationLog.txt",
            "WPILib Manager.app/a",
        }
    )
        Reject(
            () => InstallationPaths.ValidateOwnedName(name),
            "Package was allowed to own manager state"
        );
    InstallationPaths.ValidateOwnedName("tools/network.xml");

    if (!OperatingSystem.IsWindows())
    {
        // Windows native lifecycle still tests user-file collisions. POSIX tests
        // additionally exercise real links without requiring Windows privileges.
        var outside = Path.Combine(pathTest, "outside");
        Directory.CreateDirectory(outside);
        File.WriteAllText(Path.Combine(outside, "file.txt"), "Outside data");
        Directory.Delete(Path.Combine(root, "tools"));
        Directory.CreateSymbolicLink(Path.Combine(root, "tools"), outside);
        Reject(
            () => InstallationPaths.Check(root, new JsonObject(), planned, ["org.example.tool"]),
            "Linked parent redirected extraction"
        );
        Require(
            File.ReadAllText(Path.Combine(outside, "file.txt")) == "Outside data",
            "Linked target changed"
        );
        Directory.Delete(Path.Combine(root, "tools"));
        Directory.CreateDirectory(Path.Combine(root, "tools"));
        File.CreateSymbolicLink(file, Path.Combine(outside, "file.txt"));
        Reject(
            () => InstallationPaths.Check(root, planned, planned, ["org.example.tool"]),
            "User-substituted link was accepted"
        );
        File.Delete(file);
        File.WriteAllText(Path.Combine(root, "tools/real.txt"), "Upstream file");
        File.CreateSymbolicLink(file, "real.txt");
        pathPackage["file_records"]!["tools/file.txt"] = new JsonObject
        {
            ["type"] = "symlink",
            ["target"] = "real.txt",
        };
        InstallationPaths.Check(root, planned, planned, ["org.example.tool"]);
    }
}
finally
{
    Directory.Delete(pathTest, true);
}
Console.WriteLine("Passed user-file and installation path preflight checks");

// Inline and referenced publisher catalogs must preserve the same rollback
// identity, while a different manifest at the same revision remains forbidden.
var inlineRelease = new JsonObject
{
    ["signed"] = new JsonObject { ["revision"] = 7L, ["publisher"] = "example" },
    ["signature"] = "fixture",
};
var inlineCatalog = new JsonObject { ["schema"] = 1, ["releases"] = new JsonArray(inlineRelease) };
var inlineIdentity = OnlinePackages.LatestIdentity(inlineCatalog);
var refCatalog = new JsonObject
{
    ["schema"] = 2,
    ["releases"] = new JsonArray(
        new JsonObject
        {
            ["revision"] = 7L,
            ["manifest"] = inlineIdentity["signed"]!["manifest"]!.DeepClone(),
        }
    ),
};

// Reparse numeric JSON exactly as the native metadata reader does.
refCatalog = Storage.Object(Archive.Canonical(refCatalog));
OnlinePackages.Monotonic(OnlinePackages.LatestIdentity(refCatalog), inlineIdentity);
OnlinePackages.Monotonic(inlineIdentity, OnlinePackages.LatestIdentity(refCatalog));
refCatalog["releases"]![0]!["manifest"]!["sha256"] = new string('a', 64);
Reject(
    () => OnlinePackages.Monotonic(OnlinePackages.LatestIdentity(refCatalog), inlineIdentity),
    "Manifest mutation reset the publisher rollback floor"
);
refCatalog["releases"]![0]!["manifest"]!["size"] = (long)Storage.Limit + 1;
Reject(
    () => OnlinePackages.LatestIdentity(refCatalog),
    "Oversized referenced manifest was accepted"
);
Console.WriteLine("Passed publisher catalog format continuity and reference bounds");

DiskSpaceTests.Run();
await DownloadTests.Run();
await PackageMirrorTests.Run();
OperationProgressTests.Run();
WorkloadSelectionTests.Run();
await NetworkTests.Run();
UiTextTests.Run();
MaintenanceEntryTests.Run();
await CancellationTests.Run();
RetryTests.Run();
CacheCleanupTests.Run();
PackageRemovalTests.Run();
await InstallationDestinationTests.Run();
EditorIntegrationTests.Run();
MavenMetadataTests.Run();
MavenArtifactsTests.Run();
LinuxSandboxPolicyTests.Run();
ToolIntegrationTests.Run();
ShortcutTests.Run();
RunningApplicationsTests.Run();
ManagerUpdateTests.Run();

InstallationStateTests.Run();
await ExternalAssetTests.Run();
await PerformanceContractTests.Run();

await InstallationLeaseTests.Run();

await CoordinatorTests.Run();

await CoordinatorProcessTests.Run();

MacMetadataTests.Run();
MacManagerAssetsTests.Run();
QtSavedVariablesTests.Run();
RecoveryRegistrationTests.Run();
RecoveryStructureTests.Run();
RecoverySnapshotTests.Run();
OperationJournalTests.Run();
