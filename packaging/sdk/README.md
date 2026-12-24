# First real WPILib SDK slice

The implemented slice is **Java development for Systemcore on Linux x64, Windows x64,
macOS Intel and macOS Apple Silicon**, using
WPILib **2027.1-1.0-beta**. These are development feeds,
not a complete production catalog. The checked-in lock deliberately rejects
targets outside that matrix. The [C++ recipe](../cpp/README.md) and
[Systemcore compiler recipe](../toolchains/README.md) extend the shared SDK through
the same native acceptance workflow. Editor integration, additional vendor
dependencies, and physical Systemcore deployment remain work to do.
The pinned beta SDK requires Ubuntu 26.04, Windows 11 or macOS 15; its baseline
is separate from the manager's broader runtime support.

## Sources and package boundaries

The release manifest selects Temurin and Gradle archives and the allwpilib,
GradleRIO and third-party Maven closure. The recipe records component roots,
source commits, license sources and exact dependencies. The build generates
the installed inventory after unpacking Gradle and adding notices.

| Component | Publisher | Owned content | Dependencies |
| --- | --- | --- | --- |
| `org.wpilib.jdk` | distribution | Platform-specific Temurin 25.0.5.1+2 runtime/compiler, legal notices and links in `jdk/25/`; private runtime DLLs on Windows | None |
| `org.wpilib.gradle` | distribution | Gradle 9.4.1 ZIP and expanded distribution in `gradle/distributions/` | JDK |
| `org.wpilib.build` | gradlerio | GradleRIO, plugin marker, plugin dependency closure, required parent POMs and license | Gradle, JDK |
| `org.wpilib.sdk.common` | core | Shared Maven native archives, JNI libraries and simulation dependencies for the selected host and Systemcore; upstream notices | None |
| `org.wpilib.java` | core | WPILib Java libraries, annotation processors, commands, sources, Java/test dependency closure and Maven metadata | Shared SDK, build support, Gradle, JDK |

Maven modules shared with GradleRIO belong to build support; there is no duplicate
file ownership. Both native debug and release configurations are included.
Native archives retain their original headers, licenses and notices; trimming
those upstream archives is outside this first recipe. Desktop tools, full C++
SDK/toolchain, Romi/XRP binaries, VS Code, and user Gradle caches are excluded.
Third-party JARs/ZIPs retain their embedded notices and associated POMs.
The build discovers license files and archive members for signed inline review.
The original bytes stay in the payload. The review copy uses
UTF-8, with explicit Latin-1 decoding for the Ant notices. Identical texts are
displayed once per component. These packaging revisions add that metadata.

The [acceptance project](java/build.gradle) uses the pinned GradleRIO plugin and
its dependency APIs. The recipe shares one set of ownership roots and one
expected artifact list across targets. Each target substitutes its native
classifier for `{host}`. The list covers buildscript, compile, runtime,
annotation processor, JUnit, Systemcore JNI, desktop JNI and simulation inputs.
It includes the selected artifact POMs, available Gradle module metadata, required
parent/BOM metadata, and Java sources. The manager generates local Maven metadata for dynamic versions and ranges.
Acceptance compares the actual resolved coordinates against that expanded list
with an empty Gradle cache and blocked external networking, using the installed
JDK and Gradle. macOS uses universal host-native artifacts plus an architecture-
specific JDK; Windows uses its own native classifier. Windows records have no
POSIX execute bits, including when normalized on a Linux packaging host.

The [release composition](../release-composition.json) assigns numeric version
`2027.1.1.0` to the coordinated SDK components for `2027.1-1.0-beta`. The
public version stays intact in Maven coordinates. The SDK also provides the
Commands v2, Commands v3, AprilTag and CameraServer descriptors in `vendordeps/`
and their offline dependencies, including OpenCV.

The recipe rejects same-version definition changes, including provenance or
release-date changes. Run-specific provenance is recorded in `provenance.json`
in the handoff. Allocate new numeric component versions for payload or signed
metadata changes. A general beta/RC/stable mapping remains to be finalized.
The [dependency contract](../../docs/package-dependencies.md) supports exact and
bounded constraints; this SDK uses exact versions until broader compatibility is
tested. Updating shared SDK data alone is rejected while the installed Java
package still requires the older release. Updating the Java package with its
dependency closure produces the matched release set.

## Producer inputs

