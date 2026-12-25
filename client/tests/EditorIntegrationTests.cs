using System.Text.Json.Nodes;
using Wpilib.Installer;

internal static class EditorIntegrationTests
{
    internal static void Run()
    {
        using var work = new Workspace();
        string root = Path.Combine(work.Path, "SDK with spaces % and é");
        string profile = Path.Combine(work.Path, "profile");
        var packages = new JsonObject();
        JsonObject Package(string id, string version)
        {
            var package = new JsonObject
            {
                ["id"] = id,
                ["version"] = version,
                ["file_records"] = new JsonObject(),
            };
            packages[id] = package;
            return package;
        }
        void FileRecord(JsonObject package, string name, string text)
        {
            string path = Path.Combine(root, name);
            Directory.CreateDirectory(Path.GetDirectoryName(path)!);
            File.WriteAllText(path, text);
            package["file_records"]![name] = new JsonObject
            {
                ["type"] = "file",
                ["size"] = new FileInfo(path).Length,
                ["sha256"] = Files.Hash(path),
                ["executable"] = false,
            };
        }
        void Require(bool condition, string message)
        {
            if (!condition)
                throw new Exception(message);
        }
        void Reject(Action action)
        {
            try
            {
                action();
            }
            catch (IOException)
            {
                return;
            }
            throw new Exception("Invalid editor integration accepted");
        }
        var editor = Package("org.wpilib.vscode", "1.151.1");
        string exe =
            OperatingSystem.IsWindows() ? "vscode/Code.exe"
            : OperatingSystem.IsMacOS() ? "vscode/Visual Studio Code.app/Contents/MacOS/Code"
            : "vscode/VSCode-linux-x64/code";
        FileRecord(editor, exe, "native editor fixture");
        if (OperatingSystem.IsLinux())
        {
            editor["upstream"] = new JsonObject
            {
                ["linux_desktop_id"] = "org.wpilib.vscode-2027-1.151.1",
            };
            FileRecord(
                editor,
                "vscode/VSCode-linux-x64/resources/app/package.json",
                "{\"desktopName\":\"org.wpilib.vscode-2027-1.151.1.desktop\"}"
            );
            var launch = EditorIntegration.Prepare(root, packages, profile);
            Require(
                launch.Environment["CHROME_DESKTOP"] == "org.wpilib.vscode-2027-1.151.1.desktop",
                "Lost editor desktop identity"
            );
            editor["upstream"]!["linux_desktop_id"] = "../../foreign";
            Reject(() => EditorIntegration.Prepare(root, packages, profile));
            editor["upstream"]!["linux_desktop_id"] = "org.wpilib.vscode-2027-1.151.1";
        }
        Package("org.wpilib.jdk", "25.0.5.1001");
        var gradle = Package("org.wpilib.gradle", "9.4.1");
        FileRecord(
            gradle,
            "gradle/distributions/gradle-9.4.1-bin.zip",
            "verified distribution fixture"
        );
        foreach (var (component, extensions) in EditorIntegration.Extensions)
        {
            var package = Package(component, "2027.1.1.0");
            foreach (var id in extensions)
            {
                string[] parts = id.Split('.');
                FileRecord(
                    package,
                    "extensions/" + id + "-1.0.0/package.json",
                    new JsonObject
                    {
                        ["publisher"] = parts[0],
                        ["name"] = parts[1],
                        ["version"] = "1.0.0",
                    }.ToJsonString()
                );
            }
        }
        string jsonc = "// keep\n{\"nested\":{/*inside*/\"custom\":42,},\"sync\":[\"mine\",],}";
        var merged = JsonDefaults.Apply(
            jsonc,
            new JsonObject
            {
                ["nested"] = new JsonObject { ["custom"] = 0, ["new"] = true },
                ["sync"] = new JsonArray("mine", "managed"),
            }
        );
        Require(
            merged.Contains("/*inside*/") && merged.Contains("42") && merged.Contains("managed"),
            "Lost JSONC edits"
        );
        Require(
            JsonDefaults.Apply(merged, new JsonObject { ["sync"] = new JsonArray("managed") })
                == merged,
            "Defaults are not idempotent"
        );
        var runtimeDefaults = new JsonObject
        {
            ["java.configuration.runtimes"] = new JsonArray(
                new JsonObject
                {
                    ["name"] = "JavaSE-25",
                    ["path"] = "installed",
                    ["default"] = true,
                }
            ),
        };
        var runtimeSettings = JsonNode.Parse(
            JsonDefaults.Apply(
                "{\"java.configuration.runtimes\":[{\"name\":\"JavaSE-21\",\"path\":\"custom\",\"default\":true}]}",
                runtimeDefaults
            )
        )!;
        Require(
            runtimeSettings["java.configuration.runtimes"]!.AsArray().Count == 2
                && runtimeSettings["java.configuration.runtimes"]![1]!["path"]!.ToString()
                    == "custom",
            "Lost configured runtime"
        );
        var start = EditorIntegration.Prepare(root, packages, profile);
        Require(
            start.FileName == Path.GetFullPath(Path.Combine(root, exe))
                && start.StartDetached
                && (!OperatingSystem.IsWindows() || start.InheritedHandles is { Count: 0 })
                && !start.UseShellExecute,
            "Wrong launch contract"
        );
        Require(
            start.Environment["JAVA_HOME"] == Path.Combine(root, "jdk", "25"),
            "Missing installed JDK"
        );
        Require(
            start.Environment["GRADLE_USER_HOME"] == Path.Combine(profile, "gradle"),
            "Wrong Gradle user home"
        );
        string key = EditorIntegration.WrapperKey(
            "https://services.gradle.org/distributions/gradle-9.4.1-bin.zip"
        );
        Require(key == "arn2x92ynaizyzdaamcbpbhtj", "Gradle wrapper cache identity changed");
        string seed = Path.Combine(
            profile,
            "gradle/permwrapper/dists/gradle-9.4.1-bin",
            key,
            "gradle-9.4.1-bin.zip"
        );
        Require(File.ReadAllText(seed) == "verified distribution fixture", "Wrong cache seed");
        string shellHome = Path.Combine(work.Path, "shell-home");
        ShellIntegration.Refresh(root, packages, "2027", shellHome);
        foreach (string kind in new[] { "wrapper", "permwrapper" })
            Require(
                File.ReadAllText(
                    Path.Combine(
                        shellHome,
                        ".gradle",
                        kind,
                        "dists/gradle-9.4.1-bin",
                        key,
                        "gradle-9.4.1-bin.zip"
                    )
                ) == "verified distribution fixture",
                "Missing normal offline wrapper cache"
            );
        string helper = Path.Combine(
            root,
            "wpilibcode",
            "wpilibvars2027" + (OperatingSystem.IsWindows() ? ".bat" : ".sh")
        );
        Require(
            File.ReadAllText(helper).Replace('\\', '/').Contains("../jdk/25"),
            "Shell helper must use the versioned JDK"
        );
        ShellIntegration.Refresh(root, new JsonObject(), "2027", shellHome);
        Require(!File.Exists(helper), "Retained removed JDK helper");
        string list = Path.Combine(profile, "extensions/extensions.json");
        var entries = JsonNode.Parse(File.ReadAllText(list))!.AsArray();
        Require(entries.Count == 8, "Missing language extensions");
        Require(
            Files.Text(entries[0]!["location"]!["path"]).Contains("spaces % and é"),
            "Profile URI must be unescaped"
        );
        entries.Add(
            (JsonNode)
                new JsonObject
                {
                    ["identifier"] = new JsonObject { ["id"] = "user.custom" },
                    ["version"] = "2.0.0",
                }
        );
        File.WriteAllText(list, entries.ToJsonString());
        string settings = Path.Combine(profile, "user-data/User/settings.json");
        Require(
            Files.Text(Storage.Object(settings)["extensions.autoUpdate"]) == "off",
            "Fresh editor preferences use the retired boolean auto-update schema"
        );
        File.WriteAllText(settings, "// User JSONC\n{\"editor.fontSize\": 17,}");
        packages.Remove("org.wpilib.vscode.cpp");
        EditorIntegration.Prepare(root, packages, profile);
        entries = JsonNode.Parse(File.ReadAllText(list))!.AsArray();
        Require(
            entries.Count == 8
                && entries.Any(p => Files.Text(p!["identifier"]!["id"]) == "user.custom"),
            "Lost user extension"
        );
        Require(
            entries.All(p => Files.Text(p!["identifier"]!["id"]) != "ms-vscode.cpptools"),
            "Removed package still active"
        );
        Require(File.ReadAllText(settings).StartsWith("// User JSONC"), "Changed user settings");
        File.WriteAllText(seed, "foreign cache entry");
        Reject(() => EditorIntegration.Prepare(root, packages, profile));
        Require(File.ReadAllText(seed) == "foreign cache entry", "Replaced foreign cache bytes");
        File.Delete(seed);
        var managed = entries.First(p => Files.Text(p!["identifier"]!["id"]) == "redhat.java")!;
        managed["metadata"]!.AsObject().Remove("wpilibManaged");
        File.WriteAllText(list, entries.ToJsonString());
        byte[] before = File.ReadAllBytes(list);
        Reject(() => EditorIntegration.Prepare(root, packages, profile));
        Require(
            File.ReadAllBytes(list).SequenceEqual(before),
            "Overwrote a user language extension"
        );
        if (!OperatingSystem.IsWindows())
        {
            string foreign = Path.Combine(work.Path, "foreign");
            Directory.CreateDirectory(foreign);
            string linked = Path.Combine(work.Path, "linked");
            Directory.CreateSymbolicLink(linked, foreign);
            Reject(() => EditorIntegration.Prepare(root, packages, linked));
            Require(
                !Directory.EnumerateFileSystemEntries(foreign).Any(),
                "Wrote through linked profile"
            );
        }
        Console.WriteLine(
            "Passed editor profile, user preservation and verified wrapper-cache contracts"
        );
    }
}
