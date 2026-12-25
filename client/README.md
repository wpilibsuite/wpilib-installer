# Installed C#/Avalonia application

The selected client is one NativeAOT executable (one `.app` on macOS), containing the GUI/JSON CLI, public trust bootstrap, native libraries and private Qt installation engine. End users do not install .NET or Python. Build from the repository root with `tools/build_client.py`; see [CONTRIBUTING](../CONTRIBUTING.md).

- `launcher/`: public application; extracts compiled private assets into a fresh per-run directory, forwards arguments/results, and identifies the retained public executable.
- `app/`: Avalonia UI and JSON CLI entry point; both invoke the same background operation layer. Native Wayland is selected when `WAYLAND_DISPLAY` exists; otherwise platform detection selects X11, Cocoa or Win32.
- `core/Coordinator.cs`, `CoordinatorServer.cs`: private per-operation process, current-user IPC, apply acknowledgment and bounded progress delivery for GUI/CLI mutations.
- `core/Installation.cs`: operation coordination, installed state, locking and retained maintenance.
- `core/PackagePlan.cs` expands profiles and dependencies and validates the complete proposed inventory. `core/PackageWorker.cs` runs the private Qt commands and checks the intermediate inventory.
- `core/Bundle.cs`, `Files.cs`: bundle verification, safe extraction, inventory, ownership and dependency planning.
- `core/OnlinePackages.cs`: authenticated registry/publisher selection, compatibility and bounded payload downloads.
- `core/CatalogStore.cs`, `Online.cs`, `TrustHistory.cs`: current-clock TUF verification, signed rollback checkpoints, historical proof authentication, resumable roots and verified caches.
- `core/ExternalAssets.cs`: authenticated direct upstream archives, offline sidecar imports and prerequisites.
- `core/WorkloadSelection.cs`, `MaintenanceProfiles.cs`: shared workload choices, installed-state initialization and retained profile definitions.
- `core/Archive.cs`: independent indefinite archival authority; never bypasses online expiry.

`Tuf` 1.1.1 verifies online metadata and root thresholds. Historical cache proofs are authenticated from the original pin through the library's public threshold verifier, solely to establish rollback history; obtaining a usable view still requires a new current-clock `TufClient` verification. No cached root becomes an independent trust anchor.