See [build-time inventories](../README.md#build-time-inventories) for the
normalization command, cache policy and generated inputs for the packaging action.

Use `--family sdk` and package each publisher from the matching generated
tree. Compose core and distribution with their remaining fragments before publication.

## Acceptance

The [SDK workflow](../../.github/workflows/package-validation.yml) prepares a disposable baseline and the current candidate, tests the producer tar handoff, builds the C#/Avalonia native application
with disposable trust, and exercises its CLI/private Qt worker on four runners:
Ubuntu 26.04 in a network-disabled container, Windows Server 2025 with test-application outbound
traffic denied by the firewall during each client/build operation, and native macOS 15 Intel/Apple Silicon under
`sandbox-exec`. The macOS sandbox permits loopback binding and communication for Gradle's local
daemon IPC and Unix-domain sockets for Chromium's profile lock while blocking external networking.
macOS CI uses Chrome Headless Shell pinned by version, length and SHA-256 in
`tools/browser-lock.json`; the full Chrome application on the Intel runner hangs
even outside the offline sandbox. This browser is test infrastructure, not an
installer dependency or shipped component. Local checks can select a browser
with `WPILIB_DOCUMENTATION_BROWSER`; a missing configured browser fails instead
of falling back. Native browser paths are recorded in the acceptance report. Test JVMs use IPv4 sockets to
avoid Seatbelt's IPv4-mapped IPv6 matching limitation. The worker checks that
local IPC works and outbound TCP fails. On macOS, the outbound probe must
return a sandbox permission error rather than merely time out. Windows CI uses a default-deny policy after temporarily disabling pre-existing
outbound allow rules. Only the running GitHub agent executables and the OS DNS
service can communicate; test applications and newly spawned child executables
remain denied. This preserves CI heartbeats during long audits. The original
rules and profile defaults are restored after every operation, including errors.
A native preflight verifies child-process denial, exact policy restoration and
offline browser rendering before downloading packages. Outside GitHub CI, the
Windows check retains the whole-host outbound block. No manager or Java build
command runs outside the firewall restriction. Manager/Java build commands have a five-minute bound; C++ builds have a
ten-minute bound; the documentation
link and browser audit has a fifteen-minute bound. A timeout terminates
its process tree, retains file-backed diagnostic output and fails acceptance;
Docker containers are also removed explicitly after a timed-out Docker client.
Manual dispatch accepts `runner=all` (the default) or one native runner. A
`preflight_only=true` dispatch checks prerequisites without assembling SDKs and
cannot satisfy the SDK acceptance gate. A failed macOS browser preflight also
runs an explicitly unconfined diagnostic; that diagnostic never counts as an
offline pass.

The workflow removes its assembly cache after bundling. The acceptance runner
removes fixture repositories before the offline install. To run locally with
Docker and Qt IFW available:

```sh
python tools/check_sdk_packages.py prepare --work build/sdk-check
python tools/build_client.py --source build/sdk-check/registry-source.json \
  --ifw .tools/ifw --output build/sdk-client/download --assets build/sdk-client/assets
python tools/check_sdk_packages.py check --work build/sdk-check \
  --app build/sdk-client/download/wpilib-manager
```

The checks cover fresh profile installation, offline robot-project compilation, Java unit tests and host HAL JNI loading, rejection of incompatible partial upgrades, same-ABI SDK upgrades, obsolete-file cleanup, dependency removal
protection, retained maintenance after deleting the original app/media/repositories,
Java removal/reinstallation from cache, and uninstall preserving user files.
The acceptance runner chooses its native target by default; `prepare --target`
is also useful for cross-packaging. On macOS pass the executable inside the built
`.app` as `--app`; on Windows pass `WPILibManager.exe`. It copies the full macOS
application before removing the original test download.

Each functional build starts with a fresh Gradle cache and uses an installation
path containing spaces. The runner launches Gradle's CLI JAR with the installed
Java executable; it does not exercise the platform's shell wrapper. No Systemcore hardware is
contacted. HAL JNI initialization exercises the installed host-native library
closure; it does not launch a simulation GUI or establish physical deployment
coverage. Both native configurations are resolved, while this test executes
the release JNI configuration. These SDK checks exercise the native CLI/private worker, not a new GUI or
pristine-desktop acceptance matrix. Reports/logs are generated under `build/` and uploaded as
CI artifacts, not checked into the source tree.

The four-target workflow also composes the [five native WPILib tool packages](../native-tools/README.md)
and [Java/C++ API documentation](../documentation/README.md) into the core
publisher. It tests their independent installation, upgrades and retained-cache
lifecycle, including native tool windows and offline documentation rendering.
The SDK-only command above remains available; add `--tools-lock
packaging/wpilib-tools-lock.json --docs-lock packaging/wpilib-docs-lock.json` to
`prepare` for their independent-installation, upgrade and maintenance checks. On Linux, also build the
`tools/containers/native-tools.Dockerfile` and
`tools/containers/documentation.Dockerfile` images as
`wpilib-native-tools-runtime:26.04` and `wpilib-documentation-acceptance:12`
before running `check`.


## C++ and compiler acceptance

The default native workflow also passes `--cpp-lock packaging/wpilib-cpp-lock.json`.
It assembles the independent `toolchains` publisher alongside the distribution,
GradleRIO and complete core publishers. Profiles include C++ without the Java
SDK API and combined Java/C++ development; C++ still uses the shared JDK/Gradle
build infrastructure. Every resolved C++ Maven artifact must match an owned,
locked file.

On Linux, the workflow first calls the debugger source/runtime gate, receives
its TAR handoff, and verifies it against the exact compiler `14.3.0.4` lock.
Local preparation additionally needs `--debugger-inputs build/gdb-release/payload`
from the [source recipe](../toolchains/linux-gdb/README.md). Build
`tools/containers/cpp-build.Dockerfile` as `wpilib-cpp-build:26.04` and
`tools/containers/gdb-runtime.Dockerfile` as `wpilib-gdb-runtime:26.04` before
running `check`.

C++ acceptance builds desktop and Systemcore debug/release executables in fresh
projects and Gradle caches. Both desktop variants execute real native HAL and
command-scheduler tests; Linux runtime execution uses a base container without
the development compiler. Compiler startup/relocation is checked natively, and
Linux also exercises remote CLI and GDB/MI debugging against an emulated
AArch64 target. A separate Linux compiler-only installation upgrades the original
`14.3.0.3` payload to `14.3.0.4` while moving from an older authenticated registry
to the full SDK registry. Windows/macOS retain the same compiler across the two
library releases and do not claim a compiler upgrade.

The flow repeats native builds after library upgrades and after removing/reinstalling
C++ and its compiler from the retained cache, with original installer, media and
publisher origins unavailable. It checks dependency-removal rejection and final
uninstall while preserving user files. Successful C++ phases retain logs, resolved
coordinates, binary hashes and architecture results, then remove disposable build
outputs/caches to keep the native matrix within runner disk capacity. Reports are
acceptance evidence, not production activation or physical-controller coverage.
