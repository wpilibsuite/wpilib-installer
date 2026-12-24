using System.Diagnostics;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;

namespace Wpilib.Installer;

internal static class GradleDaemons
{
    internal static HashSet<int> ActiveIds(string status) =>
        Regex
            .Matches(
                status,
                @"(?m)^\s*(\d+)\s+(?:IDLE|BUSY|CANCELED|STOPPING)\b",
                RegexOptions.CultureInvariant,
                TimeSpan.FromSeconds(1)
            )
            .Select(m => int.Parse(m.Groups[1].Value))
            .ToHashSet();

    internal static bool Approved(string status, IReadOnlySet<int> approved)
    {
        var ids = ActiveIds(status);
        return ids.Count > 0 && ids.IsSubsetOf(approved);
    }

    internal static async Task StopApproved(
        string root,
        JsonObject? packages,
        JsonArray active,
        Func<bool> stillApproved,
        Action<string> log,
        CancellationToken token
    )
    {
        if (
            packages?["org.wpilib.gradle"] is not JsonObject gradle
            || packages["org.wpilib.jdk"] is not JsonObject jdk
        )
            return;
        string javaName = "jdk/25/bin/" + (OperatingSystem.IsWindows() ? "java.exe" : "java");
        var approved = active
            .Where(p => Files.Text(p!["path"]) == javaName)
            .Select(p => p!["pid"]!.GetValue<int>())
            .ToHashSet();
        if (approved.Count == 0)
            return;
        var files = gradle["file_records"]!.AsObject();
        var launchers = files
            .Select(p => p.Key)
            .Where(p => p.Contains("/lib/gradle-gradle-cli-main-") && p.EndsWith(".jar"))
            .ToArray();
        var agents = files
            .Select(p => p.Key)
            .Where(p =>
                p.Contains("/lib/agents/gradle-instrumentation-agent-") && p.EndsWith(".jar")
            )
            .ToArray();
        if (launchers.Length != 1 || agents.Length != 1)
            return;
        // Verify the complete distributions, including the JDK's relative license links.
        RecoveryFiles.VerifyInstalled(root, packages, ["org.wpilib.gradle", "org.wpilib.jdk"]);
        string java = EditorIntegration.Owned(root, jdk, javaName);
        string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        foreach (
            string cache in new[]
            {
                Path.Combine(home, ".gradle"),
                Path.Combine(home, ".gradle/permwrapper"),
                Path.Combine(
                    home,
                    ".wpilib-manager/editor",
                    ShortcutIntegration.Identity(root),
                    "gradle"
                ),
            }
        )
        {
            if (!Directory.Exists(cache))
                continue;
            RecoveryFiles.Directory(cache);
            string status = await Run("--status", cache);
            // Never ask Gradle to stop an unreviewed daemon in a shared cache.
            if (!Approved(status, approved))
                continue;
            Archive.Require(
                stillApproved(),
                "Running applications changed; review shutdown consent again"
            );
            log("Stopping reviewed Gradle daemons in " + cache);
            await Run("--stop", cache);
        }

        async Task<string> Run(string action, string cache)
        {
            var start = new ProcessStartInfo(java)
            {
                UseShellExecute = false,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                CreateNoWindow = true,
                WorkingDirectory = root,
            };
            foreach (
                string arg in new[]
                {
                    "-Xmx64m",
                    "-Duser.language=en",
                    "-Duser.country=US",
                    "-javaagent:" + Path.Combine(root, agents[0]),
                    "-jar",
                    Path.Combine(root, launchers[0]),
                    "--gradle-user-home",
                    cache,
                    action,
                }
            )
                start.ArgumentList.Add(arg);
            foreach (
                string name in new[]
                {
                    "JAVA_TOOL_OPTIONS",
                    "JDK_JAVA_OPTIONS",
                    "_JAVA_OPTIONS",
                    "CLASSPATH",
                    "LD_LIBRARY_PATH",
                }
            )
                start.Environment.Remove(name);
            NetworkTransport.RemoveCredentialEnvironment(start);
            Processes.ProcessHandles.OnlyStandard(start);
            using var process = Process.Start(start)
                ?? throw new IOException("Could not start Gradle shutdown");
            var output = process.StandardOutput.ReadToEndAsync(token);
            var error = process.StandardError.ReadToEndAsync(token);
            try
            {
                await process.WaitForExitAsync(token).WaitAsync(TimeSpan.FromSeconds(30), token);
            }
            catch
            {
                if (!process.HasExited)
                    process.Kill();
                throw;
            }
            string text = await output;
            string diagnostic = await error;
            Archive.Require(process.ExitCode == 0, "Gradle shutdown failed: " + diagnostic);
            return text;
        }
    }
}
