using System.Text.Json.Nodes;
using Wpilib.Installer;

internal static class WorkloadSelectionTests
{
    internal static void Run()
    {
        var packages = new JsonObject();
        foreach (
            var id in new[]
            {
                "java",
                "cpp",
                "org.robotpy.python",
                "org.robotpy.sdk",
                "org.robotpy.deploy",
                "org.wpilib.vscode.python",
                "org.wpilib.docs.python",
                "java-editor",
                "cpp-editor",
                "shared",
                "tool-a",
                "tool-b",
                "extra",
            }
        )
            packages[id] = new JsonObject();
        var profiles = new JsonObject
        {
            ["java"] = new JsonArray("java", "java-editor", "shared"),
            ["cpp"] = new JsonArray("cpp", "cpp-editor", "shared"),
            ["tools"] = new JsonArray("tool-a", "tool-b"),
        };
        void Require(bool value, string message)
        {
            if (!value)
                throw new Exception(message);
        }
        Require(
            WorkloadSelection.State(profiles, "cpp", new HashSet<string> { "shared" }) == false,
            "Shared packages selected an absent language"
        );
        Require(
            WorkloadSelection.State(profiles, "java", new HashSet<string> { "java" }) is null,
            "Partial language installation was not distinguished"
        );
        Require(
            WorkloadSelection.State(profiles, "tools", new HashSet<string> { "tool-a" }) is null,
            "Partial tools installation was not distinguished"
        );
        Require(WorkloadSelection.Available(profiles).Length == 3, "Older catalog changed");
        profiles["python"] = new JsonArray(
            "org.robotpy.deploy",
            "org.wpilib.vscode.python",
            "org.wpilib.docs.python",
            "shared"
        );
        Require(
            WorkloadSelection.State(
                profiles,
                "python",
                new HashSet<string> { "org.wpilib.docs.python", "shared" }
            ) == false,
            "Python documentation selected the SDK"
        );
        Require(
            WorkloadSelection.State(profiles, "python", new HashSet<string> { "org.robotpy.sdk" })
                is null,
            "Missing partial Python SDK state"
        );
        var mixed = WorkloadSelection.Toggle(
            packages,
            profiles,
            packages.Select(p => p.Key).ToHashSet(),
            "python",
            false
        );
        Require(
            !mixed.Any(id => id.StartsWith("org.robotpy."))
                && mixed.Contains("shared")
                && mixed.Contains("extra")
                && mixed.Contains("java-editor"),
            "Python removal changed other workloads"
        );
        for (int mask = 0; mask < (1 << WorkloadSelection.Available(profiles).Length); mask++)
        {
            var roots = new HashSet<string> { "extra" };
            foreach (var (name, bit) in WorkloadSelection.Names.Select((name, bit) => (name, bit)))
                roots = WorkloadSelection.Toggle(
                    packages,
                    profiles,
                    roots,
                    name,
                    (mask & (1 << bit)) != 0
                );
            foreach (var (name, bit) in WorkloadSelection.Names.Select((name, bit) => (name, bit)))
                Require(
                    WorkloadSelection.State(profiles, name, roots) == ((mask & (1 << bit)) != 0),
                    "Combined maintenance workloads differ from requested choices"
                );
            Require(roots.Contains("extra"), "Workload selection discarded an unrelated package");
        }
        var all = packages.Select(p => p.Key).ToHashSet();
        var cppOnly = WorkloadSelection.Toggle(packages, profiles, all, "java", false);
        Require(
            cppOnly.Contains("shared") && !cppOnly.Contains("java") && cppOnly.Contains("extra"),
            "Deselecting a workload lost shared or custom packages"
        );
        var installedOnly = new JsonObject { ["java"] = new JsonObject() };
        Require(
            WorkloadSelection
                .Toggle(installedOnly, profiles, new HashSet<string>(), "java", true)
                .SetEquals(["java"]),
            "Local installed view selected unavailable packages"
        );
        var state = new JsonObject { ["profiles"] = profiles.DeepClone() };
        Require(
            JsonNode.DeepEquals(
                MaintenanceProfiles.Load("unused", state, new(), _ => { }),
                profiles
            ),
            "Installed workload definitions required caches or network access"
        );
        state["profiles"] = new JsonObject { ["bad"] = new JsonArray(42) };
        Require(
            MaintenanceProfiles.Load("unused", state, new(), _ => { }).Count == 0,
            "Invalid optional profiles blocked or contaminated local inventory"
        );
        Console.WriteLine(
            "Passed installed workload initialization, partial states, all combinations and shared/custom selection preservation"
        );
    }
}
