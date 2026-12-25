using System.Diagnostics;
using System.Numerics;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json.Nodes;

namespace Wpilib.Installer;

// Writable user data is separate from package-owned editor and extension files.
// This adapter targets the pinned VS Code 1.151.1 profile schema.
internal static class EditorIntegration
{
    internal static readonly Dictionary<string, string[]> Extensions = new()
    {
        ["org.wpilib.vscode.wpilib"] = ["wpilibsuite.vscode-wpilib"],
        ["org.wpilib.vscode.python"] =
        [
            "ms-python.python",
            "ms-python.debugpy",
            "detachhead.basedpyright",
        ],
        ["org.wpilib.vscode.cpp"] = ["ms-vscode.cpptools"],
        ["org.wpilib.vscode.java"] =
        [
            "redhat.java",
            "vscjava.vscode-java-debug",
            "vscjava.vscode-java-dependency",
        ],
    };

    internal static string? LinuxDesktopId(JsonObject? editor)
    {
        string? value = editor?["upstream"]?["linux_desktop_id"]?.GetValue<string>();
        if (value is null)
            return null;
        Archive.Require(
            System.Text.RegularExpressions.Regex.IsMatch(
                value,
                @"\Aorg\.wpilib\.vscode-[0-9]{4}-[0-9]+\.[0-9]+\.[0-9]+\z"
            ),
            "Invalid installed Linux editor desktop identity"
        );
        return value;
    }

    internal static string WrapperKey(string url)
    {
        // Gradle's PathAssembler uses an unsigned MD5 of the distribution URL,
        // encoded in base 36. This is a cache pathname, never an integrity check.
        var number = new BigInteger(MD5.HashData(Encoding.UTF8.GetBytes(url)), true, true);
        string value = "";
        do
        {
            number = BigInteger.DivRem(number, 36, out var remainder);
            value = "0123456789abcdefghijklmnopqrstuvwxyz"[(int)remainder] + value;
        } while (number != 0);
        return value;
    }

    internal static string Owned(string root, JsonObject package, string name)
    {
        var record = package["file_records"]?[name]
            ?? throw new IOException("Missing installed editor integration file: " + name);
        Archive.Require(
            record["type"]?.GetValue<string>() == "file",
            "Editor integration requires a regular file"
        );
        string path = RecoveryFiles.Under(root, name);
        Files.Verify(path, record);
        return path;
    }

    static string UserFile(string profile, string name)
    {
        string path = RecoveryFiles.Under(profile, name);
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        if (RecoveryFiles.Attributes(path) is not null)
            Files.RejectLink(path);
        return path;
    }

    internal static void SeedGradle(string root, JsonObject package, string profile) =>
        SeedGradleCache(root, package, Path.Combine(profile, "gradle"), "permwrapper");

