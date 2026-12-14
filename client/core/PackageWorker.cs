using System.Diagnostics;

namespace Wpilib.Installer;

internal static class PackageWorker
{
    // Qt install can also advance an installed dependency of a new component.
    // Each approved upgrade may be at its original or final version. Every
    // other component must already match the final inventory exactly.
    internal static string[] RemainingUpgrades(
        IReadOnlyDictionary<string, string> installed,
        PackagePlan plan,
        IReadOnlyDictionary<string, string> actual
    )
    {
        const string mismatch = "Unexpected intermediate Qt inventory";
        Archive.Require(actual.Count == plan.After.Count, mismatch);
        var pending = new List<string>();
        foreach (var (id, package) in plan.After)
        {
            Archive.Require(actual.TryGetValue(id, out var version), mismatch);
            if (version == Files.Text(package!["version"]))
                continue;
            Archive.Require(
                plan.Changes.Contains(id)
                    && installed.TryGetValue(id, out var prior)
                    && prior == version,
                mismatch
            );
            pending.Add(id);
        }
        return pending.ToArray();
    }

    internal static async Task Apply(
        InstallationLease gate,
        string root,
        bool fresh,
        SortedDictionary<string, string> installed,
        PackagePlan plan,
        IEnumerable<string> repositories,
        IEnumerable<string> registration,
        Action<string> log
    )
    {
        var additions = plan.Changes.Except(installed.Keys).ToArray();
        var upgrades = plan.Changes.Intersect(installed.Keys).ToArray();
        if (additions.Length > 0)
        {
            await Qt(gate, root, fresh, "install", additions, repositories, registration, log);
            if (upgrades.Length > 0)
            {
                upgrades = RemainingUpgrades(installed, plan, Files.Inventory(root));
                if (upgrades.Length > 0)
                    OperationJournal.Checkpoint?.Invoke("between-qt-operations");
            }
        }
        if (upgrades.Length > 0)
            await Qt(gate, root, false, "update", upgrades, repositories, registration, log);
    }

    static string QtExecutable(string path) =>
        path.EndsWith(".app", StringComparison.Ordinal)
            ? Directory.GetFiles(Path.Combine(path, "Contents/MacOS")).Single()
            : path;

    internal static async Task Qt(
        InstallationLease gate,
        string root,
        bool fresh,
        string command,
        IEnumerable<string> selected,
        IEnumerable<string> repositories,
        IEnumerable<string> registrationArguments,
        Action<string> log
    )
    {
        var worker = Path.Combine(
            Path.GetDirectoryName(root)!,
            "." + Path.GetFileName(root) + ".operation",
            "qt-worker"
        );
        // Keep abandoned worker files with their journal. Recovery retires the
        // whole journal, preserving evidence without blocking the next operation.
        RecoveryFiles.Directory(Path.GetDirectoryName(worker)!);
        Archive.Require(
            RecoveryFiles.Attributes(worker) is null
                && !Directory.Exists(worker)
                && !File.Exists(worker),
            "Private Qt workspace already exists; an interrupted operation may need cleanup"
        );
        if (OperatingSystem.IsWindows())
        {
            Directory.CreateDirectory(worker);
        }
        else
        {
            Directory.CreateDirectory(worker, (UnixFileMode)448);
        }
        try
        {
            // Only private, authenticated working indexes are changed. Retained
            // inventory is normalized after the journal has captured its preimage,
            // so old installations also get exact selections with verified rollback.
            foreach (var repository in repositories)
                QtComponentTree.Flatten(Path.Combine(repository, "Updates.xml"), "PackageUpdate");
            if (!fresh)
                QtComponentTree.Flatten(Path.Combine(root, "components.xml"), "Package");
            var engine = Installation.EnginePath(root);
            if (fresh)
            {
                using var archive = Installation.Resource("engine.zip")!;
                Files.Extract(archive, worker, true);
                engine = Path.Combine(
                    worker,
                    OperatingSystem.IsWindows() ? "engine.exe"
                        : OperatingSystem.IsMacOS() ? "engine.app"
                        : "engine"
                );
            }
            var start = new ProcessStartInfo(QtExecutable(engine))
            {
                UseShellExecute = false,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                CreateNoWindow = true,
            };
            var urls = string.Join(
                ',',
                repositories.Select(p =>
                    new Uri(Path.GetFullPath(p) + Path.DirectorySeparatorChar).AbsoluteUri
                )
            );
            foreach (
                var arg in new[]
                {
                    "--set-temp-repository",
                    urls,
                    "--cache-path",
                    Path.Combine(worker, "qt-cache"),
                    "--type",
                    "package",
                    "--accept-licenses",
                    "--accept-messages",
                    "--confirm-command",
                    "--root",
                    root,
                    command,
                }
            )
            {
                start.ArgumentList.Add(arg);
            }
            foreach (var id in selected.Order(StringComparer.Ordinal))
            {
                start.ArgumentList.Add(id);
            }
            // Supported Qt internal key/value arguments override saved variables
            // and keep registration scoped to the identity reserved in the journal.
            foreach (var argument in registrationArguments)
                start.ArgumentList.Add(argument);
            start.Environment["QT_QPA_PLATFORM"] = "offscreen";
            // Match Qt's temporary allocations to the filesystem in the estimate.
            using var temporary = new Workspace(worker);
            start.Environment["TMPDIR"] = temporary.Path;
            start.Environment["TMP"] = temporary.Path;
            start.Environment["TEMP"] = temporary.Path;
            if (OperatingSystem.IsLinux())
            {
                // Keep Qt's private libraries separate from Avalonia and host graphics.
                // This environment belongs only to the worker process.
                var runtime = Path.Combine(worker, "runtime");
                using var archive = Installation.Resource("runtime.zip")!;
                Files.Extract(archive, runtime, true);
                start.Environment["LD_LIBRARY_PATH"] = Path.Combine(runtime, "lib");
                start.Environment["FONTCONFIG_FILE"] = Path.Combine(runtime, "share/fonts.conf");
                start.Environment["FONTCONFIG_PATH"] = Path.Combine(runtime, "share");
            }
            log("Applying " + command + ": " + string.Join(", ", selected));
            using var process = gate.StartWorker(start);
            async Task Drain(StreamReader reader)
            {
                while (await reader.ReadLineAsync() is string line)
                {
                    log(line);
                }
            }
            var output = Drain(process.StandardOutput);
            var errors = Drain(process.StandardError);
            OperationJournal.WorkerStarted?.Invoke(process);
            await Task.WhenAll(output, errors, process.WaitForExitAsync());
            Archive.Require(
                process.ExitCode == 0,
                "Qt operation failed; previous bundle cache retained. Inspect the installation before retrying."
            );
            var shortData = Path.Combine(root, ".dat");
            if (File.Exists(shortData))
            {
                Files.CopyAtomic(shortData, Path.Combine(root, ".wpilib-engine.dat"));
                File.Delete(shortData);
            }
        }
        finally
        {
            try
            {
                Directory.Delete(worker, true);
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
    }
}
