using System.Text.Json.Nodes;
using Wpilib.Installer;

internal static class InstallationDestinationTests
{
    static void Require(bool condition, string message)
    {
        if (!condition)
        {
            throw new Exception(message);
        }
    }

    public static async Task Run()
    {
        using var work = new Workspace();
        var home = Path.Combine(work.Path, "home");
        var data = Path.Combine(work.Path, "data");
        const string year = "2027";
        foreach (var blank in new string?[] { null, "", "  " })
        {
            Require(
                InstallationDestination.ForRelease(year, "linux", home, null, blank)
                    == Path.Combine(home, ".local", "share", "wpilib", year),
                "Linux default root changed"
            );
            Require(
                InstallationDestination.ForRelease(year, "windows", home, blank, null)
                    == Path.Combine(@"C:\Users\Public", "wpilib", year),
                "Windows fallback changed"
            );
        }
        Require(
            InstallationDestination.ForRelease(year, "linux", home, null, data)
                == Path.Combine(data, "wpilib", year),
            "XDG data root ignored"
        );
        Require(
            InstallationDestination.ForRelease(year, "windows", home, data, null)
                == Path.Combine(data, "wpilib", year),
            "PUBLIC root ignored"
        );
        Require(
            InstallationDestination.ForRelease(year, "macos", home, null, data)
                == Path.Combine(home, "wpilib", year),
            "macOS root changed"
        );
        foreach (var invalid in new[] { "", "../other", "nested/folder", @"..\other", "C:", "CON" })
        {
            try
            {
                InstallationDestination.ForRelease(invalid, "linux", home, null, null);
                throw new Exception("Unsafe release folder accepted");
            }
            catch (IOException) { }
        }

        var source = new JsonObject
        {
            ["registry_id"] = "destination-fixture",
            ["season"] = "2027",
            ["channel"] = "test",
            ["target"] = Installation.Target,
            ["public_key"] = "fixture-only",
            ["wpilib_year_folder"] = year,
        };
        var root = Path.Combine(work.Path, "installation");
        Directory.CreateDirectory(root);
        File.WriteAllText(Path.Combine(root, "my-project.txt"), "preserve");
        var other = Path.Combine(work.Path, "other-season");
        Directory.CreateDirectory(Path.Combine(other, "installUtils"));
        var resource = Installation.Resource;
        try
        {
            Installation.Resource = name =>
                name == "bootstrap.json"
                    ? new MemoryStream(Archive.Canonical(source))
                    : throw new Exception("Conflict check attempted to load worker assets");
            Require(
                Path.GetFileName(Installation.DefaultRoot()) == year,
                "Bootstrap year folder was not used"
            );
            async Task<JsonObject> List(string destination) =>
                await Installation.Execute(
                    new Request { Root = destination, Command = "list" },
                    _ => { }
                );
            Require(
                (await List(root))["inventory"]!.AsObject().Count == 0,
                "Unrelated user data prevented a fresh installation"
            );
            Directory.CreateDirectory(Path.Combine(root, "installUtils"));
            var original = Path.Combine(root, "installUtils", "original.txt");
            File.WriteAllText(original, "legacy bytes");
            async Task Block(string destination)
            {
                foreach (
                    var command in new[]
                    {
                        "verify",
                        "plan",
                        "install",
                        "remove",
                        "uninstall",
                        "list",
                    }
                )
                {
                    using var control = new OperationControl();
                    try
                    {
                        await Installation.Execute(
                            new Request { Root = destination, Command = command },
                            _ => { },
                            control
                        );
                        throw new Exception("Legacy installation was accepted");
                    }
                    catch (ExistingInstallationException error)
                    {
                        var transported = CoordinatorFailure.Decode(
                            CoordinatorFailure.Encode(error)
                        );
                        Require(
                            transported is ExistingInstallationException
                                && OperationFailure
                                    .Summary(transported, false)
                                    .Contains("Remove the previous installation"),
                            "Removal guidance lost across coordinator boundary"
                        );
                    }
                    Require(
                        !control.HasStartedApplying,
                        "Legacy check crossed the mutation boundary"
                    );
                }
            }
            await Block(root);
            if (!OperatingSystem.IsWindows())
            {
                var alias = Path.Combine(work.Path, "alias");
                Directory.CreateSymbolicLink(alias, root);
                await Block(alias);
                Directory.Delete(alias);
            }
            Require(File.ReadAllText(original) == "legacy bytes", "Legacy files changed");
            Directory.Delete(Path.Combine(root, "installUtils"), true);
            await List(root);
            foreach (
                string privateName in new[]
                {
                    ".wpilib-engine.ini",
                    ".wpilib-manager.json",
                    ".dat",
                    "network.xml",
                    "installerResources",
                    "toolchain",
                    "wpilib-manager",
                    "WPILibManager.exe",
                    "WPILib Manager.app",
                }
            )
            {
                string path = Path.Combine(root, privateName);
                File.WriteAllText(path, "preserve unowned installer state");
                try
                {
                    InstallationDestination.RequireFresh(root);
                    throw new Exception(
                        "Existing private installer state was accepted: " + privateName
                    );
                }
                catch (ExistingInstallationException) { }
                Require(
                    File.ReadAllText(path) == "preserve unowned installer state",
                    "Fresh-root check changed private state"
                );
                File.Delete(path);
            }
            // A legacy payload appearing after a review must also block apply.
            Directory.CreateDirectory(Path.Combine(root, "jdk"));
            try
            {
                InstallationPaths.Check(root, new(), new(), [], requireFresh: true);
                throw new Exception("Late legacy installation was accepted");
            }
            catch (ExistingInstallationException) { }
            Require(
                File.ReadAllText(Path.Combine(root, "my-project.txt")) == "preserve"
                    && Directory.Exists(Path.Combine(other, "installUtils")),
                "Unrelated files changed"
            );
        }
        finally
        {
            Installation.Resource = resource;
        }
        InstallationCompatibilityLinkTests.Run();
        await EmptyRemovalTests.Run(); // Owned installations keep normal maintenance behavior.
        Console.WriteLine("Passed release destinations and legacy removal prerequisite contracts");
    }
}