The fresh-install wizard selects Java, C++, Tools and, where available,
[Python (RobotPy)](#python-robotpy). Each workload can be selected independently.
Maintenance shows the same
controls initialized from installed packages, including mixed states for partial
workloads; individual packages and other profiles are under **Advanced selection**.
Checking a source preserves those choices and makes missing components available.
Without a source check, the local installed view only selects existing packages.
New installed states retain profile definitions; older states can read authenticated
metadata from the retained bundle. If neither is available, use individual packages
or check a matching source to load workload choices.

Commands: `verify`, `check-updates`, `list`, `install`, `update`, `remove`, `uninstall`, `clean-cache`, `recovery-status`, `recover`, `refresh-maven-metadata`; package source selection: `--bundle ZIP`, `--online`, `--cached`, or the last installed source. Use repeated `--package ID` or an install `--profile NAME`. Package mutations require `--accept-licenses`; cache cleanup uses its separate confirmation below. `remove` and `uninstall` use installed records without contacting repositories. Selected removal enforces installed dependencies and keeps unselected packages; `uninstall` removes every package, preserving user files, the manager and caches; this supports later reinstall. A complete manager removal command remains future work.

CLI results go to stdout and diagnostics to stderr. If a destination fails (for
example a full redirected log file), the launcher keeps draining the child so the
operation can finish. It preserves a failing child exit code, or returns 1 if the
child succeeded but output delivery failed. This can happen after package changes
were committed. Correct the output destination and inspect the installation with
`--command list --root PATH` before repeating a modifying command.

Installed applications can be opened with `launch-editor`, `launch-glass`,
`launch-outlineviewer`, `launch-sysid`, `launch-datalogtool`, `launch-wpical`,
`launch-elastic` and `launch-advantagescope`. These commands use installed inventory
and accept `--root`, without package/source options. Completion and maintenance
offer the same actions. The editor receives a per-user profile with the installed
language extensions and an offline Gradle wrapper cache; native tools receive
per-user settings directories. Dashboard preferences keep their normal OS
locations. Package-owned executables are verified before launch, and user settings
and projects remain outside the package payloads. The WPILib extension discovers
installed tools through the retained manager, so its tool picker uses these same
verified launch commands.

On Linux systems that restrict unprivileged user namespaces, the completion step
and installed-package view offer **Enable application sandbox…** for installed
VS Code and AdvantageScope. The review lists exact executable paths and the
AppArmor policy, then asks the system's polkit agent for administrator authorization.
The installer never asks for or handles the administrator password.

`--command linux-sandbox-setup --root PATH` produces the same review. Its
`plan_id` and `--confirm-linux-sandbox-setup` are required by the privileged
`apply-linux-sandbox-policy` command. The helper validates the current installed
executables, rejects unfamiliar or unsafe policy files, compiles the policy,
publishes it atomically, loads it and verifies the kernel's loaded profile list.
A failed load leaves a valid policy for a newly reviewed retry. Previously approved
exact paths remain configured for updates and reinstalls; global AppArmor and
user-namespace restrictions are unchanged. An administrator can manage these
policies in `/etc/apparmor.d/wpilib-*`.

The read-only `linux-sandbox-policy` command remains available for administrator
inspection. The policy follows the
[Chromium application-specific user-namespace approach](https://chromium.googlesource.com/chromium/src/+/main/docs/security/apparmor-userns-restrictions.md).
Paths are escaped as literals, including AppArmor wildcard/variable syntax.
Interactive polkit authentication and pristine-host application acceptance must
be recorded separately from policy-generation and managed UI checks.

Before changing installed packages, the manager checks for running executables
owned by the affected components and rechecks immediately before Qt starts.
Changing a language extension also checks the installed editor. The review lists
running applications and offers an unchecked option to close them. Only the exact
approved process identities receive normal shutdown requests; an application that
stays open blocks mutation. Retry clears this approval. CLI users can approve the
preview's tokens with repeated `--close-application TOKEN` arguments. This
inspection is limited to processes the OS allows the current user to inspect,
and supplements the OS's file-locking behavior. See the [shutdown contract](../docs/client.md#closing-applications-before-package-changes).

Install, update, removal and uninstall run in a private copy of the same application.
If the front end exits during preparation, the operation stops before changing
packages. After the apply acknowledgment, the coordinator keeps the installation
lock and finishes independently of the window or progress reader. Another manager
cannot mutate the same installation while it runs. An active operation journal
blocks normal operations after coordinator termination. Use **Recover interrupted
operation…** in the GUI, or inspect it with `--command recovery-status --root PATH`.
A verified preparation can be cleared; a verified completed Qt operation can finish
saving staged maintenance files and manager state without fetching packages.
After partial Qt mutation, reviewed rollback restores the verified pre-operation
files, metadata and owned Windows registration. It first preserves interrupted
versions in a sibling `.operation.recovered-<id>` archive and keeps unrelated user
files. Recovery asks before closing affected applications; refusal leaves them running.
CLI recovery requires `--command recover --root PATH --expected-plan PLAN_ID
--confirm-recovery`, using the exact identity from the status review. Application
shutdown uses the reviewed `--close-application` tokens. Corrupt backups, unsupported
journal versions and changes after review remain blocked. Power-loss qualification
and Windows replacement/reboot behavior remain
[release work](../docs/operation-recovery.md).

For packages with separately supplied upstream archives, add repeated `--asset PATH`
arguments or use **Additional upstream downloads** in the GUI. The archive must
match the signed size and SHA-256; browser-renamed files are accepted by content.
For bundle installs, the GUI enables **Download missing archives (including VS Code)**
by default. It uses a supplied file or verified cache first, then downloads the exact
bundle-pinned archive directly from its publisher (Microsoft for VS Code). The review
shows the download's size and host; downloading starts after you accept the licenses.
Turn the option off, or launch with `--no-download-assets`, for strictly offline use.
CLI bundle operations remain offline unless you add `--download-assets`:

```sh
wpilib-manager --command install --bundle bundle.zip --profile full --download-assets --accept-licenses
```

This downloads only missing upstream archives; package metadata and versions still
come from the bundle. It does not switch to online repositories. `--cached` cannot
be combined with `--download-assets`. All downloads use the approved direct URL,
verify the signed size and SHA-256, and reject redirects. Package catalogs
include `external_downloads`; plans include `archive_prerequisites` with each
required file's availability. A missing/corrupt prerequisite blocks Apply when
downloads are disabled or unavailable; an approved direct download can satisfy it
before Qt starts. Removing packages does
not require their archives.

The preparation progress bar uses signed archive sizes, counts shared downloads
once, and accounts for verified caches and resumed transfers. It measures file
preparation rather than the entire installation. Bulk bundle snapshots, selected
archives and Qt extraction use temporary directories beside the installation;
only launcher extraction and small metadata previews use OS temporary storage.
Staging and verified recovery backups still require additional space, shown in the
operation review.

`--command plan --operation install|update|remove|uninstall` authenticates source metadata and returns the exact proposed package changes without running Qt or creating an installation. Install/update plans include dependency closure, before/after versions and known selected payload bytes (not a temporary-space estimate). Removal and uninstall planning use installed records and work without repositories, even after cache cleanup. Their approval fingerprints bind the installed records and explicit selection. Metadata/cache verification can still update authenticated trust checkpoints. Offline previews do not extract payloads; Apply verifies the selected archives before Qt runs, while `verify` checks all embedded repository files.

Pass the returned `plan_id` as `--expected-plan ID` on the matching modifying command to reject a changed installation, catalog or selection before running the worker. License acceptance remains separate. The GUI displays these changes in a review window before applying them. Cancel leaves packages untouched, and approval is bound to the displayed plan. Signed inline license documents are available in the review; other UX gate items remain in progress.

Running a separately downloaded manager with `--root EXISTING_ROOT` does not automatically replace the retained manager until a successful install or update operation. Cache cleanup, selected removal and all-package uninstall preserve the existing retained executable. The bootstrap's scope/archival key must match; arbitrary test binaries are not interchangeable.

See [architecture](../docs/architecture.md), [acceptance and limitations](../docs/client.md), and [release gates](../docs/production-readiness.md).

Choosing **Offline bundle** requires a ZIP path even when the last successful installation used online repositories. An empty or unreadable path fails before repository access. To reuse retained media choose **Last installation source** after an offline install. Removal and uninstall remain local. After either action, the installed view recomputes available profiles and workload selections from the remaining inventory. A loaded source catalog still offers removed packages for reinstallation.

## Python (RobotPy)

On an installer that offers **Python (RobotPy)**, select it on its own or
combine it with Java, C++ and Tools. For a terminal-only installation select
**Advanced selection** and choose `python-cli`. The same profiles work with
`--command install --profile python` and `--command install --profile python-cli`.
The editor profile needs the verified VS Code archive when offline. The
terminal profile includes Python, the SDK and Systemcore deployment files.

Use the helper under the installation folder. These examples start there.

```sh
robotpy="$PWD/robotpy/sdk/robotpy"
"$robotpy" new "$HOME/My Robot"
cd "$HOME/My Robot"
"$robotpy" test
"$robotpy" sim
```

In Windows PowerShell use the command file.

```powershell
$robotpy = (Resolve-Path .\robotpy\sdk\robotpy.cmd).Path
& $robotpy new "$HOME\My Robot"
Set-Location "$HOME\My Robot"
& $robotpy test
& $robotpy sim
```

In WPILib VS Code, use **WPILib: New RobotPy Project** and choose a new
folder. Open the project and use **WPILib: Select Python Interpreter** to
choose its `.venv` if needed. The WPILib test, simulation and debug commands
use this project environment. The helper copies the bundled Python runtime
into `.venv` and installs the hash-checked wheels there. Allow an extra
70–100 MB per project for the runtime in addition to the packages.
For an existing compatible project run `setup` from the
project directory. Use `setup --recreate` to move an older environment to a
backup beside the new one. Uninstalling the SDK preserves your projects and
environments. Reinstall the SDK to use the project helper again.

Run `check-deploy` to verify the local target cache without contacting a
controller. Only when ready to upload, use `deploy --team 1234` with your
team number, or **WPILib: Deploy RobotPy Project**. The beta 1 offline set
covers the starter, commands2, simulation and Systemcore. Additional packages
and other controller targets require a separate setup. The Linux x64
baseline is Ubuntu 26.04. Physical deployment qualification is pending.

## Download cache cleanup

Use `--command plan --operation clean-cache --root PATH` to review downloaded
files, their logical total size and the consequence for offline reinstallation.
Then pass `--command clean-cache --expected-plan ID --confirm-cache-cleanup`
with the same root. License consent does not authorize cache removal. The GUI
has a separate review and acknowledgment; Cancel removes nothing. Retry always
creates a fresh plan and requires fresh confirmation.

Cleanup removes recognized bundle ZIPs, content-addressed objects, partial
downloads and interrupted copies in that installation's reserved cache folders.
It preserves installed packages, user files, the retained manager/private worker,
installation state, unknown cache filenames and all TUF roots/checkpoints/proofs.
It does not recurse through cache subdirectories and rejects linked cache paths.
The approval fingerprint binds paths, sizes, timestamps and installed inventory,
not payload contents; corrupt cached downloads can also be removed. Files are
rechecked before unlinking. An interrupted cleanup can leave some cache files
behind; review and retry is safe because package installation is not modified.

Offline reinstall may need the original bundle and upstream archives afterward.
Online reinstall downloads them again while preserving trust and rollback history.
Package checks still need source metadata; after cleanup, choose a bundle or refresh
online. Selected-package removal and all-package uninstall remain entirely local.
Reported size is logical file content, not a promise of reclaimed disk space.
Complete removal of the retained manager and trust state remains separate work.

The GUI's **Installed packages** action and CLI `list` read local package records
and Qt inventory without a source refresh. Existing installations open in this
view automatically. The view labels installed versions without presenting them
as available updates; check a package source for installation/update choices.
Removal reviews show only explicit choices. Dependencies still required by other
installed packages cannot be removed, and unused dependencies are not silently
removed with their last consumer. Both confirmation and the bound plan are checked
again before the worker runs. The actual Qt inventory must match the complete
planned result before the manager saves new state.

## Proxy and TLS settings

Open **Network settings…** beside Package source to choose system proxy settings,
a direct connection, or a manual HTTP/HTTPS proxy. This one policy covers registry
and publisher metadata, manifests, package archives and external downloads. Saving
settings clears the previous catalog/retry so the next operation verifies again.
Settings can be changed while idle. Bundle operations without downloads and explicit verified-cache
operations do not require working proxy settings or an available CA file.

The default settings file is `WPILib/installer/network.json` beneath .NET's
per-user `LocalApplicationData` directory. Override it with `--network-config PATH`
or `WPILIB_NETWORK_CONFIG`; a missing explicitly selected file is an error for
online operations. Relative CA paths resolve against the settings file's folder.
An example manual configuration is:

```json
{
  "schema": 1,
  "proxy_mode": "manual",
  "proxy_url": "http://proxy.example.org:8080",
  "extra_ca_file": "corporate-root.pem"
}
```

`proxy_mode` is `system` (default), `direct`, or `manual`. Omit `proxy_url` outside
manual mode. Proxy URLs cannot contain credentials, paths, queries or fragments.
System mode uses [.NET's default proxy discovery](https://learn.microsoft.com/en-us/dotnet/api/system.net.http.httpclient.defaultproxy),
including its platform/environment configuration; direct mode bypasses proxies.

Manual proxy credentials entered in the GUI last only for the current session.
For CLI use, set `WPILIB_PROXY_USER` and `WPILIB_PROXY_PASSWORD`, or supply
`--proxy-user NAME --proxy-password-env VARIABLE_NAME`. The password value is read
from the named environment variable, never a command-line password argument.
Credentials are not written to the settings file and are assigned to the proxy,
not the origin server. A new process needs credentials again. Configurations using
OS-integrated authentication/PAC still need deployment-specific acceptance.

`extra_ca_file` is optional. It accepts up to 32 currently valid public root CA
certificates in a bounded PEM file; private keys, intermediates and server
certificates are rejected. System-valid TLS remains accepted. Additional roots
can resolve an otherwise unknown issuer, but cannot bypass hostname, expiry,
server-authentication usage or other certificate-policy failures. They affect only
this application, not the operating system trust store. There is no disable-TLS
option. A TLS verification failure does not permit fallback to cached metadata;
explicit cache verification remains a separate action under normal TUF checks.

## Offline Maven version indexes

The manager regenerates artifact-level `maven-metadata.xml` files and their
checksums after package installation, updates, removal, uninstall and recovery.
Gradle can discover locally available versions for dynamic selectors such as
`1.+`, `[1.0,2.0)`, `latest.release` and `latest.integration` without contacting
an online repository. All required artifacts, POMs and transitive dependencies
must still be present locally.

After copying or deleting Maven artifacts outside the manager, finish those writes
and run:

```sh
wpilib-manager --command refresh-maven-metadata --root /path/to/installation
```

This scans `/path/to/installation/maven`, including artifacts installed manually.
It also works on a standalone directory containing a `maven` subdirectory. The
command uses no network, bundle, Java or external metadata-fixer application.
On Windows use `WPILibManager.exe`; on macOS use the executable inside the manager
app's `Contents/MacOS` directory.

Existing or user-edited metadata is preserved by default. To explicitly back up
and replace conflicting artifact-level indexes, add `--replace-maven-metadata`.
The JSON result reports the backup location under
`.wpilib-manager/maven-metadata-backups/`. Package-owned metadata, plugin-prefix
maps and timestamped-snapshot maps are never replaced. Keep publisher-provided
snapshot maps when copying timestamped snapshots into the repository.

A refresh failure after package commit is reported separately as
`maven_metadata.status: "error"`, with repair instructions in the log and GUI.
Fix the reported problem and rerun the command; package changes remain committed.
See the [metadata contract](../docs/client.md#offline-maven-metadata) for ownership
and interruption behavior.

Identical standard Maven artifacts can be claimed by multiple installed packages.
Removing or upgrading one package retains files still claimed by another; different
versions coexist. Conflicting bytes at the same path are rejected. This applies to
Gradle plugin dependencies as well as project libraries. See the
[shared Maven contract](../docs/client.md#shared-maven-artifact-claims), including
publisher closure requirements and the distinction from manually copied artifacts.
