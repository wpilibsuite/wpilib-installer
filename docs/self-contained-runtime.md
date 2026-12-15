# Self-contained installer runtime

The delivered manager must start, install offline, and maintain an installation on a supported desktop OS without asking users to install Python, .NET, Java, Qt, a compiler, a VC redistributable, FUSE, or installer-specific libraries. Linux uses the desktop's graphics drivers. Its headless CLI requires only the base GNU/Linux ABI. Packages such as RobotPy separately declare/bundle their own application runtime.

Distribution remains **one executable on Windows/Linux and one `.app` on macOS**, with GUI and JSON CLI modes in the same application. A ZIP is a browser/download wrapper. The installed maintenance application retains the embedded Qt worker and its dependencies after the original download and USB bundle are deleted.

| Platform | Runtime policy | Validation |
| --- | --- | --- |
| Windows x64 | Static MSVC CRT; the private Qt engine imports Windows 10/11 inbox libraries only. | Regular/delay PE import audit; native GUI, offline-to-online updates and verified-cache maintenance with external tools removed from PATH. |
| macOS x64 / ARM64 | Embedded Qt worker; system frameworks/libraries only; deployment target macOS 14. | Audit both Mach-O binaries and minimum OS declarations; native lifecycle on macOS 15 for both architectures. Actual macOS 14 testing remains a release acceptance item. |
| Linux x64 GUI | glibc 2.35 baseline; a supported desktop supplies OpenGL/EGL, vendor drivers and X11/Wayland client libraries. Ubuntu Desktop 24.04 and 26.04 are the initial desktop acceptance targets. | Fresh installations from pinned official Desktop ISOs; native Wayland and X11 through XWayland; no extra guest packages. |
| Linux x64 CLI / private Qt worker | Base GNU/Linux ABI only; Qt's non-base dependency closure and fonts are embedded. No display, OpenGL, Mesa, LLVM, FUSE or installed Qt required. | Offline CLI lifecycle in unmodified Ubuntu 22.04/24.04/26.04 and Debian 12 images with no network, display or graphics packages. |

## C#/Avalonia runtime boundary

The application lives in `client/`; see the [client guide](client.md) for operations and acceptance workflows. Builds emit `assets/sizes.json` with executable/download sizes and hashes.

`tools/build_client.py` compiles both NativeAOT executables on Ubuntu 22.04 in Docker, using SDK 11.0.100 and runtime 11.0.0. Windows/macOS publish natively. Python, .NET SDK, Docker and IFW are build/test tools only. The public launcher contains a compressed native GUI/CLI application plus Skia/HarfBuzz/Avalonia platform libraries, the bootstrap and Qt assets. It extracts into a fresh private directory rather than trusting a writable executable cache. No FUSE is needed.

