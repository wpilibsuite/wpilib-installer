using System.Text;
using System.Text.Json.Nodes;

namespace Wpilib.Installer;

internal static class ShellIntegration
{
    internal static void Refresh(string root, JsonObject packages, string year, string? home = null)
    {
        home ??= Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        string profile = RecoveryFiles.Under(
            home,
            ".wpilib-manager/shell/" + ShortcutIntegration.Identity(root)
        );
        Directory.CreateDirectory(profile);
        var entries = new List<ShortcutIntegration.Entry>();
        if (packages["org.wpilib.jdk"] is not null)
        {
            if (OperatingSystem.IsWindows())
            {
                entries.Add(
                    new(
                        "wpilibvars" + year + ".bat",
                        Encoding.UTF8.GetBytes(
                            "@echo off\r\nfor %%I in (\"%~dp0..\\jdk\\25\") do set \"JAVA_HOME=%%~fI\"\r\nset \"PATH=%JAVA_HOME%\\bin;%PATH%\"\r\n"
                        )
                    )
                );
                entries.Add(
                    new(
                        "wpilibvars" + year + ".ps1",
                        Encoding.UTF8.GetBytes(
                            "$env:JAVA_HOME = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../jdk/25'))\n$env:PATH = (Join-Path $env:JAVA_HOME 'bin') + ';' + $env:PATH\n"
                        )
                    )
                );
            }
            else
                entries.Add(
                    new(
                        "wpilibvars" + year + ".sh",
                        Encoding.UTF8.GetBytes(
                            "# Source this file from bash.\nexport JAVA_HOME=\"$(cd -- \"$(dirname -- \"${BASH_SOURCE[0]}\")/../jdk/25\" && pwd -P)\"\nexport PATH=\"$JAVA_HOME/bin:$PATH\"\n"
                        )
                    )
                );
        }
        string directory = RecoveryFiles.Under(root, "wpilibcode");
        var conflicts = ShortcutIntegration.Reconcile(
            directory,
            Path.Combine(profile, "files.json"),
            entries
        );
        Archive.Require(
            conflicts.Count == 0,
            "User-edited shell helpers were preserved; move them before refreshing shortcuts"
        );
        if (packages["org.wpilib.gradle"] is JsonObject gradle)
            foreach (string kind in new[] { "wrapper", "permwrapper" })
                EditorIntegration.SeedGradleCache(
                    root,
                    gradle,
                    RecoveryFiles.Under(home, ".gradle"),
                    kind
                );
    }
}
