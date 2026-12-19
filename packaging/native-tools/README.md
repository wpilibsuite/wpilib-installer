# Native WPILib tool packages

The recipe packages Glass, OutlineViewer, SysId, Data Log Tool and WPIcal from
alpha-8 allwpilib Maven artifacts. The build derives the archive records and
Windows runtime hashes after download.

Each `org.wpilib.<tool>` component owns `tools/<tool>/`, including the upstream
executable layout, licenses, notices, debug files and macOS app signature files.
The components have no SDK dependencies. Windows components include the Visual C++ runtime DLLs beside their executables; packaging checks both
direct and delay-loaded imports and their transitive private dependencies.
There is no global runtime installation or dependency on the JDK's copy.

The Linux/macOS binaries and app bundles are not stripped, rewritten or re-signed.
Native macOS packaging and installed-payload checks run `codesign --verify
--deep --strict`. The alpha release platform baseline remains Ubuntu 26.04,
Windows 11 and macOS 15. WPIcal imports Windows Media Foundation; Windows N
requires its [Media Feature Pack](https://support.microsoft.com/en-us/windows/experience/platform-variants/media-feature-pack-for-windows-n). Hosted-runner installation checks are not proof
of pristine-machine graphical application functionality.

Microsoft describes [application-local runtime deployment](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files?view=msvc-170)
and its redistribution terms. The runtime DLL set carries no separate
license document in the legacy `tools/` directory. The recipe preserves the
tool license and third-party notices without inventing an upstream runtime
license; the production redistribution/notice review must cover these DLLs.

## Producer inputs

See [build-time inventories](../README.md#build-time-inventories) for the
normalization command, cache policy and generated inputs for the packaging action.

## Complete core publisher composition

The tools recipe is a **fragment of the core publisher**, not a new publisher.
Its `requires_composition` marker makes direct publication fail. Compose it with
the core SDK recipe outputs before creating the publisher's `release.tar`:

```sh
python -m installer_tooling.release_composition \
  --spec build/core-sdk/spec.json --spec build/tool-fragment/spec.json \
  --expected-component org.wpilib.sdk.common \
  --expected-component org.wpilib.java \
  --expected-component org.wpilib.glass \
  --expected-component org.wpilib.outlineviewer \
  --expected-component org.wpilib.sysid \
  --expected-component org.wpilib.datalogtool \
  --expected-component org.wpilib.wpical \
  --output build/core-release --release-tar build/core-release.tar
```

Every fragment must use the same publisher, target, season, channel, repository
revision and archive format. Composition requires exactly the explicitly expected
component set and rejects duplicate IDs, conflicting owned paths and escaping
payloads. It records input spec digests and preserves package metadata, payload
bytes, modes and links. The expected list must grow as the core catalog grows;
this example is the currently implemented Java/tools slice.

Upload the composed tar to the existing publisher workflow. The core publisher
continues to have one serialized writer; Elastic and AdvantageScope retain their
separate repositories. Composition neither merges repository history nor fetches
old packages implicitly.

## Acceptance

`tools/check_sdk_packages.py prepare --tools-lock packaging/wpilib-tools-lock.json`
adds these packages to the real SDK bundles and the `package-validation.yml` four-target
matrix. The core publisher contains both SDK and tools in each revision. The
`tools` profile installs the five tools without a JDK or Maven tree; the `java`
profile then adds the SDK. Acceptance verifies all payload records, architectures,
Windows private runtime closure and native macOS signatures after installation
and upgrade. It also removes/reinstalls the tools using retained caches after the
original application, bundles and repositories are deleted. Uninstall preserves
user files. The three real offline Java/JNI build checks remain in the suite.

The workflow now also requires native-window startup for all five tools in the
tools-only installation, after upgrade, and after retained-cache reinstallation.
The stdlib-only test driver queries X11, Windows User32, or the macOS window
server for visible windows owned by the launched process, waits for stable
visibility, and checks the expected title when the OS exposes it. Each tool uses
a fresh settings directory and an empty PATH. Data Log Tool receives its actual
`--save-dir` option; the other tools take a positional settings directory.

Linux uses a network-disabled Ubuntu 26.04 Xvfb/Mesa container and captures each
rendered window as a PNG for review. Those display dependencies belong to test
infrastructure and are not embedded in the manager. Docker's init process lets
Xvfb signal readiness and reaps test children. Windows/macOS use the hosted
runner's native desktop inside the existing network restriction; macOS can
redact window titles without screen-recording permission, so owner PID, window
layer, visibility and bounds are the required evidence there. These are startup
checks, not tests of camera/device access, NetworkTables features, OS shortcuts
or file associations. They terminate only the launched test process afterward.
Camera/device, NetworkTables feature, and OS integration checks remain part of
catalog/installation acceptance before the release gates can be checked off. No upstream application is patched to add test-only behavior.
