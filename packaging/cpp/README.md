# WPILib C++ SDK packaging

The shared `installer_tooling.cpp_packages` recipe packages `org.wpilib.cpp`
from the alpha-8 Maven
outputs. It covers Linux x64, Windows x64, Intel macOS and Apple Silicon. The
recipe emits a **core publisher fragment**, not a complete core release.

This component is not enabled in a production registry. The installed-client
SDK workflow now includes its native build and lifecycle gate. The corrected
[Linux debugger recipe](../toolchains/README.md) supplies the compiler dependency
without a host Python runtime; production activation requires the complete
native acceptance matrix to pass.

## Ownership and dependencies

The package owns C++ headers, sources, command-framework and Catch2 artifacts,
and controller/desktop native archives absent from the existing shared SDK.
Every Maven file has exactly one owner. The existing shared SDK supplies its
native archives; the GradleRIO package supplies build plugins and transitively
requires the pinned Gradle and JDK. The Systemcore compiler/sysroot remains an
independent `toolchains` publisher component. There are no roboRIO artifacts;
Romi and XRP remain separate catalog work.

The [release composition](../release-composition.json) records the exact tested versions.
Linux acceptance separately installs the original `14.3.0.1`
compiler from an older authenticated registry and upgrades it to `14.3.0.2`
before adding the full SDK. The two library cohorts then share the corrected
compiler. Windows/macOS do not claim a compiler upgrade when only libraries change. Broader compiler
compatibility ranges require an explicit ABI policy and acceptance evidence.
The build scans the original Maven archives for notices without changing their
contents. It adds the pinned allwpilib license and third-party notice text under
`licenses/org.wpilib.cpp/`. Signed review text is derived only from these owned,
verified files. Notice preservation does not complete redistribution/source
compliance review.

## Producer inputs

See [build-time inventories](../README.md#build-time-inventories) for the
normalization command, cache policy and generated inputs for the packaging action.

The [producer action](../../.github/actions/package-cpp/action.yml) consumes the
same normalized tree. Pin that action to a reviewed immutable revision in the
producer's CI. Compose its output with SDK, native-tool and documentation
fragments using `installer_tooling.release_composition`, supplying the complete
expected core component list, before creating the publisher release handoff.
Allocate a new package version when any installed content or component metadata
changes; do not overwrite an existing version.

## Acceptance coverage and remaining gate

Real producer normalization, packaging and release-handoff
checks use the current release on all four targets. This establishes
input/layout equivalence, not native Windows/macOS execution.

The [acceptance project](acceptance/build.gradle) exercises the C++ robot
framework, command scheduler and Catch2. Its `--sdk-test` mode initializes HAL
and runs the command scheduler in a real native process. The robot entry point
is also compiled for Systemcore debug/release. `cppClosure` records resolved
artifacts for review. Testing must use a fresh project/cache, `--offline`, and
OS/container network isolation; a Gradle cache populated by an earlier build
cannot establish the package closure.

Linux development validation uses Ubuntu 26.04 with the explicit `g++-14`
prerequisite required by this GradleRIO version. The resulting desktop test
runs in a separate network-disabled base Ubuntu container. Desktop compilers
and platform SDKs are external development prerequisites, not installed-client
runtime dependencies. Windows Visual Studio and macOS Xcode requirements still
need native verification for this C++ slice.

Windows acceptance gives each C++ build a new short temporary Gradle cache. The
nested GitHub workspace plus Gradle transform directories put a Catch2 header at
260 characters, where the native compiler could not open it. A short
`GRADLE_USER_HOME` avoids that development-tool limitation while preserving the
installed SDK path with spaces and an empty cache for every build. See Microsoft's
[path-length requirements](https://learn.microsoft.com/en-us/windows/win32/fileio/maximum-file-path-limitation).
This does not establish arbitrary-depth project/cache support for MSVC; editor
setup and user-facing prerequisite diagnostics must account for that limit.

Before activation, require native Windows/macOS/Linux builds and runtime tests
from an installed package set, baseline-to-candidate upgrades, retained-cache
maintenance after deleting original media, and uninstall. The expanded SDK workflow exercises these C++ operations alongside Java, tools
and documentation. Linux debugger acceptance uses an emulated remote AArch64
target; Windows/macOS check native debugger startup and relocation. Controller
binary generation does not establish deployment or execution on physical
Systemcore hardware.