The macOS deployment target follows the .NET 11 NativeAOT toolchain's default target of 14.0, set explicitly for both publishes and in the app bundle metadata. This is a compatibility target, not a tested support claim for macOS 14. Microsoft's [supported macOS versions for .NET 11](https://github.com/dotnet/core/blob/main/release-notes/11.0/supported-os.md) start at macOS 15; our native CI uses macOS 15. Intel macOS publishes explicitly disable the classic Xcode linker: Xcode 16's classic linker rejects an unaligned GSS symbol in the .NET 11 x64 native runtime archive. The current Apple linker remains subject to the same dependency audit and native lifecycle gates.

The Linux client has a private OpenSSL 3 pair for hashing/TLS, with its distribution notice. Its library search path contains only its own native application directory, plus a separate three-library X11 keyboard fallback when the host bridge is absent. That fallback contains matched `libxcb-xkb.so.1`, `libxkbcommon.so.0`, and `libxkbcommon-x11.so.0`. The GUI never inherits the private Qt library directory. Graphics drivers, GL/EGL, X11/Wayland and general desktop libraries remain host-provided; no Mesa/LLVM renderer is shipped. Native Wayland is selected explicitly because [Avalonia's platform detection defaults to X11/XWayland](https://docs.avaloniaui.net/docs/platform-specific-guides/linux). The Wayland backend remains experimental upstream and needs further production UX/accessibility evaluation.

Immediately before invoking Qt, `Installation.Qt` extracts the worker runtime and sets library/font paths on that process only. Verification and CLI discovery do not extract or load Qt dependencies. Retained maintenance uses the same path after original downloads are deleted. Worker/runtime packaging still comes from the minimal Ubuntu 22.04 image, with its hash/file and license manifests. Launcher extraction needs executable OS temporary storage; `TMPDIR` can choose that location on Unix. Bulk installation staging and the Qt worker workspace use the destination filesystem, with the worker's temporary paths set there explicitly. Manager updates are needed to refresh private dependencies.

This is not a bit-for-bit reproducible build. Authenticated manager update/replacement and protected macOS signing/publication workflows are implemented. Production trust and storage, real Developer ID/notarization acceptance, and complete SBOM/source/relinking review and delivery remain release gates. Windows Authenticode signing is deferred beyond the first milestone; the [platform signing policy](../deployment/ci-signing.md#platform-signing-policy) records the scope and macOS GitHub Actions secret convention. An AppImage is optional wrapping; it would not remove the desktop graphics contract.

Clean committed builds emit `manager-provenance.json` and `manager-sbom.cdx.json`
beside the dependency audit. The provenance uses the
[SLSA provenance predicate](https://slsa.dev/provenance/v1) to bind the delivered
ZIP and BOM hashes to the source identity, public bootstrap, tool locks and actual
NuGet restore inventories. The source is checked again after building. These are
unsigned local build statements, not a verified build-platform attestation or a
SLSA level claim. The protected macOS release requires this evidence; development
builds with uncommitted inputs omit it and remove any stale copies.

Clean builds also retain `manager-source.tar`, bound as a provenance subject. It
captures the actual tracked checkout bytes, executable modes and links, including
platform line-ending transformations. Capture verifies the tree digest and rejects
a checkout changed during capture. This prevents a later source archive from
silently substituting normalized Git blob bytes for the files actually compiled.

The [CycloneDX 1.6 BOM](https://cyclonedx.org/docs/1.6/json/) records resolved NuGet
package hashes and the files in the private application, Qt worker and embedded
Linux runtime archives. Build dependencies may be trimmed from NativeAOT output.
Its composition is explicitly marked incomplete: file hashes do not establish
all upstream component identities, licenses or corresponding-source obligations.
Release publication must authenticate these sidecars together with the final
manager bytes; generating them does not close that delivery gate.

The private application carries `ifw-notices/inventory.json` and eight original
license/notice files from the hash-pinned official IFW 4.11.1 source archive. The
collector requires the actual `installerbase --version` source commit to match
its platform source pin, verifies the notice bytes and records the binary's
reported Qt/compression-library versions. The reported Qt version must match the
hash-pinned full Qt source archive in the same lock. Compression versions reported
by a dynamically linked worker can reflect host libraries; the Linux shipped-file
source inventory below identifies the actual bundled versions. This is partial attribution: the full
Qt/native inventory and corresponding-source/relinking materials remain open.
The macOS universal IFW 4.11.0 tool uses a separately pinned immutable source snapshot;
the other hosts match the official release source archive's `.tag`.

The private application also retains `qt-notices/inventory.json`, the original
license files and attribution records for the six Qt modules named by IFW's
upstream build recipe. Regeneration reads the full hash-pinned Qt source archive;
ordinary builds validate the checked-in notice hashes and the actual worker's Qt
version without downloading sources. The inventory preserves upstream optional,
build-tool and test attributions as well as runtime attributions, so it is not a
claim that every listed source component is linked into the worker. Full source
delivery and identification of supplier build modifications remain separate.

The private application also carries `nuget-notices/inventory.json`, upstream
NuGet specifications and their packaged license/notice files. Collection checks
restore content hashes against NuGet metadata and archive SHA-512 against its
restore sidecar (signed package content hashes differ from archive hashes), then
copies the original bytes without fetching mutable license URLs. The inventory
records package-declared source repositories, commits, licenses and file hashes;
these are upstream declarations, not license clearance. Pinned source notices in `client/vendor/nuget-notices/sources.json` fill missing
license texts for the exact package versions and repository commits; dependency
changes require reviewing those bindings. Collection verifies the notice hashes
and preserves upstream bytes. It explicitly identifies
packages with neither archive nor source notices and excludes a claim of complete native
transitive attribution, SDK-pack inventory or corresponding-source/relinking
coverage. Avalonia/DBus notices, pinned source/patch records and Linux runtime
copyright files remain alongside this inventory.

The Linux worker runtime now carries `source-packages.json`, binding every
bundled library/font byte hash to its installed Ubuntu binary package and exact
source package version. The private application separately carries
`OpenSSL-source-packages.json` from its compiler image. These distinguish package
versions from upstream versions and handle `/usr`-merged library paths. A missing
or ambiguous package owner fails the build.

`tools/collect_debian_sources.py` consumes these inventories in a disposable
Ubuntu builder with authenticated `deb-src` indexes. It downloads exact source
versions and packaging patches, verifies descriptor identity and every archive's
SHA-256/length, and emits `manifest.json` only after all requested sources pass.
If an installed version has left the live apt index, configure an appropriate
[official Ubuntu snapshot](https://snapshot.ubuntu.com/) for source collection;
never substitute the latest source version. This is a Linux source collection
step, not complete manager source/relinking coverage or a published source offer.

`tools/prepare_manager_sources.py` assembles platform source inputs with the
manager's exact tree, pinned IFW/Qt source archives and upstream build recipes.
Windows includes the three reviewed compression-library sources; Linux includes
the collected Ubuntu sources and packaging patches. macOS uses its separate IFW
source revision and OS-provided compression libraries. The assembler uses the
build's provenance and BOM to reject a different
application, substituted inventory, source version or archive bytes. It reads the
built Git revision even if the working checkout has subsequently changed. The
source tree must match the recorded tree hash; the tool never includes untracked
files or extracts upstream archives. Failed assembly leaves no output archive.

```sh
python tools/prepare_manager_sources.py \
  --application build/client/manager-application.zip \
  --provenance build/client/assets/manager-provenance.json \
  --sbom build/client/assets/manager-sbom.cdx.json \
  --manager-source build/client/assets/manager-source.tar \
  --private build/client/aot/application.zip \
  --runtime build/client/assets/runtime.zip \
  --ubuntu-sources build/source-delivery/ubuntu \
  --source-cache build/source-delivery \
  --output build/source-delivery/manager-linux-sources.zip
```

The source cache must contain the filenames from the built IFW source lock and
`tools/manager-source-recipes.json`. For either macOS target, cache both the
`ifw-<revision>.tar.gz` source snapshot and the `ifw-coin-<revision>.tar.gz`
build instructions from [WPILib's mirror](https://wpilib.jfrog.io/artifactory/api/download/thirdparty-tooling-local/qt-installer-framework/4.11.0/bin/SOURCES.txt).
Qt excludes `coin/` from Git archives. Extract the matching supplement at the
root of the IFW source tree to restore the universal macOS build instructions.
The Qt supermodule snapshot supplies its static-release configurations alongside
the full Qt source archive. These are upstream recipes, not proof of the exact
supplier build environment or absence of additional supplier patches.

The resulting manifest hashes every retained input and remains explicitly
incomplete. Native transitive attribution, .NET/NuGet source and relinking
coverage, supplier modifications, and live source delivery still require closure.
The [manager publisher](../deployment/manager-delivery.md) can authenticate and
replicate the exact snapshot and source-input ZIP alongside the application.
The assembler supports all four targets. Source kits were assembled and verified
against every actual native build at `9bd7c9c`
([native acceptance](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46833074248)):
116 retained inputs on Linux, 12 on Windows and eight on each macOS architecture.
The embedded private files were independently checked against each build's BOM
before using their source inventories. A source kit is neither license clearance
nor a substitute for platform release acceptance. Omit `--runtime` and `--ubuntu-sources` for
Windows/macOS; retain the exact build's `--manager-source` archive on every host.

### Source review handoff

The collected inputs make the remaining review concrete. Neither a matching
version string nor a complete set of file hashes establishes that every linked
component and its redistribution terms have been accounted for.

| Input family | Retained evidence | Review still needed |
| --- | --- | --- |
| IFW and Qt | Actual worker commit/version, matching IFW source, full Qt 6.9.3 source, upstream build recipes and original notices/attribution records. | Establish any supplier patches or build changes beyond those published inputs, and validate the corresponding rebuild procedure. |
| Ubuntu private libraries/fonts | Every shipped byte mapped to an exact binary/source package; 31 exact source packages with verified descriptors, archives and packaging patches for the accepted Linux build. | Review runtime attribution and the documented replacement/rebuild procedure against the delivered application. |
| Windows compression libraries | Reported zlib 1.4, XZ 5.8.4 and bzip2 1.0.8 versions, hash-pinned sources and original notices. | Confirm the source/build correspondence for the static libraries in the supplier's worker. |
| NativeAOT and NuGet inputs | Resolved archive/content hashes, upstream repository/commit declarations, original packaged notices and pinned source-license supplements. All 20 resolved inputs on each of the four inspected native builds have notices. | Map the actually linked native dependencies to their attributions, account for SDK packs and determine any additional source/relinking materials needed. The collected source kit does not contain complete .NET/NuGet source trees. |
| Patched Avalonia | Source revision/archive lock, local patches and notices retained in the exact manager checkout. | Review the complete rebuilt dependency set alongside the native NuGet inputs above. |

Resolve these items for the exact release build before marking the source/license
gate complete. A production-signed rebuild has a different application hash and
needs a newly bound source archive and acceptance record; fixture source archives
must not be relabeled as production evidence.

## Dependency updates

Treat a private runtime update as a new manager release. Review the .NET SDK and
runtime pins, NuGet references, Avalonia source revision and patches, Qt IFW lock,
container inputs and dependency audit together. Keep the upstream notices and
modified-source references with the corresponding binaries. A successful source
build alone does not qualify an update: run the affected NativeAOT platform
matrix, retained maintenance and recovery checks, plus clean Desktop/headless
acceptance when the Linux dependency closure changes. macOS release candidates
must be signed and notarized again after changing any embedded bytes.

For workload packages, update the recipe lock from verified upstream inputs,
review file ownership, dependency bounds and license changes, and allocate a new
component version whenever installed bytes or signed component metadata change.
Validate upgrades from the previously supported version and retained-cache
removal/reinstallation. Never replace bytes under an existing immutable release
path or reuse a publication revision. Metadata renewal extends online
authorization; it does not deliver a runtime or package security fix.

Record the upstream change, affected targets, exact input hashes and acceptance
results in the change review. A security fix follows the same authenticity and
ownership checks as an ordinary update. If its required platform checks cannot
run, retain the existing release and report the unvalidated targets explicitly;
do not label fixture-only results as production acceptance.

## Acceptance and limits

`.github/workflows/client.yml` builds native targets, enforces dependency audits, and runs authenticated online/offline lifecycle tests. Linux also runs `tools/check_headless_linux.py`: unmodified client OS package sets, no network/display/graphics/FUSE, read-only system files, an empty client PATH and an unprivileged UID. No test tools are installed in client containers. An unbundled Qt negative control fails for a missing dependency. Loader traces require every non-base worker dependency to come from the private runtime, reject GL/LLVM loading and confirm metadata-only commands need no worker runtime.

Dependent QEMU/KVM jobs use `tools/check_desktop_vm.py` to install the stock `ubuntu-desktop` source from pinned, hash-verified Ubuntu 24.04.4 and 26.04.1 ISOs onto new disks. They boot the installed OS, not a container or a live session. The guest has no network interface during either installation or acceptance. No guest packages are installed for testing; the harness uses preinstalled Python's standard library, and removes external tools from the client's PATH. Test-only autologin and an autostart entry launch the suite. A dedicated shared directory transfers the application, browser ZIPs and evidence.

The Desktop suite is also independently dispatchable through `.github/workflows/desktop-acceptance.yml`: supply the source native workflow run ID as `application_run` and select `all`, `24.04.4` or `26.04.1`. It downloads that run's `ubuntu-desktop-test-input` artifact and records the tested executable hash, so harness fixes can be validated against the same application without rebuilding it.

Each desktop exercises native Wayland and X11 through the stock XWayland server: rendered startup, offline installation and upgrade, installed-manager startup, discovery and cached remove/reinstall after deleting original downloads/media. Payload bytes, modes and inventory are checked. Per-process loader traces require graphics and other GUI libraries to come from OS paths, allow only named NativeAOT/Skia/HarfBuzz/OpenSSL libraries and the three X11 keyboard helpers from the private application directory, and require Qt libraries to come from the private worker directory. Reports preserve ISO/application hashes, guest OS/package inventory, timings, screenshots and library origins. Virtual graphics exercise the OS rendering stack; physical Intel/AMD/NVIDIA hardware remains separate coverage.

Windows/macOS hosted runners contain development tools; PATH isolation and import audits do not replace pristine desktop VM acceptance. macOS 14, download quarantine, macOS notarization, accessibility and launcher integration remain release acceptance work. Test the actual unsigned Windows manager's download/launch behavior; Windows Authenticode signing and signed-publisher/SmartScreen reputation are deferred rather than first-release acceptance claims.

## Windows SDK test isolation

SDK acceptance on disposable GitHub runners uses default-deny outbound policy
with exceptions for the running GitHub agent, OS DNS, and detected Microsoft-signed
Azure guest agents under `WindowsAzure`. The guest-agent exception is restricted
to WireServer `168.63.129.16` TCP ports 80/32526, which Microsoft documents as
[required VM-agent control traffic](https://learn.microsoft.com/azure/virtual-network/what-is-ip-address-168-63-129-16).
Installer, JVM, browser and other newly launched programs receive no allow rule,
including for that address. Native tests verify denied child connections and
exact restoration of pre-existing profiles/rules.

An independent, bounded watchdog restores policy if ordinary cleanup fails to
run. Recovery writes an invalidation marker: such an operation cannot satisfy
acceptance even if its application exits successfully. SDK evidence includes the
saved policy, watchdog log and marker when present. Windows preflight-only runs
also exercise sustained isolation before downloading and assembling real SDKs.
This is CI infrastructure isolation, not a firewall installed on users' machines.

### Linux text-library isolation

The GUI loads its bundled `libHarfBuzzSharp.so` with local `RTLD_NOW | RTLD_DEEPBIND`
binding before initializing Avalonia. Newer host FreeType versions can load a
second HarfBuzz globally; allowing its symbols to replace the bundled library's
internal calls mixes incompatible font objects and can abort startup. The loader
binds only the bundled text shaper, retains it for the GUI process lifetime, and
adds no library or renderer to the distribution. CLI operations do not load it.
The private Qt worker continues to use its separate dependency environment.
Native accessibility acceptance exercises startup with the real desktop bus;
clean Desktop and headless checks remain required for runtime changes.