    internal static void SeedGradleCache(string root, JsonObject package, string home, string kind)
    {
        var archives = package["file_records"]!
            .AsObject()
            .Select(p => p.Key)
            .Where(p =>
                p.StartsWith("gradle/distributions/gradle-", StringComparison.Ordinal)
                && p.EndsWith("-bin.zip", StringComparison.Ordinal)
                && p.Count(c => c == '/') == 2
            )
            .ToArray();
        Archive.Require(archives.Length == 1, "Expected one installed Gradle wrapper distribution");
        string source = Owned(root, package, archives[0]);
        string file = Path.GetFileName(source);
        string url = "https://services.gradle.org/distributions/" + file;
        string destination = UserFile(
            home,
            kind
                + "/dists/"
                + Path.GetFileNameWithoutExtension(file)
                + "/"
                + WrapperKey(url)
                + "/"
                + file
        );
        if (File.Exists(destination))
        {
            Files.Verify(destination, package["file_records"]![archives[0]]!);
            return;
        }
        // Do not replace a cache entry which appeared while the copy was staged.
        string temporary = destination + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            Files.CopyVerified(
                source,
                temporary,
                package["file_records"]![archives[0]]!,
                CancellationToken.None
            );
            DurableFile.Move(temporary, destination, false);
        }
        finally
        {
            File.Delete(temporary);
        }
    }

    internal static ProcessStartInfo Prepare(string root, JsonObject packages, string profile)
    {
        var editor = packages["org.wpilib.vscode"]?.AsObject()
            ?? throw new IOException("Install Visual Studio Code before launching it");
        Archive.Require(
            Files.Text(editor["version"]) == "1.151.1",
            "Editor profile adapter requires the tested VS Code release"
        );
        string executable =
            OperatingSystem.IsWindows() ? "vscode/Code.exe"
            : OperatingSystem.IsMacOS() ? "vscode/Visual Studio Code.app/Contents/MacOS/Code"
            : "vscode/VSCode-linux-x64/code";
        var start = new ProcessStartInfo(Owned(root, editor, executable))
        {
            UseShellExecute = false,
            StartDetached = true,
        };
        if (OperatingSystem.IsLinux() && LinuxDesktopId(editor) is { } desktopId)
        {
            string manifest = Owned(
                root,
                editor,
                "vscode/VSCode-linux-x64/resources/app/package.json"
            );
            Archive.Require(
                Files.Text(Storage.Object(manifest)["desktopName"]) == desktopId + ".desktop",
                "Installed editor desktop identity differs from its package"
            );
            start.Environment["CHROME_DESKTOP"] = desktopId + ".desktop";
            start.Environment.Remove("SNAP_INSTANCE_NAME");
        }
        RecoveryFiles.Directory(profile);
        Directory.CreateDirectory(profile);
        // Serialize profile refreshes without taking ownership of ordinary user settings.
        string gatePath = UserFile(profile, "integration.lock");
        using var gate = new FileStream(
            gatePath,
            FileMode.OpenOrCreate,
            FileAccess.ReadWrite,
            FileShare.None
        );
        string extensionsPath = UserFile(profile, "extensions/extensions.json");
        var entries = File.Exists(extensionsPath)
            ? JsonNode.Parse(Storage.Read(extensionsPath))!
            : new JsonArray();
        var known = Extensions
            .Values.SelectMany(p => p)
            .ToHashSet(StringComparer.OrdinalIgnoreCase);
        var next = new JsonArray();
        foreach (var item in entries.AsArray())
        {
            string id = Files.Text(item?["identifier"]?["id"]);
            bool managed = item?["metadata"]?["wpilibManaged"]?.GetValue<bool>() == true;
            if (
                known.Contains(id)
                && (
                    managed
                    || Extensions.Any(pair =>
                        packages.ContainsKey(pair.Key)
                        && pair.Value.Contains(id, StringComparer.OrdinalIgnoreCase)
                    )
                )
            )
            {
                Archive.Require(
                    managed,
                    "A user extension conflicts with managed language support: " + id
                );
                continue;
            }
            next.Add(item!.DeepClone());
        }
        foreach (var (component, expected) in Extensions)
        {
            if (packages[component] is not JsonObject package)
                continue;
            var found = new HashSet<string>(StringComparer.Ordinal);
            foreach (
                var name in package["file_records"]!
                    .AsObject()
                    .Select(p => p.Key)
                    .Where(p =>
                        p.StartsWith("extensions/", StringComparison.Ordinal)
                        && p.EndsWith("/package.json", StringComparison.Ordinal)
                        && p.Count(c => c == '/') == 2
                    )
            )
            {
                var manifest = Storage.Object(Owned(root, package, name));
                string id = Files.Text(manifest["publisher"]) + "." + Files.Text(manifest["name"]);
                Archive.Require(
                    expected.Contains(id) && found.Add(id),
                    "Unexpected managed extension manifest"
                );
                string directory = Path.GetDirectoryName(Path.Combine(root, name))!;
                next.Add(
                    (JsonNode)
                        new JsonObject
                        {
                            ["identifier"] = new JsonObject { ["id"] = id },
                            ["version"] = manifest["version"]!.DeepClone(),
                            ["location"] = new JsonObject
                            {
                                ["scheme"] = "file",
                                ["path"] = Uri.UnescapeDataString(new Uri(directory).AbsolutePath),
                            },
                            ["metadata"] = new JsonObject
                            {
                                ["isBuiltin"] = true,
                                ["isApplicationScoped"] = true,
                                ["isMachineScoped"] = true,
                                ["wpilibManaged"] = true,
                            },
                        }
                );
            }
            Archive.Require(
                found.SetEquals(expected),
                "Incomplete installed language extension set"
            );
        }
        if (packages["org.wpilib.gradle"] is JsonObject gradle)
            SeedGradle(root, gradle, profile);
        string settingsPath = UserFile(profile, "user-data/User/settings.json");
        string os =
            OperatingSystem.IsWindows() ? "windows"
            : OperatingSystem.IsMacOS() ? "osx"
            : "linux";
        var defaults = new JsonObject
        {
            ["update.mode"] = "none",
            ["extensions.autoUpdate"] = "off",
            ["extensions.autoCheckUpdates"] = false,
            ["extensions.ignoreRecommendations"] = true,
            ["extensions.showRecommendationsOnlyOnDemand"] = true,
            ["update.showReleaseNotes"] = false,
            ["update.enableWindowsBackgroundUpdates"] = false,
            ["workbench.welcomePage.experimentalOnboarding"] = false,
            ["workbench.secondarySideBar.defaultVisibility"] = "hidden",
            ["security.workspace.trust.startupPrompt"] = "once",
            ["java.completion.matchCase"] = "off",
            ["java.import.gradle.user.home"] = Path.Combine(profile, "gradle"),
        };
        if (packages["org.wpilib.jdk"] is not null)
        {
            string jdk = Path.Combine(root, "jdk", "25");
            defaults["java.jdt.ls.java.home"] = jdk;
            defaults["java.configuration.runtimes"] = new JsonArray(
                new JsonObject
                {
                    ["name"] = "JavaSE-25",
                    ["path"] = jdk,
                    ["default"] = true,
                }
            );
            defaults["terminal.integrated.env." + os] = new JsonObject
            {
                ["JAVA_HOME"] = jdk,
                ["PATH"] = Path.Combine(jdk, "bin") + Path.PathSeparator + "${env:PATH}",
            };
        }
        defaults["settingsSync.ignoredSettings"] = new JsonArray(
            defaults.Select(p => (JsonNode?)JsonValue.Create(p.Key)).ToArray()
        );
        defaults["settingsSync.ignoredExtensions"] = new JsonArray("wpilibsuite.vscode-wpilib");
        string previous = File.Exists(settingsPath)
            ? Encoding.UTF8.GetString(Storage.Read(settingsPath))
            : "{}";
        string configured = JsonDefaults.Apply(previous, defaults);
        if (configured != previous)
            DurableFile.Write(settingsPath, Encoding.UTF8.GetBytes(configured));
        DurableFile.Write(extensionsPath, Archive.Canonical(next));
        foreach (
            var argument in new[]
            {
                "--user-data-dir",
                Path.Combine(profile, "user-data"),
                "--extensions-dir",
                Path.Combine(profile, "extensions"),
                "--disable-updates",
            }
        )
            start.ArgumentList.Add(argument);
        if (packages["org.wpilib.jdk"] is not null)
            start.Environment["JAVA_HOME"] = Path.Combine(root, "jdk", "25");
        if (packages["org.wpilib.gradle"] is not null)
            start.Environment["GRADLE_USER_HOME"] = Path.Combine(profile, "gradle");
        // The manager's private native libraries and proxy secrets are not an editor environment.
        start.Environment.Remove("LD_LIBRARY_PATH");
        start.Environment.Remove("WPILIB_MANAGER_APPLICATION");
        NetworkTransport.RemoveCredentialEnvironment(start);
        Processes.ProcessHandles.OnlyStandard(start);
        return start;
    }
}
