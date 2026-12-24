namespace Wpilib.Installer;

public sealed class ExistingInstallationException(string root)
    : IOException(
        "Existing installation files were found at "
            + root
            + ". Remove the previous installation from this folder, preserving your projects, then retry. No files have been adopted or removed."
    )
{
    public string Root { get; } = root;
}

/// <summary>Release-configured destinations and the boundary against legacy installs.</summary>
public static class InstallationDestination
{
    public static string ForRelease(
        string yearFolder,
        string platform,
        string home,
        string? publicFolder,
        string? xdgDataHome
    )
    {
        Files.Safe(yearFolder);
        Archive.Require(!yearFolder.Contains('/'), "Installation year folder must be one name");
        return platform switch
        {
            "windows" => Path.Combine(
                string.IsNullOrWhiteSpace(publicFolder) ? @"C:\Users\Public" : publicFolder,
                "wpilib",
                yearFolder
            ),
            "linux" => Path.Combine(
                string.IsNullOrWhiteSpace(xdgDataHome)
                    ? Path.Combine(home, ".local", "share")
                    : xdgDataHome,
                "wpilib",
                yearFolder
            ),
            "macos" => Path.Combine(home, "wpilib", yearFolder),
            _ => throw new IOException("Unsupported installation platform"),
        };
    }

    public static void RequireFresh(string root)
    {
        if (!Directory.Exists(root))
        {
            return;
        }
        // Both legacy installation modes extract installUtils, JDK and tools.
        // Also reject their payload roots individually, including partial installs.
        // Enumerating names catches links (including dangling ones) without reading
        // their targets. User projects elsewhere in the folder remain untouched.
        string[] reserved =
        [
            "installUtils",
            "jdk",
            "toolchain",
            "tools",
            "maven",
            "vscode",
            "advantagescope",
            "elastic",
            "components.xml",
            "installer.dat",
            "installerResources",
            "network.xml",
            "InstallationLog.txt",
            ".dat",
            "wpilib-manager",
            "WPILibManager.exe",
            "WPILib Manager.app",
        ];
        if (
            Directory
                .EnumerateFileSystemEntries(root)
                .Any(path =>
                    Path.GetFileName(path).StartsWith(".wpilib", StringComparison.OrdinalIgnoreCase)
                    || reserved.Contains(Path.GetFileName(path), StringComparer.OrdinalIgnoreCase)
                )
        )
        {
            throw new ExistingInstallationException(root);
        }
    }
}
