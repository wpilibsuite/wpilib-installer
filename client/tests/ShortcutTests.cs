using System.Text;
using System.Text.Json.Nodes;
using Wpilib.Installer;

static class ShortcutTests
{
    static void Require(bool value, string message)
    {
        if (!value)
        {
            throw new Exception(message);
        }
    }

    internal static void Run()
    {
        string work = Directory.CreateTempSubdirectory("wpilib-shortcuts-").FullName;
        try
        {
            string destination = Path.Combine(work, "entries");
            string receipt = Path.Combine(work, "receipt.json");
            var one = new ShortcutIntegration.Entry("one.desktop", Encoding.UTF8.GetBytes("first"));
            var two = new ShortcutIntegration.Entry(
                "two.desktop",
                Encoding.UTF8.GetBytes("second")
            );
            Require(
                ShortcutIntegration.Reconcile(destination, receipt, [one, two]).Count == 0,
                "Initial entries"
            );
            File.WriteAllText(Path.Combine(destination, two.Name), "user edit");
            var newer = one with { Bytes = Encoding.UTF8.GetBytes("updated") };
            bool interrupted = false;
            try
            {
                ShortcutIntegration.Reconcile(destination, receipt, [newer], point =>
                {
                    if (point == "published")
                    {
                        throw new IOException("simulated interruption");
                    }
                });
            }
            catch (IOException e) when (e.Message == "simulated interruption")
            {
                interrupted = true;
            }
            Require(interrupted, "Interruption hook was not exercised");
            var conflicts = ShortcutIntegration.Reconcile(destination, receipt, [newer]);
            Require(
                conflicts.Count == 1 && Files.Text(conflicts[0]) == two.Name,
                "Modified entry preserved"
            );
            Require(
                File.ReadAllText(Path.Combine(destination, one.Name)) == "updated",
                "Interrupted publication resumed"
            );
            ShortcutIntegration.Reconcile(destination, receipt, []);
            Require(!File.Exists(Path.Combine(destination, one.Name)), "Owned entry removed");
            Require(
                File.ReadAllText(Path.Combine(destination, two.Name)) == "user edit",
                "Foreign edit removed"
            );
            File.WriteAllText(Path.Combine(destination, one.Name), "foreign");
            Require(
                ShortcutIntegration.Reconcile(destination, receipt, [one]).Count == 2,
                "Foreign entry adopted"
            );
            Require(
                File.ReadAllText(Path.Combine(destination, one.Name)) == "foreign",
                "Foreign entry replaced"
            );
            if (!OperatingSystem.IsWindows())
            {
                string linkTarget = Path.Combine(work, "target.app");
                Directory.CreateDirectory(linkTarget);
                var link = new ShortcutIntegration.Entry("manager.app", null, linkTarget);
                ShortcutIntegration.Reconcile(destination, receipt, [link]);
                Require(
                    new DirectoryInfo(Path.Combine(destination, link.Name)).LinkTarget
                        == linkTarget,
                    "Link publication"
                );
                ShortcutIntegration.Reconcile(destination, receipt, []);
                Require(Directory.Exists(linkTarget), "Link removal touched target");
                Directory.CreateSymbolicLink(Path.Combine(destination, link.Name), linkTarget);
                Require(
                    ShortcutIntegration
                        .Reconcile(destination, receipt, [link])
                        .Any(v => Files.Text(v) == link.Name),
                    "Foreign symlink adopted"
                );
            }
            var packages = new JsonObject
            {
                ["org.wpilib.glass"] = new JsonObject(),
                ["org.wpilib.vscode"] = new JsonObject(),
            };
            Require(
                ShortcutIntegration
                    .Applications(packages)
                    .Keys.SequenceEqual(new[] { "manager", "editor", "glass" }),
                "Installed application selection"
            );
            Require(
                ShortcutIntegration
                    .Applications(new JsonObject { ["org.wpilib.docs.guide"] = new JsonObject() })
                    .ContainsKey("documentation"),
                "Missing installed documentation entry"
            );
            if (OperatingSystem.IsLinux())
                packages["org.wpilib.vscode"]!["upstream"] = new JsonObject
                {
                    ["linux_desktop_id"] = "org.wpilib.vscode-2027-1.151.1",
                };
            string root = Path.Combine(work, "sdk with spaces");
            if (OperatingSystem.IsMacOS())
            {
                Directory.CreateDirectory(Path.GetDirectoryName(Installation.AppPath(root))!);
            }
            string home = Path.Combine(work, "home");
            var refreshed = ShortcutIntegration.Refresh(
                root,
                packages,
                "2027",
                home,
                Path.Combine(work, "data"),
                Path.Combine(work, "programs")
            );
            Require(Files.Text(refreshed["status"]) == "ok", "Platform shortcut refresh");
            if (!OperatingSystem.IsMacOS())
            {
                var desktopEntries = Directory.GetFiles(Path.Combine(home, "Desktop"));
                Require(
                    desktopEntries.Length == (OperatingSystem.IsWindows() ? 3 : 1),
                    "Missing desktop launchers"
                );
                if (OperatingSystem.IsLinux())
                    Require(
                        (File.GetUnixFileMode(desktopEntries[0]) & UnixFileMode.UserExecute) != 0,
                        "Desktop launcher is not executable"
                    );
            }
            string published = Files.Text(refreshed["directory"]);
            if (OperatingSystem.IsLinux())
            {
                string entry = File.ReadAllText(
                    Path.Combine(published, "org.wpilib.vscode-2027-1.151.1.desktop")
                );
                Require(
                    entry.Contains("StartupWMClass=org.wpilib.vscode-2027-1.151.1"),
                    "Editor window and desktop entry differ"
                );
            }
            Require(
                Directory.EnumerateFileSystemEntries(published).Count()
                    == (OperatingSystem.IsMacOS() ? 1 : 3),
                "Platform shortcut selection"
            );
            if (OperatingSystem.IsLinux())
            {
                string data = Path.Combine(work, "data");
                string managerEntry = Path.Combine(
                    published,
                    LinuxDesktopIdentity.ForRoot(root) + ".desktop"
                );
                string before = File.ReadAllText(managerEntry);
                Require(
                    before.Contains("StartupWMClass=" + LinuxDesktopIdentity.ForRoot(root)),
                    "Missing window identity"
                );
                Directory.CreateDirectory(root);
                File.WriteAllText(Path.Combine(root, ".wpilib-manager.json"), "{}");
                File.WriteAllText(Installation.AppPath(root), "fixture");
                LinuxDesktopIdentity.Prepare(root, Installation.AppPath(root), home, data);
                Require(
                    Directory.EnumerateFiles(published).Count() == 3,
                    "Window registration pruned tool shortcuts"
                );
                Require(
                    !File.ReadAllText(managerEntry).Contains("NoDisplay=true"),
                    "Installed manager was hidden"
                );
                string fresh = Path.Combine(work, "fresh root");
                LinuxDesktopIdentity.Prepare(fresh, Installation.AppPath(root), home, data);
                string freshEntry = Path.Combine(
                    published,
                    LinuxDesktopIdentity.ForRoot(fresh) + ".desktop"
                );
                string freshText = File.ReadAllText(freshEntry);
                Require(
                    freshText.Contains("NoDisplay=true")
                        && freshText.Contains(
                            "StartupWMClass=" + LinuxDesktopIdentity.ForRoot(fresh)
                        ),
                    "Downloaded manager has no hidden identity"
                );
                Require(
                    freshText.Contains(
                        ShortcutIntegration.DesktopArgument(Installation.AppPath(root))
                    ),
                    "Desktop identity points to the private worker"
                );
                string icon = freshText.Split('\n').Single(l => l.StartsWith("Icon="))[5..];
                Require(File.Exists(icon), "Desktop identity icon missing");
                File.WriteAllText(freshEntry, "foreign edit");
                try
                {
                    LinuxDesktopIdentity.Prepare(fresh, Installation.AppPath(root), home, data);
                    throw new Exception("Window registration adopted foreign metadata");
                }
                catch (IOException) { }
                Require(
                    File.ReadAllText(freshEntry) == "foreign edit",
                    "Window registration replaced foreign metadata"
                );
                File.Delete(freshEntry); // Separate fresh-root fixture is outside this installation's receipt.
            }
            var emptied = ShortcutIntegration.Refresh(
                root,
                new JsonObject(),
                "2027",
                home,
                Path.Combine(work, "data"),
                Path.Combine(work, "programs")
            );
            Require(
                Files.Text(emptied["status"]) == "ok"
                    && Directory.EnumerateFileSystemEntries(published).Count() == 1,
                "Platform shortcut removal"
            );
            string text = Encoding.UTF8.GetString(
                ShortcutIntegration.Desktop(root, "glass", "Glass", "2027")
            );
            Require(
                text.Contains("\"--command\" \"launch-glass\" \"--root\""),
                "Desktop command arguments"
            );
            Require(
                ShortcutIntegration.DesktopArgument("$`\\\"%") == "\"\\\\$\\\\`\\\\\\\\\\\\\"%%\"",
                "Desktop escaping"
            );
            Require(
                WindowsShortcut.Quote("C:\\path with spaces\\") == "\"C:\\path with spaces\\\\\"",
                "Windows trailing slash quoting"
            );
            if (OperatingSystem.IsLinux() && File.Exists("/usr/bin/gio"))
            {
                string trickyRoot = Path.Combine(work, "sdk space $`%\"\\");
                Directory.CreateDirectory(trickyRoot);
                string capture = Path.Combine(work, "arguments.txt");
                string executable = Installation.AppPath(trickyRoot);
                File.WriteAllText(
                    executable,
                    "#!/bin/sh\nprintf '%s\\n' \"$@\" > '" + capture + "'\n"
                );
                File.SetUnixFileMode(executable, (UnixFileMode)448);
                string desktop = Path.Combine(work, "launch.desktop");
                File.WriteAllBytes(
                    desktop,
                    ShortcutIntegration.Desktop(trickyRoot, "glass", "Glass", "2027")
                );
                var start = new System.Diagnostics.ProcessStartInfo("/usr/bin/gio")
                {
                    UseShellExecute = false,
                };
                start.ArgumentList.Add("launch");
                start.ArgumentList.Add(desktop);
                using var process = System.Diagnostics.Process.Start(start)!;
                Require(
                    process.WaitForExit(10000) && process.ExitCode == 0,
                    "Desktop launcher rejected entry"
                );
                Require(
                    SpinWait.SpinUntil(() => File.Exists(capture), 5000),
                    "Desktop entry did not launch"
                );
                Require(
                    File.ReadAllLines(capture)
                        .SequenceEqual(ShortcutIntegration.Arguments(trickyRoot, "glass")),
                    "Desktop launcher changed arguments"
                );
            }
            if (OperatingSystem.IsWindows())
            {
                var bytes = WindowsShortcut.Create(
                    Environment.ProcessPath!,
                    ["--root", root],
                    work
                );
                Require(
                    bytes.Length > 76 && BitConverter.ToUInt32(bytes) == 76,
                    "Native shell link header"
                );
                File.WriteAllBytes(Path.Combine(work, "native.lnk"), bytes);
            }
        }
        finally
        {
            Directory.Delete(work, true);
        }
        Console.WriteLine(
            "Passed shortcut ownership, interruption, selection and argument contracts"
        );
    }
}
