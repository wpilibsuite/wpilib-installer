using System.Diagnostics;
using System.Text.Json.Nodes;
using Wpilib.Installer;

// Explicit native-input probe; never runs against an ordinary user profile.
internal static class GradleDaemonProbe
{
    internal static async Task Run(string root, string manifest)
    {
        root = Path.GetFullPath(root);
        string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        Archive.Require(
            File.Exists(Path.Combine(home, ".wpilib-disposable-test-home")),
            "A disposable test HOME is required"
        );
        var packages = Storage.Object(manifest);
        string cache = Path.Combine(home, ".gradle");
        string project = Path.Combine(home, "project");
        Directory.CreateDirectory(project);
        File.WriteAllText(
            Path.Combine(project, "settings.gradle"),
            "rootProject.name = 'shutdown-probe'\n"
        );
        File.WriteAllText(Path.Combine(project, "build.gradle"), "");
        var records = packages["org.wpilib.gradle"]!["file_records"]!.AsObject();
        string launcher = records
            .Select(p => p.Key)
            .Single(p => p.Contains("/lib/gradle-gradle-cli-main-") && p.EndsWith(".jar"));
        string agent = records
            .Select(p => p.Key)
            .Single(p =>
                p.Contains("/lib/agents/gradle-instrumentation-agent-") && p.EndsWith(".jar")
            );
        string java = Path.Combine(
            root,
            "jdk/25/bin/" + (OperatingSystem.IsWindows() ? "java.exe" : "java")
        );
        async Task Invoke(params string[] tail)
        {
            var start = new ProcessStartInfo(java)
            {
                UseShellExecute = false,
                WorkingDirectory = project,
            };
            foreach (
                string arg in new[]
                {
                    "-javaagent:" + Path.Combine(root, agent),
                    "-jar",
                    Path.Combine(root, launcher),
                    "--gradle-user-home",
                    cache,
                }.Concat(tail)
            )
                start.ArgumentList.Add(arg);
            start.Environment["JAVA_HOME"] = Path.Combine(root, "jdk", "25");
            using var process = Process.Start(start)!;
            await process.WaitForExitAsync().WaitAsync(TimeSpan.FromSeconds(90));
            Archive.Require(process.ExitCode == 0, "Native Gradle command failed");
        }
        try
        {
            await Invoke("--offline", "--daemon", "help");
            string[] selected = ["org.wpilib.gradle"];
            var active = RunningApplications.Describe(root, packages, new JsonObject(), selected);
            Archive.Require(active.Count > 0, "Gradle-only removal did not detect its Java daemon");
            bool refused = false;
            try
            {
                await RunningApplications.CloseApproved(
                    root,
                    packages,
                    new JsonObject(),
                    selected,
                    [],
                    Console.WriteLine,
                    CancellationToken.None
                );
            }
            catch (IOException)
            {
                refused = true;
            }
            Archive.Require(
                refused
                    && RunningApplications
                        .Describe(root, packages, new JsonObject(), selected)
                        .Count == active.Count,
                "A daemon was closed without review"
            );
            var messages = new List<string>();
            await RunningApplications.CloseApproved(
                root,
                packages,
                new JsonObject(),
                selected,
                active.Select(p => Files.Text(p!["token"])),
                messages.Add,
                CancellationToken.None
            );
            Archive.Require(
                messages.Any(m => m.StartsWith("Stopping reviewed Gradle daemons")),
                "Did not use graceful Gradle shutdown"
            );
            Archive.Require(
                RunningApplications.Describe(root, packages, new JsonObject(), selected).Count == 0,
                "Approved Gradle daemon remains alive"
            );
            ShellIntegration.Refresh(root, packages, "2027", home);
            foreach (string kind in new[] { "wrapper", "permwrapper" })
                Archive.Require(
                    Directory
                        .GetFiles(
                            Path.Combine(cache, kind),
                            "gradle-*-bin.zip",
                            SearchOption.AllDirectories
                        )
                        .Length == 1,
                    "Missing offline shell wrapper cache"
                );
            Console.WriteLine(
                "Passed native Gradle detection, refusal without consent, graceful approved shutdown and standard cache seeding"
            );
        }
        finally
        {
            await Invoke("--stop");
        }
    }
}
