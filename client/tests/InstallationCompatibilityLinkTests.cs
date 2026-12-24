using Wpilib.Installer;

internal static class InstallationCompatibilityLinkTests
{
    public static void Run()
    {
        if (OperatingSystem.IsWindows())
            return;
        Check("linux");
        Check("macos");
    }

    static void Check(string platform)
    {
        using var work = new Workspace();
        string home = Path.Combine(work.Path, "home");
        string data = Path.Combine(work.Path, "data");
        string root = InstallationDestination.ForRelease("2027", platform, home, null, data);
        string path = Path.Combine(home, platform == "macos" ? ".wpilib" : "wpilib", "2027");
        Directory.CreateDirectory(home);
        Directory.CreateDirectory(root);
        File.WriteAllText(Path.Combine(root, "project.txt"), "preserved");
        void Require(bool condition)
        {
            if (!condition)
                throw new Exception(platform + " compatibility contract failed");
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
            throw new Exception("Unsafe compatibility path accepted");
        }
        Require(InstallationCompatibilityLink.ForRoot(root, "2027", home, data, platform) == path);
        Require(
            InstallationCompatibilityLink.ForRoot(work.Path, "2027", home, data, platform) is null
        );
        Require(InstallationCompatibilityLink.ForRoot(path, "2027", home, home, platform) is null);
        InstallationCompatibilityLink.Require(root, path, "2027", home, platform);
        Require(!Directory.Exists(Path.GetDirectoryName(path)));
        // A crash after publication can repeat it without replacing the alias.
        Reject(() =>
            InstallationCompatibilityLink.Publish(
                root,
                path,
                "2027",
                home,
                _ => throw new IOException("interruption"),
                platform
            )
        );
        Require(new FileInfo(path).LinkTarget == root);
        InstallationCompatibilityLink.Publish(root, path, "2027", home, _ => { }, platform);
        Require(File.ReadAllText(Path.Combine(path, "project.txt")) == "preserved");
        File.Delete(path);
        // Equivalent relative aliases can be reused without being rewritten.
        string relative = Path.GetRelativePath(Path.GetDirectoryName(path)!, root);
        Directory.CreateSymbolicLink(path, relative);
        InstallationCompatibilityLink.Publish(root, path, "2027", home, _ => { }, platform);
        Require(new FileInfo(path).LinkTarget == relative);
        File.Delete(path);
        foreach (var type in new[] { "file", "directory", "link" })
        {
            if (type == "file")
                File.WriteAllText(path, "foreign");
            else if (type == "directory")
                Directory.CreateDirectory(path);
            else
                Directory.CreateSymbolicLink(path, Path.Combine(work.Path, "missing"));
            Reject(() =>
                InstallationCompatibilityLink.Publish(root, path, "2027", home, _ => { }, platform)
            );
            if (type == "directory")
                Directory.Delete(path);
            else
                File.Delete(path);
        }
        string parent = Path.GetDirectoryName(path)!;
        Directory.Delete(parent);
        Directory.CreateSymbolicLink(parent, data);
        Reject(() =>
            InstallationCompatibilityLink.Publish(root, path, "2027", home, _ => { }, platform)
        );
        File.Delete(parent);
        // An existing parent alias already maps every release to its fixed root.
        // Keep its target and never create a self-link at the year folder.
        string rootParent = Path.GetDirectoryName(root)!;
        foreach (
            string target in new[]
            {
                rootParent,
                rootParent + Path.DirectorySeparatorChar,
                Path.GetRelativePath(home, rootParent),
            }
        )
        {
            Directory.CreateSymbolicLink(parent, target);
            InstallationCompatibilityLink.Require(root, path, "2027", home, platform);
            Reject(() =>
                InstallationCompatibilityLink.Publish(
                    root,
                    path,
                    "2027",
                    home,
                    _ => throw new IOException("interruption"),
                    platform
                )
            );
            InstallationCompatibilityLink.Publish(root, path, "2027", home, _ => { }, platform);
            Require(new DirectoryInfo(parent).LinkTarget == target);
            Require(new DirectoryInfo(root).LinkTarget is null);
            Require(File.ReadAllText(Path.Combine(path, "project.txt")) == "preserved");
            Reject(() =>
                InstallationCompatibilityLink.Require(root + "-other", path, "2027", home, platform)
            );
            File.Delete(parent);
        }
        // A redirected year directory must still fail closed.
        string movedRoot = root + "-saved";
        Directory.Move(root, movedRoot);
        Directory.CreateSymbolicLink(parent, rootParent);
        InstallationCompatibilityLink.Require(root, path, "2027", home, platform);
        Directory.CreateSymbolicLink(root, movedRoot);
        Reject(() => InstallationCompatibilityLink.Require(root, path, "2027", home, platform));
        File.Delete(root);
        Directory.Move(movedRoot, root);
        File.Delete(parent);
        Reject(() =>
            InstallationCompatibilityLink.Require(
                root,
                Path.Combine(work.Path, "outside"),
                "2027",
                home,
                platform
            )
        );
        Require(File.ReadAllText(Path.Combine(root, "project.txt")) == "preserved");
        Console.WriteLine(
            "Passed " + platform + " compatibility alias publication and conflict contracts"
        );
    }
}
