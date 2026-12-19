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
source inventory below identifies the actual bundled versions. The [manager source kits](#manager-source-kits) supplement this embedded inventory.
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
If live collection fails, the release script adds signed indexes from
[Ubuntu snapshots](https://snapshot.ubuntu.com/) and retries the same exact
versions. Each Jammy build image records its own package index date in
`/etc/wpilib-apt-date`. The corresponding inventory carries this lookup hint
as `apt_date`. The original cached images lack this file, so the collector
uses the known November 29 snapshot for those inventories. An explicit
`UBUNTU_SNAPSHOT` disables fallback. Missing versions still fail collection.

### Manager source kits

Use the exact accepted manager ZIP and its own assets directory. For a
coordinated CI build these come from the same run's
`full-catalog-<runner>-manager` and
`full-catalog-<runner>-results/first-release-client/assets`. Keep
`manager-provenance.json`, `manager-sbom.cdx.json` and `manager-source.tar`
together. A checkout of the same commit may have different line endings.

Run from the repository root with the [tooling environment](../CONTRIBUTING.md),
Git and curl. On an Ubuntu host, put the ZIP and assets in
`candidate/manager-application.zip` and `candidate/assets/`. Start with a
new `build/manager-sources` directory. The tag workflow uses this same script.

```sh
bash .github/scripts/assemble-manager-sources.sh linux-x64
```

The resulting ZIP is in `candidate/assets/manager-sources.zip`, with a
summary in `candidate/source-verification.json`. Use `windows-x64`,
`macos-arm64` or `macos-x64` for the other candidates.
The script recovers the Linux source inventories from the executable,
uses isolated Jammy deb-src indexes authenticated by Ubuntu's archive key
and downloads exact source packages. For historical Linux builds set
`UBUNTU_SNAPSHOT=20261129T020000Z` for the example below, or select the
snapshot containing your actual versions. The source cache also uses
hash-checked common license texts from the exact Jammy base-files source.
Runner copies of these files can differ.

For separate connected collection and offline assembly, prepare a cache
with `python -m tools.fetch_manager_sources build/cache`. Add `--target` to
limit downloads or `--offline` to check existing inputs without downloading.
The IFW 4.11.1 Git archive omits coin/. The fetcher exports the exact tree
from Git in sorted order with normalized tar metadata. macOS uses the mirrored
4.11.0 source and coin supplement. All inputs are pinned by hash. The
collector never silently replaces a mismatched cached file.

```sh
# Linux only, in the Ubuntu builder with the appropriate deb-src indexes
python -m tools.manager_kit inventories --application candidate/manager-application.zip \
  --assets candidate/assets --output build/inventories
python tools/collect_debian_sources.py \
  --inventory build/inventories/OpenSSL-source-packages.json \
  --inventory build/inventories/source-packages.json --output build/ubuntu

# Offline. Omit --ubuntu-sources on Windows and macOS.
python -m tools.manager_kit assemble --application candidate/manager-application.zip \
  --assets candidate/assets --source-cache build/cache --ubuntu-sources build/ubuntu \
  --output build/kit
python -m tools.manager_kit verify --application candidate/manager-application.zip \
  --assets build/kit --expected-sha256 "$TRUSTED_KIT_SHA256"
```

Assembly stages a new directory, runs the publication archive checks and
rechecks the kit against the application, source tree, BOM, bootstrap, notice
inventories, dependency pins and Linux source descriptors. It writes
`verification.json` only after success. Verification uses the same version of
the kit tooling and locks. For a first local inspection omit `--expected-sha256`.
A local checksum alone cannot authenticate the distributor. For delivery,
obtain the expected hash from the signed manager catalog. The older
`prepare_manager_sources.py` command alone collects only a subset of the kit.

### Production worker provenance

Coordinated tags build the private worker from the pinned public Qt and
IFW archives in [manager-worker.yml](../.github/workflows/manager-worker.yml).
This job has read-only access and no signing environment. It runs in parallel
with package preparation. Registry publication waits for all three builds.
The ARM Mac job builds a universal toolset once. The other jobs use MSVC
on Windows x64 and Ubuntu 22.04 in Docker on Linux x64.

Release builds verify the three executables, source archive hashes, six Qt
module revisions and generated SPDX documents before running installerbase.
The manager embeds the build record in `ifw-notices/inventory.json`. The
provenance binds that inventory and the rebuild files, and the kit checks
the SPDX documents against the record. Linux also matches the static bzip2
source version against the Jammy sources collected for the runtime.
The runtime explicitly includes the X11 libraries used by Avalonia even
when Qt imports only headless plugins.

Development builds and package producers can still use bootstrap IFW.
A prebuilt worker with no source record fails `--require-release-evidence`.
The production configuration removes the need to infer supplier patches for
new worker builds. It cannot establish the history of older binaries.

The [source-worker validation record](manager-worker-validation.json) links
each compiler, manager, native acceptance and source assembly job to its output
hashes. These tests used disposable signed package fixtures with ad hoc signing
on macOS. All four launchers passed native offline acceptance. The first
kit jobs failed on indented bootstrap JSON. The corrected reader matches the
exact embedded bytes against provenance, including CRLF. The Linux retry also
needed archived expat and OpenSSL sources. The final four CI kit hashes
matched local assembly, and the shipped relinking helper unpacked each pair.

| Target | Native offline checks | Source kit files excluding manifest |
| --- | ---: | ---: |
| Linux x64 | 68 | 628 |
| Windows x64 | 67 | 428 |
| macOS ARM64 | 71 | 394 |
| macOS Intel | 71 | 394 |

The same record separates the revised local kits under `notice_review`.
Each passed verification and recipient unpack against the original application.
On Linux a recipient rebuild using the pinned SDK and modified libXau and
zlib passed the launcher probe and 68 native lifecycle checks under Xvfb.
The modified zlib logged initialization during the test. This run used
offline media without network isolation. The original CI run used a network
namespace.

### Source review handoff

The [accepted development builds](https://github.com/wpilibsuite/wpilib-installer/actions/runs/49380423674)
at `3855cda` have [per-target evidence](manager-source-kits-3855cda.json).
The Linux kit has 664 files besides the manifest, Windows 422 and each
macOS architecture 388. The public application hash and source snapshot
are specific to each build. The ZIP includes a [recipient guide](../tools/manager-kit.md)
and standalone helpers for local relinking and rebuilding Qt and IFW.
No release signing credentials are needed.
A [clean Ubuntu run](https://github.com/wpilibsuite/wpilib-installer/actions/runs/49449013741)
reproduced the original Linux kit before we added the worker build helper
and graphics archive checks. The evidence records that earlier hash separately.

* The private worker reports IFW 4.11.1 at `00d280b` on Linux and Windows,
  4.11.0 at `e60b898` on macOS and Qt 6.9.3 throughout. The kit includes
  IFW sources, Qt sources and build recipes, notices for the six Qt modules,
  libarchive and KD Tools, plus zlib, XZ and bzip2 inputs on Windows.
  The worker version line can show the build host's dynamic library versions.
  The Linux file inventories identify the actual bundled versions.
* The kit maps the native files to their inputs and includes the source
  revisions, license and notice records for all 19 resolved NuGet packages,
  including build tools and cross-target assets. NativeAOT restores a separate
  runtime pack. Its platform-specific NuGet specification, MIT license,
  third-party notices and version file accompany the matching .NET source.
  The pack pin is reconstructed from the target and version, outside the
  original BOM. The Linux rebuild's cached pack matched the pin.
* The source trees include Avalonia, its submodules, patches, TUF, graphics
  bindings, Skia and HarfBuzz. The Linux kit also retains all 31 Ubuntu
  source packages, including packaging patches and package copyright files.
  The renderer's Skia tree maps all 15 active literal external pins in DEPS.
  The Windows kit adds eight ANGLE dependencies. The assembler checks
  the revisions against DEPS without running that file. See
  `notices/graphics/` for original license, copyright and patent texts.
  Gitiles generates fresh archive timestamps per request. The collector
  writes a plain tar with stable headers and verifies its size and SHA-256.
  These source mappings can include optional dependencies and do not
  establish the exact link inputs of supplier-built graphics binaries.
* To refresh the graphics pins, run
  `python -m tools.manager_native_assets NUGET_CACHE nuget-notices/inventory.json`
  on a restore containing all three platforms. Review the resulting seven
  records against `native_assets` in `tools/manager-dependencies.json`.
  Each archive must match the resolved SHA-512. The assembler compares the
  shipped DLL or ELF bytes to the archive member. On macOS it compares both
  Mach-O slices before their signatures, normalizing only the signature
  length and two link-edit sizes. The full application hash and signature
  checks still cover the delivered bytes.
* Linux validation compiled a modified libXau from the kit, regenerated the
  Qt worker with the matching binarycreator, rebuilt the client and launcher
  offline with cached build tools, compared both embedded replacements, saw
  the loader initialize the modified library and ran the public launcher
  against an empty test root.
* A second Linux test compiled static Qt and IFW from source in Ubuntu
  22.04. The default worker needed an extra XCB cursor library and a different
  bzip2 SONAME. The [build helper](../tools/rebuild_ifw.py) selects the
  minimal and offscreen plugins and links Jammy bzip2 statically. The resulting
  worker passed the dependency audit with a maximum glibc version of 2.35.
  With this worker, the modified libXau and a disposable fixture trust root,
  the rebuilt manager passed 61 offline checks in a network-disabled Ubuntu
  26.04 container. A fresh runtime built from the headless worker with
  stock libXau also passed all 61 checks. Both tests used small signed fixtures.
  It does not identify how the original supplier built its worker.
* The [Windows source build](https://github.com/wpilibsuite/wpilib-installer/actions/runs/49450781824/job/152223404068)
  compiled Qt and IFW with static zlib, XZ and bzip2. The macOS job in
  that run failed because Xcode lacked the XZ headers. The
  [macOS retry](https://github.com/wpilibsuite/wpilib-installer/actions/runs/49456014908/job/152241092108)
  reused the compiled Qt, supplied the XZ headers and verified both arm64
  and x86_64 in installerbase. Both successful jobs checked the source
  notices, generated a worker, audited its dependencies and ran it with
  `--version`. These were worker checks, separate from the following
  launcher tests. Only Linux ran the full offline lifecycle with a
  source-built replacement worker.
* [Native relinking CI](https://github.com/wpilibsuite/wpilib-installer/actions/runs/49447158956)
  rebuilt the client and launcher on Windows and both Macs and executed a
  new client command through each public launcher. The probe used the pinned
  rebuild subset of the kits. The four full ZIPs were verified separately.
  The Mac signatures in these tests were ad hoc.

### Licensing and relinking

The [graphics attribution record](manager-graphics-review.json) maps seven
NuGet archives to nine native files in the source-worker fixtures. The kit
checks the native identities, including both slices before local macOS signing,
and verifies the original package and supplemental notices. Retain the MIT
notices for SkiaSharp and HarfBuzzSharp, the HarfBuzz permission notice, the
Skia and ANGLE BSD conditions and disclaimers, and the bundled third-party
notices. Review changes to the underlying dependencies when updating pins.
Optional dependencies in a source tree may be absent from the binary.

The private worker contains statically linked libraries. For source-built
workers the kit includes the Qt and IFW sources, build configuration, module
revisions, native dependencies and application-specific worker generator.
Follow the [recipient guide](../tools/manager-kit.md) to change a library,
rebuild the worker and embed it in a locally signed or unsigned manager.
Recipients can also replace shared libraries in the private payload.
The public license notice offers the matching sources and explains modification
and debugging rights. See the bundled GPL, Qt exception and LGPL texts.

Older development workers have no build receipt. Their upstream
`coin/dependencies.yaml` identifies `tqtc-qt5` at `tqtc/6.9.3`. For those
workers the public recipes only demonstrate a compatible rebuild. Establish
their actual Qt patches and static inputs before redistributing those binaries.
Coordinated tags use the source-built route above.

Assembly leaves `complete` false because the release application and public
delivery are checked separately. Test local relinking against each final
application and verify authenticated access to the matching kit on
[both replicas](../deployment/manager-delivery.md). Record results for the
exact binary and kit. Historical hashes refer to the original archives.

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
