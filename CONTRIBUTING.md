# Development guide

## Prerequisites

Python 3.11+ is for build, publishing, and test tooling. .NET SDK 11.0.100 is pinned in `client/global.json`; NativeAOT targets .NET 11.0.0. Avalonia 12.1.6 is built from [pinned patched sources](client/vendor/avalonia/README.md); Git is required on build hosts. Qt Installer Framework 4.11.1 (Linux and Windows) and universal 4.11.0 (macOS) are pinned in `tools/ifw-lock.json`; the bootstrap verifies its archive hash. Download extraction requires `7z` or `7zz`.

On macOS, `tools/bootstrap_ifw.py` downloads the universal 4.11.0 archive from
[WPILib's public mirror](https://wpilib.jfrog.io/artifactory/api/download/thirdparty-tooling-local/qt-installer-framework/4.11.0/README.md)
when the local cache is empty. No credentials or manual cache setup are needed.
Qt's 4.11.1 Mac tools contain only Intel code. Verify both arm64 and x86_64
before updating the macOS pin.

On Ubuntu 24.04 build hosts, `bash .github/scripts/install-linux-dependencies.sh` installs Qt tool dependencies and the extractor using sudo; its package repositories are specific to that Ubuntu release. On other distributions, install the equivalent dependencies using the host package manager. Linux client compilation runs in Docker on an Ubuntu 22.04 baseline and includes its .NET SDK and native compiler; a host .NET SDK is only needed for managed development and tests. Verify that your user can run `docker info` before building. Native GUI tests additionally need a display or Xvfb. Clean Desktop acceptance uses host-only QEMU/KVM and xorriso; no packages are installed in the Desktop guest. These are development requirements, not end-user prerequisites.

Windows native builds require MSVC build tools and the pinned .NET SDK. macOS builds use the pinned .NET SDK, Xcode command-line tools and `sevenzip`; deployment target is macOS 14, with macOS 15 CI on Intel and ARM. Linux/Windows ARM client releases are not enabled.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[ci]'
python tools/bootstrap_ifw.py
```

On Windows use `python` and activate `.venv\Scripts\Activate.ps1`. Bootstrap IFW once: it refuses to overwrite an existing `.tools/ifw`. Never commit generated private keys. Use a new build directory for each fixture preparation run.

## Signing interoperability

For signing changes, run `python -m unittest -v tests.test_post_quantum`.
For offline root storage, also run
`python -m unittest -v tests.test_yubikey_roots tests.test_production_setup`.
These tests simulate age and the devices. For a hardware check, use disposable
roots and follow the [two-device handoff](deployment/yubikey-roots.md#in-person-handoff).

To check the native verifier without Qt, SDK packages or a GUI:

```sh
dotnet publish client/crypto-tests/CryptoTests.csproj -c Release -o build/crypto-probe
python tools/check_post_quantum.py --app build/crypto-probe/CryptoTests --work build/crypto-interoperability
```

Use `CryptoTests.exe` on Windows and a fresh `--work` directory. The fixtures
contain disposable private keys and must not be uploaded. Native client CI runs
this probe on each selected platform. See the [algorithm and format contract](deployment/post-quantum-signing.md).

## Fast local UI development

Use the managed Debug application while iterating on the UI. This compiles the same
Avalonia sources without NativeAOT publishing, Docker builds or launcher packaging.
The pinned .NET SDK and host graphics libraries are required. The first build prepares Avalonia sources and its XAML compiler; subsequent runs reuse the checked source cache and incremental outputs in the same work directory. A startup screenshot
check needs no Qt assets or fixture:

```sh
python tools/dev_ui.py --startup-only
```

It opens a native window, captures normal/minimum-size layouts and expanded details,
then exits. Reports and PNGs go to `build/dev-ui/`. On headless Linux, prefix the
command with `xvfb-run -a` (and unset `WAYLAND_DISPLAY` if it names an unavailable
Wayland session). The runner returns a failure for reported UI errors, missing
native windows, clipped status/actions or missing screenshots. Inspect the PNGs
for visual problems beyond those checks. The final expanded-details report also
walks routed Tab/Shift+Tab through enabled fields/actions and checks that the
accessible status exposes its current text. Dialog reports cover review controls,
Control+Tab license switching, proxy fields and cache cleanup. These are framework
keyboard/automation checks, not physical-keyboard or OS screen-reader acceptance.

For populated screens and operation reviews, prepare the fixture/native application
once using the commands in the next section, then reuse those inputs:

```sh
python tools/dev_ui.py
python tools/dev_ui.py --no-restore --report build/dev-ui/catalog.json
python tools/dev_ui.py --no-restore --report build/dev-ui/review.json --ui-command verify,install
```

The defaults use `build/client/assets`, the public manager in
`build/client/download`, and the single ZIP in `build/client-fixture/baseline`.
Override `--assets`, `--manager` and `--bundle` together to reuse another matching
build. Keep its bootstrap, signed bundle and public manager together; re-preparing
a fixture creates different trust keys. Rebuild those inputs when the worker,
runtime assets or fixture contracts change, not for each UI edit.

`--work build/dev-ui-NAME` isolates intermediate outputs for **all** project
references, compiled output, default reports and the disposable installation root
from other developers/native builds. `--root` overrides that installation root;
`--package`, `--profile` and repeated `--asset` select fixture content. `--build-only`
compiles without opening a window. After a successful build with the same settings,
`--no-restore` avoids another NuGet restore; omit it after dependency changes or when
switching between startup-only and fixture mode.

To inspect cancellation with the same fixture, use `--report` with
`--cancel-on 'Verifying offline bundle'`. The runner routes Escape through the
native window at that operation message and captures the available/requested states. Escape and the Cancel button share the
same preparation/apply boundary.
To retain a populated catalog, use `--ui-command verify,install` with
`--cancel-on 'Verifying offline bundle metadata'` and select a package.

To exercise an OS maintenance entry, pass `--maintenance-action modify` or
`--maintenance-action uninstall` with `--root` naming an existing disposable
installation, matching `--assets`/`--manager`, and a `--report` path. No original
bundle is needed; the entry reads local inventory. The uninstall review cancels
in report mode. Windows native acceptance separately launches the command stored
in the actual owned uninstall registration after deleting the original media.

Interactive Apply performs real operations in that disposable installation. Automated
`--report` reviews cancel without accepting changes. A modifying operation retains
the supplied **previously packaged** manager, not the current managed build. Native
acceptance is still needed for the current launcher's extraction, NativeAOT/trimming,
retained maintenance, private Qt runtime and platform integration. Startup-only
checks exercise empty layouts; use the fixture mode to inspect populated screens.

For the Linux OS accessibility bridge, install test-host packages `dbus-x11`,
`python3-gi`, `gir1.2-atspi-2.0` and `at-spi2-core`, then run:

```sh
xvfb-run -a /usr/bin/python3 tools/check_client_atspi.py --app build/client/download/wpilib-manager --work build/client-atspi --report build/client-atspi-report.json
```

For an existing Wayland session, add `--backend wayland`; the probe removes
`DISPLAY` to reject X11 fallback. On a test host with Weston installed, run:

```sh
bash .github/scripts/check-wayland-accessibility.sh build/client/download/wpilib-manager build/client-wayland-atspi build/client-wayland-atspi-report.json
```

The helper owns and cleans up its compositor. Both Linux backends also run
in the clean Desktop VMs using only preinstalled test libraries.

For focused real Orca speech checks, install test-host `orca`, `speech-dispatcher`
and `x11-utils`, then add `--orca --allow-test-desktop` to the AT-SPI command.
Only use that opt-in on a disposable display: Orca installs input hooks and the
probe changes window focus. It refuses to replace an already-running Orca. The
private speech server uses ALSA's null device; generated utterances are checked
without playing audio. A private Orca customization only makes its debug log
line-buffered, leaving its presentation behavior unchanged.

Add `--orca` to the Wayland helper for the same probe. It then runs Weston inside
an owned Xvfb display to provide an input seat and actual activation; the
application receives no `DISPLAY` and must still use Wayland. Without that option,
the helper retains its headless compositor. Clean Desktop tests use the real
GNOME compositor and preinstalled Orca. These checks cover focused field labels,
protected password announcements, privacy, and absence of layout class names;
they do not establish audible output, physical keyboard use, or complete installer
and maintenance journeys.

Use a fresh work directory. The harness creates a private D-Bus session and XDG
settings directories, exercises the actual native application's accessible actions,
and never saves the disposable proxy credentials. These packages are acceptance
tooling, not additional installer runtime requirements. Cleanup waits for portal
FUSE mounts to leave the private runtime directory after D-Bus exits. A cleanup
timeout fails the check and preserves that directory for diagnosis.

The Windows OS bridge harness uses Windows PowerShell 5.1 and UI Automation:

```powershell
powershell.exe -NoProfile -MTA -File tools/check_client_uia.ps1 -App build/client/download/WPILibManager.exe -Work build/client-uia -Report build/client-uia-report.json
```

It inspects only the launched native GUI process, invokes its Network settings
action, checks password value/text privacy, and cancels without saving. A successful
native CI artifact can be retested without rebuilding or running package suites:

```sh
gh workflow run client.yml -f accessibility_run=SUCCESSFUL_NATIVE_RUN_ID -f platform=windows-2022
```

For macOS, compile `tools/check_client_ax.swift` with `xcrun swiftc`, then pass the
same `--app`, `--work` and `--report` paths. The helper must already be authorized
as an Accessibility client by macOS. It reports a blocked check when authorization
is absent; it neither prompts nor changes TCC settings. Artifact-based runs can
select `macos-15` or `macos-15-intel` with the same `accessibility_run` input.
Linux can select `ubuntu-24.04`, and `all` runs every OS accessibility harness.

The evidence records both the application source revision and the harness revision;
a reused artifact does not validate later application changes. The normal Windows
native job also runs the harness against the application it just built.

For focused recovery-copy development, run the core contract executable with
`--recovery-copy-tests`. To exercise native OS copy callbacks and metadata APIs
without building Qt or the GUI:

```sh
dotnet publish client/recovery-tests/RecoveryTests.csproj -c Release -o build/recovery-copy
build/recovery-copy/RecoveryTests build/recovery-copy/report.json
gh workflow run client.yml -f recovery_copy=true -f platform=all
```

On Windows the probe is `RecoveryTests.exe`. This checks the backup-copy and
non-following directory/link metadata primitives, snapshots, bounded Qt settings,
maintenance entry arguments and journal contracts. The
structure checks can also run locally with `--recovery-structure-tests`. They
exercise restoration of directory/link metadata, dangling links and preservation
of unrelated children and live link targets; the integrated journal tests also exercise reviewed rollback and restart after
interrupted restoration. Windows
also captures actual typed uninstall-registration values and security with owned
fixture keys; use `--recovery-registration-tests` for only those contracts. Other
platforms check its identity/cancellation/platform guards. Windows journal contracts
also exercise reserved identities, publication interrupted after each value,
foreign changes, capacity preflight and publication at the exact capture limit.
This small probe uses fixture worker files; it does not establish actual Qt
installation rollback or recovery UI acceptance. Use `--recovery-tests` for managed
iteration and the packaged recovery harness below for actual Qt and retained maintenance;
the harness also damages payload and Qt preimages and requires recovery to reject
them before restoring the fixture and continuing retained maintenance.

For Linux sandbox-policy preparation, run the focused contracts and compile their
literal-path fixture with AppArmor's parser:

```sh
dotnet run --project client/tests/Tests.csproj -c Release -- --linux-sandbox-tests build/linux-sandbox-policy
apparmor_parser --skip-kernel-load --skip-cache --ofile build/linux-sandbox-policy/profile.bin build/linux-sandbox-policy/profile
```

These checks do not load host policy or require administrator access. They cover
verified executable selection, literal path escaping, stale/refused approvals,
unsafe policy files, activation failure/retry and real parser syntax. The setup
contracts inject a parser into a disposable administrator-storage fixture.

For populated guided-review screenshots, reuse a signed fixture with installed
VS Code or AdvantageScope and pass `--ui-command linux-sandbox-setup` to
`tools/dev_ui.py`. Report mode closes the review without invoking polkit.
The real-dashboard clean Desktop harness applies policy with its disposable VM
administrator credential, verifies loaded profiles, a visible AdvantageScope
window and an owned child with namespace/seccomp isolation, and checks that global
restrictions remain enabled. Some Electron children retain their zygote argv;
the report distinguishes those observed children from explicit renderer identities.
Interactive system polkit authorization remains a separate manual acceptance check.

## Manager source kits

Follow [source collection and verification](docs/self-contained-runtime.md#manager-source-kits)
when changing the worker, Qt, runtime or dependency locks. Verify the actual
application and use the [recipient procedure](tools/manager-kit.md) to check
local modifications. For focused tests run
`python -m unittest tests.test_manager_kit tests.test_prepare_manager_sources`.

## UI text resources

Keep source English readable using `T("Message")` or `F("Message {0}", value)` in
GUI code. Use complete sentence templates so translators can reorder arguments.
Run `python tools/ui_catalog.py` after changing UI text; CI checks that the embedded
English catalog matches source messages. Only the GUI translates core error summaries.
Use UTF-8 JSON in `client/app/translations/`; catalogs are embedded in NativeAOT and
must retain format argument indices. Protocol values and publisher-owned text stay unchanged.

Use `--language qps-ploc` with `tools/dev_ui.py` to capture expanded/accented text.
Inspect populated reviews and minimum-size windows as well as startup. This test
language requires automated report mode. English is currently the only shipped
human language; adding translations does not establish native screen-reader,
right-to-left or locale-formatting acceptance.

## Build the full first-release catalog

After prerequisite setup, use `tools/prepare_coordinated_release.py` with
`packaging/release.json` to assemble all 24 components from direct producer inputs,
including Java/C++, tools, editor and Python API docs. The SDK baseline is `2027.1-1.0-beta`.
The guide is a separately pinned snapshot. RobotPy is excluded. This downloads and packages the real payloads
and needs substantially more disk space and time than the synthetic fixture.
Build on the target host; leave `--target` unset to select it automatically.

Linux additionally needs the pinned rebuilt debugger. The builder script uses the signed Ubuntu snapshot from the original build to keep compiler updates from changing the locked binary. To build it locally, use
fresh work/output directories:

```sh
bash tools/build_linux_debugger_image.sh
python -m installer_tooling.gdb_rebuild --work build/gdb-build --output build/gdb-release --jobs 4
python tools/prepare_coordinated_release.py --manifest packaging/release.json --work build/first-release-input --cache build/upstream-cache --debugger-inputs build/gdb-release/payload
```

On Windows or macOS, prepare the catalog without that Linux-only input:

```sh
python tools/prepare_coordinated_release.py --manifest packaging/release.json --work build/first-release-input --cache build/upstream-cache
```

Then build the matching native application on any supported host:

```sh
python tools/build_client.py --source build/first-release-input/registry-source.json --ifw .tools/ifw --assets build/first-release-client/assets --output build/first-release-client/download
```

On macOS, append `--macos-adhoc-signing` to exercise the signed app layout without
production credentials. The public executable/app is under
`build/first-release-client/download/`, and its downloadable ZIP is
`build/first-release-client/manager-application.zip`.

The offline package ZIP is under `build/first-release-input/bundle/`. The Microsoft
editor archive stays separate in `build/first-release-input/`; its exact filename
is recorded as `editor.download_name` in `acceptance-input.json`. For a connected
GUI test, pass `--bundle PATH_TO_BUNDLE_ZIP`: the wizard defaults to downloading
missing upstream archives directly, after review and license acceptance. For an
offline test, add `--asset PATH_TO_EDITOR_ARCHIVE --no-download-assets`.
CLI bundle installs only fetch missing archives with explicit `--download-assets`.
Use `--root PATH_TO_DISPOSABLE_INSTALLATION` for a local test; omitting it selects
the configured fixed release root. Keep the application and bundle's trust matched,
and use the exact editor archive named by that bundle. Do not distribute the whole
input directory: it contains disposable private signing keys under `keys/`.

Bulk bundle snapshots, package staging and Qt extraction use private directories
beside the destination, not the current working directory or a RAM-backed `/tmp`.
The launcher and small metadata previews still need OS temporary space. Review
the manager's per-filesystem space estimate; it also covers retained media and
pre-operation recovery backups. Pure UI changes do not require rebuilding these
package or editor inputs.

Catalog preparation requires a new `--work` directory on each run; downloaded
upstream archives are reused from `build/upstream-cache`. These are development
builds with disposable trust, not production releases. Building does not run native
acceptance; the [CI ownership](#ci-ownership) section describes
the full-catalog gate and reuse of an already tested Linux debugger artifact.

## Client build and local checks

These commands build a small synthetic fixture, not the complete WPILib catalog.

```sh
python tools/prepare_client_fixture.py --ifw .tools/ifw --work build/client-fixture
python tools/build_client.py --source build/client-fixture/demo/registry-source.json --ifw .tools/ifw --assets build/client/assets --output build/client/download
```

The selected client lives in `client/`. `tools/build_client.py` publishes both the private native application and the public native launcher, then embeds the application, libraries, public bootstrap and Qt assets into that launcher. On Linux both publishes run in Ubuntu 22.04 Docker; on Windows/macOS they run on the native host. Build warnings are errors, including NativeAOT/trimming diagnostics.

The executable is `build/client/download/wpilib-manager` on Linux, `WPILibManager.exe` on Windows, or `WPILib Manager.app/Contents/MacOS/wpilib-manager` on macOS. Build output includes a ZIP preserving Unix modes and a dependency audit. The bootstrap supplied to the build fixes public trust, target, season, and channel. Fixture bootstraps authorize disposable test repositories only.

On macOS, `--macos-adhoc-signing` exercises the signed worker/private-app/launcher
layout without credentials; the native client matrix uses this mode. It preserves
complete private bundles during extraction and verifies signatures after ZIP
round trips and retained maintenance. This is not Developer ID or notarization
acceptance. The protected `manager-release.yml` workflow uses the established
`APPLE_*` secrets, requires an explicit bundle version, and notarizes/staples each
app before embedding it. See [the signing handoff](deployment/ci-signing.md#platform-signing-policy).

For the offline client lifecycle on Linux:

```sh
xvfb-run -a python tools/check_client_offline.py --app build/client/download/wpilib-manager --baseline build/client-fixture/baseline/*.zip --candidate build/client-fixture/candidate/*.zip --work build/client-fixture/native --report build/client-fixture/report.json
```

For a focused offline GUI/lifecycle checkpoint across all native targets, use
`gh workflow run client.yml -f suite=offline -f fixtures_only=true -f platform=all`.
This builds the current standalone application and runs fixture installation,
upgrade, removal, empty-uninstall and retained-maintenance checks, without
rebuilding real dashboard packages. The default extended run still includes real
packages. This selection does not replace online, accessibility or recovery
acceptance when those paths change.

For authenticated online tests, prepare with `tools/prepare_client_online.py`, build against its `online-source.json`, and invoke `tools/check_client_online.py`. Pass `--https` to the preparation command for disposable TLS roots and authenticated proxy checks, as used by the native client matrix. The default remains loopback HTTP for focused compatibility tests. Both modes use an expired/rotated root history; never use these fixture bootstraps or CA keys for deployment.

Online discovery refreshes trust; the GUI's subsequent operation review replays
the already loaded catalog from its authenticated cache, rechecking signatures,
expiry and rollback floors without HTTP requests. Apply still refreshes online
and must match the reviewed plan. Hash-named catalog bodies can be reused during
that refresh, but the current signed metadata must still authenticate them. Root
rotation probes and timestamps are never suppressed by this optimization.
Catalog reuse changes only review metadata access; online payload downloads,
including a missing upstream editor archive, remain enabled. With unchanged
metadata and no new root rotations, a warm refresh uses two HTTP requests per
repository (next root and timestamp), and review adds none.
`dotnet run --project client/tests/Tests.csproj -c Release -- --online-catalog-tests`
checks the transport-cache boundaries. The native online suite measures warm
refresh/review request counts and requires expired review metadata, corrupted
cache bytes and invalid fresh Apply metadata to fail before mutation.

For representative school TLS inspection, reuse the matching HTTPS fixture and
public application:

```sh
python tools/check_client_school_tls.py --app build/online-fixture/download/wpilib-manager --fixture build/online-fixture --work build/school-tls --report build/school-tls-report.json
```

Use the platform's application path and, on headless Linux, run under Xvfb.
The fixture uses independent origin and
inspection CAs, both in the test workspace; it changes no system trust store.
It checks GUI certificate guidance, settings cancellation, root catch-up,
metadata/archive tampering, upgrade retry, invalid inspection certificates, and
retained offline maintenance. It runs on every native CI target and publishes
reports/screenshots without the generated CA keys. This is representative
interception acceptance, not certification of a school's particular appliance.

For mirror acceptance, prepare the HTTPS fixture with `--mirrors` before building
its matching application, then run `tools/check_client_mirrors.py --app APP
--fixture FIXTURE --work FRESH_WORK --report REPORT.json`. This uses two local
HTTPS endpoints with identical signed public objects and process-local fixture
trust. It checks availability fallback, interrupted-payload resume, shared
rollback history, verification failures, cache behavior and offline operation.
The native CI matrix includes it. Do not use fixture CA keys or bootstraps in a
release, and do not treat these local endpoints as production replication evidence.

On macOS, the client offline harness denies IPv4/IPv6 TCP/UDP networking while
allowing only the private coordinator's Unix socket paths. It probes both permitted
IPC and forbidden socket operations before installation. Run
`python -m installer_tooling.client_isolation` for the same fast preflight without
building packages. This changes only test isolation; the shipped client has no
Seatbelt profile. Qt-only publication acceptance keeps its existing policy.

For private-worker ownership checks, the core contracts include subprocess tests
for abrupt manager termination and startup failure. After building the client,
check the actual pinned Qt engine with the managed core test executable:

```sh
python tools/check_worker_lease.py --tests client/tests/bin/Release/net11.0/Tests.dll --assets build/client/assets --work build/worker-lease --report build/worker-lease-report.json
```

Use a fresh work directory and the test output path from your build (an isolated
`--artifacts-path` changes it). The check serves a loopback-only empty repository,
terminates only its own manager child, and allows Qt to exit after releasing the
controlled request. It verifies lock ownership during repository loading, not
recovery from interrupted package mutation. Native CI runs it on every target.

The core contract executable also supports `--coordinator-tests` for private IPC,
apply acknowledgment, cancellation and memory-only network handoff, and
`--coordinator-process-tests` for abrupt frontend termination. Both run in the full
core suite on every native target. The process tests launch and terminate only
their own children and use a bounded synthetic mutation delegate under the actual
installation lease; they do not substitute for Qt interruption/recovery acceptance.

For interrupted-operation recovery, run `tools/check_operation_recovery.py` with
`--tests` pointing to the built core contract executable, matching `--assets` and
`--app`, signed `--baseline` and `--candidate` bundle ZIPs, and fresh `--work` and
`--report` paths. On headless Linux, use Xvfb. The development test process pauses
at journal boundaries and the harness terminates only its owned child; the shipped
application exposes no fault injection switch. Recovery and subsequent retained
maintenance use the packaged native app. `--managed-recovery` is a faster local
iteration option and does not establish packaged acceptance. The native matrix
runs the packaged mode on every target. These are process-termination checks;
the harness also terminates the actual Qt worker after an observed owned-file
change during install, update, removal and uninstall. It requires verified rollback,
preserved user files, retry and retained maintenance. Reboot and storage-fault
acceptance remain separate. Use repeated `--scenario install-qt-partial` (or
another reported scenario name) for a focused retry; the report records this
selection and does not claim the omitted scenarios. Tiny fixture operations may
finish before the observer can terminate Qt. Such misses are recorded and their
fixtures preserved; the harness retries only that scenario, at most five times.
Only a nonzero termination after an observed owned-file change counts as partial
mutation acceptance.

The core contracts also accept `--mac-metadata-tests` for focused signed-attribute
validation. On macOS they exercise the real native API, including empty, missing
and changed values, unrelated OS attributes and link rejection. Other targets test
schema validation and reject nonempty macOS declarations. Native macOS fixtures
include signed code-signature metadata, Finder information and resource forks;
the recovery harness changes/removes declared metadata after install and upgrade,
then restores the fixture and completes retained maintenance. These fixture values
are synthetic, not valid Apple signatures. Real dashboard acceptance uses upstream
metadata; code-signing/notarization qualification remains separate.

For launcher output handling, `python tools/check_launcher_output.py --work
build/launcher-output --report build/launcher-output/report.json` builds the real
NativeAOT launcher around a bounded synthetic native child. It checks normal
forwarding, preserved child errors, disconnected readers, and simulated failed
writers; Linux also uses `/dev/full` for a real full-output-device case. The
`launcher-output.yml` matrix runs these focused checks without rebuilding Qt or
package fixtures. Dispatch it through the existing client workflow with
`gh workflow run client.yml -f launcher_output=true -f platform=all`. This tests launcher transport, not installation or GUI behavior.

For a repeatable preview comparison, use the same signed bundle, selection and matching trust bootstrap with both applications:

```sh
python tools/benchmark_client.py --app before=/path/to/old/wpilib-manager --app after=/path/to/new/wpilib-manager --bundle /path/to/bundle.zip --package org.wpilib.cpp --report build/preview-benchmark.json
```

The benchmark performs one warmup, alternates application order, rejects different plan fingerprints, and reports three measured runs with native phase timings. It creates no installation. Its local warm-cache timings include the public launcher but do not predict cold USB or network performance. Add repeated `--asset PATH` arguments to measure sidecar prerequisite checks too.

For focused manager-update discovery/staging checks, run the core contract
executable with `--manager-update-tests`. Set `WPILIB_CORE_TESTS` to its absolute
DLL or NativeAOT executable path and run `python -m unittest -v
tests.test_manager_updates_client` for real signed-feed, expiry, rollback and
cache interoperation. The native client matrix runs these checks on all targets.
Their staged executables contain inert fixture bytes; these checks do not execute
an updater or establish platform-signing, restart or replacement acceptance.

The synthetic offline lifecycle also checks one approved install with new, updated and unchanged packages, a repeated install without consent or staging, stale approval rejection and selection reset after local uninstall. The online run checks a retired community publisher, empty offline path rejection after online use, and repeated signed renewals with one four-file proof per accepted repository. It checks payload corruption during a real reinstall because unchanged selections need no payload. The recovery suite includes termination between Qt commands with `--scenario install-between-qt-operations`.

## Contrast development checks

The managed runner accepts `--contrast light` or `--contrast dark` with
`--startup-only` or `--report`. These report-only switches exercise high-contrast
palettes without changing the host's settings. Reuse a populated fixture to inspect
package choices, reviews, licenses, network settings and minimum-size layouts.
The runner rejects a requested palette that is missing from the main UI reports.

`tools/check_client_contrast.py` is a separate Linux test that supplies a private
D-Bus settings portal and sends real preference-change notifications. Pass an
application path, fresh `--work` directory and `--report`; add `--backend wayland`
inside an existing Wayland session. It requires the host's GI test tooling and
uses private settings, cache and runtime directories. It does not change desktop
preferences or select a palette through the application's override switch.
`tools/check_client_palettes.py` captures populated license reviews and network
settings for both palettes on a delivered application. Supply `--app`, `--bundle`,
a fresh `--work`, and `--report`. Windows CI first runs its `--settings-only` preflight before building, then runs
`tools/check_client_windows_contrast.py --allow-desktop-settings` on its disposable
runner; that test changes actual contrast settings, checks an already-open native
window, and restores the original flags and effective colors in `finally`. If
Windows initializes a previously unset default contrast scheme, the report records
that name; an existing scheme must be restored exactly. Do not use that
opt-in on a desktop whose settings must remain untouched. The Linux Wayland helper
accepts `--contrast` as a fourth argument to add live portal transitions.

Managed results do not establish native OS integration or screen-reader usability.

## C# formatting

Use the pinned [CSharpier](https://csharpier.com/docs/Installation) local tool for C# and project-file formatting:

```sh
cd client
dotnet tool restore
dotnet csharpier format .
dotnet csharpier check .
```

The formatter uses four spaces and a 100-column wrapping target. Keep braces around conditional and loop bodies; `.editorconfig` also enables the corresponding IDE diagnostic. Comments should explain trust boundaries, ordering constraints and platform behavior rather than repeat the statements. The client workflow checks formatting before native builds.

## Publishing and tooling tests

```sh
python -m unittest discover -v
IFW_PATH=.tools/ifw python -m unittest discover -v
python -m installer_tooling --help
wpilib-installer-tools --help
```

PowerShell uses `$env:IFW_PATH='.tools/ifw'`. Tests requiring Qt skip when IFW is absent; a passing run with skips is not native acceptance. Publication CI installs the tooling as a wheel before testing, so package resources and the renamed namespace are exercised.

`installer_tooling.qt_engine` builds the private worker and reads Qt inventory. `installer_tooling.reference_client` is the Python acceptance adapter used by publication gates and regression tests. It is not the installed client. The on-disk installation/cache schemas, package IDs, repository formats, and archival policies are shared contracts; reorganizing code is not permission to change them.

## CI ownership

Use a lighter validation cadence during implementation (also recorded in `AGENTS.md`):

1. Iterate with the local UI runner, focused C# contracts and relevant Python modules.
   Inspect changed states and minimum-size screenshots. Once a check passes, repeat
   it only after a relevant change or new evidence of a problem.
2. At a coherent feature checkpoint, run affected local native acceptance. Shared
   trust, download, installation/cache and packaging changes need their integration
   suites; presentation-only edits do not require rebuilding real SDK/editor bundles.
3. Before declaring cross-platform completion, validate the final code on the
   relevant platform matrix. Run full SDK/editor/Desktop gates for affected behavior
   and milestone/release acceptance. Explicit user requests for full CI take priority.

Batch pushes at feature checkpoints, avoid duplicate dispatches for a SHA already
being tested, and continue independent implementation while CI runs. Report which
checks passed and which are still pending; managed UI checks are not release evidence.

The client, UI, Desktop-real and tooling checks run on matching PRs and main
pushes. `package-validation.yml` owns package checks on PRs and explicit dispatches;
on main the coordinated workflow calls it using the same path selection. It
shares the already accepted Linux debugger artifact with the full-catalog build.
Windows/macOS SDK jobs do not wait for a debugger within package validation.
Manual runs can select one suite and platform. Matching manager/bundle artifacts
must retain their trust bootstrap; binaries from different fixture authorities
are not interchangeable merely because they share a source commit.

UI C# edits under `client/app/` select lightweight UI checks. Core/launcher and
build-input changes select native gates. App operation changes still require
explicit native acceptance at a coherent checkpoint. Main always builds the full
offline release, including for documentation-only merges, as requested.

| Entry point or reusable job | Role |
| --- | --- |
| `client-ui.yml` | Managed compilation, formatting, contracts and minimum-size screenshots. |
| `client.yml` / `client-native.yml` / `client-macos.yml` | Native fixture acceptance and Desktop/accessibility gates. Manual `suite=offline`, `online`, or `extended` selects the additional real-dashboard and destination checks. |
| `launcher-output.yml`, `recovery-copy.yml` | Focused native launcher and recovery checks without SDK package rebuilds. Also selectable through `client.yml`. |
| `package-validation.yml` | One entry point for SDK, editor and dashboard validation. Path selection preserves the previous ownership filters; `suite` and `platform` allow focused manual runs. |
| `sdk-native.yml`, `editor-packages.yml`, `dashboard-releases.yml`, `package-macos.yml` | Reusable implementations of package-specific build/upgrade/lifecycle checks. They have no independent automatic triggers. SDK upgrade fixtures use the current production recipes. |
| `linux-debugger.yml` | Build pinned debugger sources and verify Python-free relocation/debugging. Main builds it once and shares the handoff; manual runs may supply `debugger_run`. |
| `tooling.yml` | Publishing/tooling contracts and native Qt gates; includes workflow and production-provisioning contracts. |
| `ifw-notices.yml`, `windows-user-isolation.yml` | Focused provenance and Windows test-infrastructure probes, also selectable through tooling. |
| `desktop-real.yml` / `desktop-acceptance.yml` | Real dashboard preparation and reusable clean Ubuntu Desktop VM acceptance. Existing matching application artifacts can be retested. |
| `coordinated-release.yml` / `first-release-native.yml` / `first-release-macos.yml` | Main development manager/bundle builds and full-catalog acceptance. Tag publication requires every platform. Manual options include platform selection, debugger reuse and Windows network diagnosis. |
| `elastic-release.yml`, `advantagescope-release.yml` / `dashboard-publish.yml` | Manual independent dashboard preparation/acceptance; publication requires a tag and explicit opt-in. |
| `registry-renewal.yml`, `publisher-release.yml`, `offline-bundles.yml` | Ordered production registry/package/bundle publication, plus separately enabled operational schedules. |
| `manager-release.yml` / `manager-macos.yml` / `client-publish.yml` | Production-trust NativeAOT manager build, Developer ID/notarization on macOS, exact final-binary offline acceptance, then identical publication to both endpoints. Windows Authenticode remains deferred. |
| `publication-maintenance.yml` | Daily publisher/manager renewal after enablement; manual frozen-generation recovery from a validated original run. Uses `publisher-renewal.yml` and `publication-resume.yml`. |

See [production provisioning](deployment/production-setup.md) before tagging a
production release. No production keys are required for main or manual development
builds. The former `first-release.yml`, `sdk-packages.yml`, `client-offline.yml`,
`client-online.yml`, and `client-macos-release.yml` entry points were consolidated.
Update externally configured required-check names when adopting these workflows.

Example dispatches:

```sh
gh workflow run client.yml -f platform=all
gh workflow run client.yml -f platform=ubuntu-24.04 -f desktop=false
gh workflow run package-validation.yml -f suite=editor -f platform=macos-15
gh workflow run package-validation.yml -f suite=sdk -f platform=macos-15 -f preflight_only=true
gh workflow run desktop-real.yml
gh workflow run desktop-acceptance.yml -f application_run=RUN_ID -f release=all -f require_real=true
gh workflow run coordinated-release.yml -f platform=all -f debugger_run=SUCCESSFUL_SDK_RUN_ID
```

For a Windows runner-loss investigation only, the SDK and full-catalog workflows
accept `network_diagnostic=true` with their Windows selector. This runs the real
lifecycle with networking enabled and labels the workflow and reports as
diagnostics. Such results do not qualify as offline or release acceptance. Normal
dispatches and push/PR checks retain network isolation. Windows SDK progress
records include memory and volume capacity before and after manager operations.

Long Windows SDK and full-catalog checks run as a disposable non-administrator
with an outbound firewall block scoped to that account. The runner and Azure
service accounts keep their existing network policy. A private kill-on-close job
owns the acceptance process tree, including detached tools; the controller checks
external denial, local IPC, profile identity and runner connectivity. The focused
native controller check is `gh workflow run tooling.yml -f native_probe=windows-user-isolation`.
It does not rebuild SDK packages or establish full-catalog acceptance.

The full-catalog gate can reuse a successful SDK run's `linux-gdb-candidate`
artifact; the importer rechecks its exact locked inventory. Omitting
`debugger_run` builds that candidate in the milestone run. Use a fresh private
directory for `tools/prepare_coordinated_release.py --manifest packaging/release.json --cache CACHE --work PATH`; it creates disposable
signing keys that must never be uploaded with results. The native acceptance
requires an otherwise empty release root. Linux orchestration uses a private
disk-backed home in a network-disabled container; Windows/macOS host orchestration
is restricted to disposable CI runners. After successful offline acceptance, each
platform uploads two matching downloadable artifacts for 14 days:
`full-catalog-RUNNER-manager` (the application ZIP), `full-catalog-RUNNER-bundle`
(the package bundle, catalog, acceptance manifest and `EDITOR-DOWNLOAD.md`).
The download instructions and job summary provide Microsoft's locked editor URL,
filename, size and SHA-256. Obtain that archive directly from Microsoft; its
[binary license](https://code.visualstudio.com/license) does not authorize rehosting
it here. The editor archive used within CI is never uploaded.
Download both GitHub artifacts from the same run and platform; extract the application ZIP to preserve
executable modes and macOS app structure. Launch with `--bundle`; connected GUI
users can let the manager fetch the matching editor from Microsoft. For offline
use, acquire it in advance and add `--asset PATH --no-download-assets`, as described
in [the local build instructions](#build-the-full-first-release-catalog).
These use disposable development trust; macOS is ad-hoc signed, not notarized.
Diagnostic runs upload evidence only. User profiles and private keys are never
uploaded.

The client (including all parallel Mac jobs), editor, SDK and tooling workflows cache hash-pinned public IFW archives and Python dependencies. Linux native client jobs also cache and share NuGet packages between the host and compiler container through `NUGET_PACKAGES`. Windows/macOS use native NuGet restore: hosted-runner measurements showed that restoring their large expanded package caches cost more than downloading packages. IFW cache hits are rehashed against `tools/ifw-lock.json` before extraction. BuildKit caches Linux compiler/runtime layers; `WPILIB_CLIENT_IMAGES_READY=1` is set only after the workflow builds and loads both exact Dockerfiles. Local builds keep building their images normally. Package payloads, editor sidecars, temporary signing keys, installations and acceptance caches are excluded from these caches.

The reusable native jobs change check names (`native-linux / native`,
`native (...) / native`, `native-sdk-linux / native-sdk`, and
`native-sdk (...) / native-sdk`). Update externally configured required checks if
they reference the former names. Do not require path-filtered workflows for every
PR: an intentionally skipped workflow will not report success. CI names alone do
not configure branch protection or authorize a release. Follow every dispatched
required run to completion. CI uploads reports, hashes and logs as build artifacts
for release acceptance.

## Installation compatibility

Package IDs, `.wpilib-manager.json`, verified cache locations, Qt inventory and trust formats are compatibility contracts. Changing source layout does not change them. Development installs default to `~/wpilib-packages`; the installed manager discovers its existing root, and `--root` selects an installation explicitly. No existing installation is moved automatically. Production must preserve the [approved fixed roots](docs/production-readiness.md#fixed-installation-roots) of the current WPILibInstaller-Avalonia installer. The first release requires removal of an existing same-root legacy installation before a fresh install; in-place legacy migration is outside the milestone. Release roots, conflict detection, editor/tool discovery and per-user application entries are implemented; exact-release and manual acceptance remain required. Arbitrary fixture roots do not establish fixed-root acceptance. Use released `2027.1-1.0-beta` artifacts as the test baseline, generating a lower-version SDK cohort for manager upgrade coverage.

The bootstrap's optional `wpilib_year_folder` selects those release defaults,
the guided fresh-install UI and maintenance workload controls. It is required for
production configuration;
omitting it retains the development interface. The fixture preparation tool sets
it to the beta release’s `2027` folder, while acceptance still passes an
explicit disposable `--root`. Use `--ui-command verify,wizard-check,install` with
the managed UI runner and a matching release-configured fixture to capture all
workload combinations, preserved customization, source/ready/advanced screens and
a canceled change review. Run `--destination-tests` on the core contract executable
for root derivation, same-root legacy rejection and Linux/macOS alias contracts. The
extended offline workflow runs `tools/check_linux_destination.py` on Linux, with
disposable HOME/XDG directories and Docker networking disabled. Its development
fault driver interrupts publication after the compatibility-link barrier; the
native manager must then reject foreign links and finish intact recovery. Real
editor discovery remains a separate acceptance requirement. On macOS the same
workflow runs `tools/check_macos_destination.py` in a network-denied sandbox,
including the historical GradleRIO `.wpilib` alias, publication interruption,
foreign-link rejection and retained maintenance through the alias.

For maintenance workload changes, run the core executable with
`--workload-selection-tests`. Use `tools/dev_ui.py --maintenance-action modify
--root PATH` with a disposable installed release and matching assets/manager to
inspect inventory-based Java/C++/Tools choices, including partial installations.
For combination checks, omit `--maintenance-action`, supply the matching `--bundle`
and a `--report`, and use `--ui-command list,maintenance-workloads-check`.
This checks all eight combinations, source refresh, shared/custom package preservation
and Advanced selection without applying package changes. Inspect normal and
minimum-size screenshots. Native acceptance must additionally cover retained
maintenance with the original media unavailable and workload refresh after removal.

For a focused cross-platform check of manager provenance, upstream notice collection
and macOS bundle-layout contracts, without Qt or SDK packaging, use:

```sh
gh workflow run tooling.yml -f platform=windows-2022 -f build_evidence_only=true
```

Select another supported runner or `all` as needed. This mode validates Python
build contracts only; it does not establish NativeAOT or release acceptance.

For the Gradle shutdown integration, the core test executable accepts
`--gradle-daemon-probe SDK_ROOT PACKAGES_JSON`. Supply a disposable extracted SDK
with its signed JDK/Gradle package records and run it with a private test HOME
containing `.wpilib-disposable-test-home`. It starts a real daemon, verifies that
Gradle-only maintenance detects it, refuses missing consent, gracefully stops the
reviewed daemon, and checks normal wrapper-cache seeding. Do not point this probe
at an ordinary user profile or installation.

## Maven metadata validation

For generation, removal, ownership, checksum and interrupted-write contracts:

```sh
dotnet run --project client/tests/Tests.csproj -c Release -- --maven-metadata-tests
```

The native client fixture includes two packages contributing versions to a shared
Maven artifact. Its lifecycle acceptance verifies indexes after package changes,
plus standalone CLI refresh after external additions/removals. SDK acceptance
also invokes `tools/check_maven_resolution.py` with its existing network isolation.
It uses fresh Gradle homes for dynamic prefixes, ranges, latest release/integration,
timestamped snapshots and external artifact changes. To reuse a locally installed
disposable SDK and matching manager without rebuilding SDK packages:

```sh
python tools/check_maven_resolution.py --manager build/client/download/wpilib-manager --sdk /path/to/disposable-sdk --work build/maven-resolution --report build/maven-resolution.json
```

The standalone probe uses Gradle `--offline`; OS-level network isolation belongs to
the enclosing acceptance runner. These tests do not replace final-code platform
acceptance or production artifact checks.

Shared Maven ownership contracts run with `--maven-artifact-tests`; publisher
validation is covered by `python -m unittest tests.test_maven_artifacts`. The normal
native fixture also shares an artifact between independent publishers and checks
original-owner removal and old-version retention during upgrade. Recovery acceptance
includes `--scenario remove-maven-reconciled`, which terminates the operation after
shared files are reconciled but before completion is recorded. The SDK Maven probe
also compiles a vendor library/plugin against the installed SDK and tests the plugin
marker and shared transitive dependency from a fresh offline Gradle home.

## Parallel macOS client acceptance

Normal `client.yml` acceptance on main and PRs routes both Mac targets through
`client-native.yml` to `client-macos.yml`. The temporary cross-build experiment
entry point has been removed. A focused manual run uses the normal selector:

```sh
gh workflow run client.yml --ref BRANCH -f platform=macos-15-intel -f desktop=false
```

Each Mac target uses one ARM build job, one ARM trust job and three native
acceptance lanes. Feature-branch pushes alone do not run the main matrices;
opening a PR enables the usual PR workflows. Client acceptance does not publish
packages or load production signing secrets.

Each manager is built once on ARM with its matching signed fixtures. Independent
lanes run offline/UI/sidecar/core/crypto/recovery/accessibility checks,
online/cache/manager-update checks, and mirror/school-TLS checks. Intel lifecycle and
integration execute natively on `macos-15-intel`; ARM uses `macos-15`. Expensive
trust-fixture generation stays on ARM, with the Intel trust/archival executable
running under Rosetta. The same 39 trust checks remain enabled. Native crypto
interoperability also runs on each target, using signatures prepared on ARM.
Trust and public-fixture checks start after the build, alongside the already waiting
online receiver. Only the two builds and two online receivers start immediately,
so the transfer does not require more than the standard five concurrent Mac slots.
This preserves client coverage, but does not establish production Developer ID,
notarization, full SDK or hardware acceptance.

The measured experiment found Intel cross-compilation substantially faster on ARM,
while Rosetta was slower for lifecycle tests. The workflow therefore optimizes
elapsed completion time through independent jobs, at the cost of more concurrent
runner slots. Native lifecycle checks, runner queues and artifact transfers determine the
critical path.

`build_client.py --target macos-x64` selects the Intel NativeAOT application and
launcher while Python and the .NET SDK remain native ARM. Its signed bootstrap
must match that explicit target. The default remains the host architecture;
cross-compilation is supported only between the two Mac architectures. The
fixture tools accept the same target. Architecture auditing requires thin manager
entrypoints and compatible private Mach-O dependencies. Qt is universal.

Each online receiving job creates a fresh `age` identity and uploads only its public
recipient. ARM seals the matching fixture archive for that recipient using
[age](https://github.com/FiloSottile/age); only authenticated ciphertext is uploaded.
Offline and network jobs receive an allowlisted public archive and generate fresh transport
TLS keys locally. The encrypted online-state handoff includes disposable signing keys needed
for live renewal and expiry tests. Plaintext fixtures, signing keys and receiver
identities are never uploaded. The identity stays on its receiving runner and is
removed after acceptance; ciphertext/public-recipient artifacts expire after one
day. No persistent CI secrets or production trust are involved. Decryption checks
the repository, run, attempt, source SHA and target before extraction. Only unsigned
harness paths are relocated; signed metadata and binaries remain unchanged.

The build and online jobs exchange current-run artifacts while running, with
bounded waits. Offline and trust jobs use normal build dependencies. **Use “Re-run all jobs” for this
pipeline:** a fresh attempt needs new receiver identities and a new encrypted
handoff. Public inputs and evidence are attempt-scoped, and the downloadable
manager is replaced by the new attempt. Retrying only failed consumers cannot
recover identities from destroyed runners. A canceled or failed producer causes bounded consumer failure.

`test-client-RUNNER` remains the downloadable manager artifact. Per-lane evidence
contains architecture, lifecycle and timing reports with no private keys. Artifact
presence alone does not imply acceptance: require the complete workflow to pass.
`tools/profile_acceptance.py --report FILE SCRIPT [ARGS...]` measures phase wall
time and root-key/signing/verification/subprocess costs. Counters cover only the
instrumented Python process; child Python work appears in subprocess wall time.
They are not a decomposition of all CPU time. `age` is a CI dependency installed
with Homebrew; it is never shipped in the manager.

Sidecar rejection bundles are signed during fixture preparation on ARM and
transferred as public ZIPs. Native checks still verify each expected rejection;
they do not need the producer’s private keys. Older local sidecar fixtures can
prepare these bundles on demand using their existing disposable keys.

## Main and tagged Mac release builds

The coordinated workflow uses `first-release-native.yml` to route Mac targets to
`first-release-macos.yml`. Both Intel and ARM catalogs, publisher handoffs and
matching development managers are prepared on `macos-15`, with an explicit target.
Public bundle
and manager candidates transfer to the requested native runner for the existing
fixed-root installation, offline Java/C++ projects, editor and retained-maintenance
acceptance. Microsoft's editor is acquired privately from its pinned upstream URL
on that runner; neither it nor disposable signing keys enter transfer artifacts.
The accepted development manager and bundle retain their existing artifact names.
Publisher handoffs uploaded by the build are candidates: coordinated publication
still waits for the entire native acceptance workflow and the other package gates.

On release tags, `manager-worker.yml` builds the private Qt tools from
source without signing credentials. The protected manager jobs verify the
matching `manager-worker-OS` artifact before use. See
[production worker provenance](docs/self-contained-runtime.md#production-worker-provenance)
for the source and evidence requirements.

`manager-release.yml` routes Mac targets to `manager-macos.yml`.
Its ARM build job uses the protected `client-release` environment to cross-build,
Developer ID sign, notarize and staple each target. The native target runner then
checks the unchanged ZIP against its signing evidence, verifies its architecture
and signature, requires Gatekeeper acceptance, and runs offline full-catalog
acceptance with the production bundle. Only success produces the
`production-manager-TARGET` artifact consumed by the source kit job. Publication
uses `production-manager-with-sources-TARGET`. Signing credentials
remain on the ARM build runner. These public release handoffs use stable same-run
artifact names, so failed native acceptance can reuse its successful build on a
retry; a rebuild replaces its candidate and evidence artifacts. Linux and Windows
retain their existing workflows.

The new release handoffs require their own full-catalog CI acceptance; the earlier
client-fixture timings do not measure full release builds. Production notarization
and publication additionally require the protected tag workflow and real secrets.

## Mac package-specific validation

`package-validation.yml` keeps the existing SDK, editor and dashboard selectors.
Their reusable workflows route Mac targets through `package-macos.yml`: package
preparation and SDK/editor manager compilation run on ARM with the explicit target,
then acceptance runs on the requested native Intel or ARM runner. Dashboards use
the existing Qt package acceptance harness and do not build a manager. Linux and
Windows continue through their existing jobs. SDK `preflight_only` still runs only
the native prerequisite checks and never starts an ARM package build.

The SDK gate retains native offline Java/C++ builds, Maven/plugin closure checks,
documentation rendering, tool runtime checks, upgrades and retained maintenance.
Editor preparation verifies the direct archive and its normalized digest. Native acceptance runs
both the original Qt recipe gate and manager upgrade/startup/maintenance gate.
Dashboard acceptance retains native offline fresh/profile/upgrade/downgrade checks.
The editor and dashboard scripts now support `--prepare-only --target TARGET` and
`--check-only`; combined local invocation continues to prepare and check natively.

`ci_package_media.py` exports only public bundle candidates, bootstrap and fixture
metadata. SDK bundle paths are relocated in the unsigned harness index; signed
metadata and ZIP bytes stay unchanged. Transfers bind to repository, run, source
revision, suite and target. Private keys, publisher stores, extracted payloads and
Microsoft archives are excluded. Native editor acceptance reacquires both pinned
Microsoft versions directly. No production signing secrets are used.

Same-run public artifacts use stable names and are replaced on rebuild, allowing a
failed acceptance job to reuse a successful build. Evidence is under
`package-SUITE-RUNNER-prepared` and `package-SUITE-RUNNER-results`; transfer inputs
and manager candidates expire after one day. Existing non-Mac evidence names are
unchanged. These package jobs are separate from the full-catalog release and
production-signing gates.
