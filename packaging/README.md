# Package recipes

[The release manifest](release.json) selects producer artifacts for all 24 components
in the [catalog](release-composition.json). See the [full build instructions](../CONTRIBUTING.md#build-the-full-first-release-catalog)
and [publication workflow](../deployment/coordinated-releases.md).

Use [release-robotpy.json](release-robotpy.json) to build the separate
[28-component RobotPy beta 1 catalog](release-composition-robotpy.json).
The [dependency check](../docs/robotpy-workload.md#repeat-the-dependency-checks)
uses the [input lock](wpilib-robotpy-lock.json) for four desktop targets and
Systemcore. The Linux installation requires Ubuntu 26.04.

## Build-time inventories

The release manifest uses two Maven input policies.

* `wpilib_maven` lists the WPILib release version, modules and artifact suffixes
  once. The build expands them into FRC Maven URLs and installed paths per target,
  including POMs, sources and both host and Systemcore classifiers. Online builds
  trust the WPILib release repository and fetch those artifacts fresh. A replacement
  at the same URL can change a new build. The receipt identifies the bytes consumed.
* `external_maven` locks each Maven Central and Gradle Plugin Portal path once
  across all four SDK targets. Every download and cache hit must match its size
  and SHA-256. This includes plugin markers, parent POMs and transitive artifacts.

For an offline rebuild preserve both the trusted cache's `maven/` receipts and
the corresponding SHA-256 objects. The build verifies URL, length and hash before
reuse and fails if anything is missing. Keep the cache private to the build.

Other inputs retain reviewed archive hashes and sizes. The build normalizes each
tree, assigns each path to exactly one package within the recipe and computes
`content_sha256` over the canonical JSON inventory of relative paths, file hashes,
sizes, executable flags and symlink targets. Dashboard pins are keyed by target.
A mismatch reports the observed digest. Review the changed upstream inputs and
output, allocate a new package version for changed content, then update that pin.
Maven-derived packages record their digests only during the build. The Windows
JDK digest covers its complete installed tree including the private runtime DLLs.

The SDK and C++ builds fetch the allwpilib and GradleRIO notices named in
`notice_inputs` at pinned commits and verify their sizes and hashes. Populate the
cache once online before rebuilding offline with these recipes. The build scans
owned files and JAR/ZIP members for notices and writes the exact list to the
generated receipt. Review changes to `license_source_count` before updating it.
The count detects additions or removals, but a substitution can leave it unchanged.
Compare the generated lists and review texts when updating dependencies.

To review one family in a fresh output directory, run from the checkout root:

```sh
python -m installer_tooling.coordinated_release normalize --manifest packaging/release.json \
  --target linux-x64 --family training --output build/review --cache build/producer-downloads
python -m installer_tooling.training_packages package --lock build/review/training.json \
  --release v2027.1-1.0-beta --target linux-x64 --inputs build/review/training \
  --revision 1 --output build/training-fragment
```

Use the manifest's exact release selector for each family. The same normalization
command supports `sdk`, `cpp`, `tools`, `docs`, `guide`, `python` and `extensions`.
Pass the generated JSON and matching tree to the family packaging action.
The checked-in schema 2 recipe alone cannot substitute for the expanded inventory.
The compiler, editor and dashboards normalize in their own packaging adapters.

Full builds keep generated receipts in `normalized/FAMILY.json`. Each publisher's
`release-inputs.json` records the source manifest, expanded target recipes, observed WPILib Maven artifacts and
normalized digests for all packages. Signed releases still bind file inventories,
licenses and dependencies. Existing package versions remain immutable. Offline
installer users need only the normal bundle and any required editor sidecar.

SDK acceptance builds a disposable lower-version cohort from the same sources,
including an obsolete file to test removal. This tests exact dependency checks,
upgrades and retained maintenance within the current ABI. It provides no historical
ABI compatibility evidence. Editor, dashboard and Linux compiler checks retain
real upstream or rebuilt upgrade pairs.

## Real dashboard release recipes

The dashboard adapter packages the official **WPILib distributions** of
[Elastic](https://github.com/Gold872/elastic_dashboard/releases) and
[AdvantageScope](https://github.com/Mechanical-Advantage/AdvantageScope/releases).
Each remains an independent publisher and Qt component. The recipes preserve the
complete portable application, bundled runtimes/resources, and upstream notices;
no upstream installer is run during packaging or installation.

`upstream-lock.json` pins exact release asset URLs, sizes, SHA-256 digests, and
project licenses. The checked-in upgrade pairs are Elastic **2026.1.2 → 2027.0.0-beta1**
and AdvantageScope **26.0.2 → 27.0.0-beta-1**. Assets and checksums were retrieved from the
official GitHub release APIs. No floating `latest` URL is used. Downloads and cache
hits are verified against the lock before extraction. Updating the lock is a
reviewed source change; hashes alone do not independently establish publisher
identity.

| Target | Elastic asset | AdvantageScope asset |
| --- | --- | --- |
| Windows x64 | `Elastic-WPILib-Windows.zip` | `advantagescope-wpilib-win-x64.zip` |
| Linux x64 | `Elastic-WPILib-Linux.zip` | `advantagescope-wpilib-linux-x64.zip` |
| macOS x64 | `Elastic-WPILib-macOS.tar.gz` (universal) | `advantagescope-wpilib-mac-x64.tar.gz` |
| macOS ARM64 | `Elastic-WPILib-macOS.tar.gz` (universal) | `advantagescope-wpilib-mac-arm64.tar.gz` |

## Produce a publisher workflow input

From the repository root with the project installed:

```sh
python -m installer_tooling.dashboard_packages --publisher elastic --target linux-x64 --release v2027.0.0-beta1 --revision 2 --output build/elastic-release --release-tar build/elastic-artifact/release.tar
python -m installer_tooling.dashboard_packages --publisher advantagescope --target linux-x64 --release v27.0.0-beta-1 --revision 2 --output build/advantagescope-release --release-tar build/advantagescope-artifact/release.tar
```

Use native runners for the target platform. `--season` defaults to `2027` and
`--channel` to `real-packages`. Use `--channel beta` for the beta registry. Set
`--revision` above that publisher repository's existing revision (the default is
the release's one-based position in the lock, for the disposable acceptance feed).

The output contains `spec.json` and a `payload` directory. Each optional
`release.tar` can be uploaded as the input artifact for
[`publisher-release.yml`](../.github/workflows/publisher-release.yml), with
`spec.json` as its specification. Configure that publisher's existing TUF trust,
archival signing key, and R2/Artifactory destination as described in
[CI signing](../deployment/ci-signing.md). These recipes do not publish externally.

Installed paths are `tools/elastic/` and `tools/advantagescope/`. On macOS, the
original named `.app` is preserved inside that directory. Project licenses and
asset provenance go in `licenses/<publisher>/`, outside the signed app bundle.
No source files inside the application are modified. Recipes check PE, ELF, or
Mach-O architecture; macOS additionally requires local `codesign --verify --deep
--strict` to succeed before and after packaging/installing. This checks signature
integrity without online revocation or Gatekeeper/notarization assessment.

AdvantageScope also carries signature data in macOS extended attributes. The
recipe retains the tarball’s PAX attributes in an owned JSON file, normalizes
redundant AppleDouble entries, and generates a fixed restore script. [Qt IFW 4.11’s disk extraction options](https://github.com/qtproject/installer-framework/blob/4.11/src/libs/installer/libarchivearchive.cpp)
do not restore these attributes, so a component `Execute` operation runs that
script with `/bin/sh` and `/usr/bin/xattr` after extraction. Attribute values are
restored unchanged, without signing keys or re-signing the app. They are attached
to Qt-owned files and disappear when those files are removed. The native gate
checks each declared attribute hash and size, then verifies the complete app
signature. JSON/script handoff keeps this metadata intact even when a publisher
repository is generated on Linux.

Archive extraction rejects traversal, duplicate names, special files, hardlinks,
escaping/dangling/cyclic links, and archive writes below a symlink. Contained
relative framework links are preserved. Qt payload archives use `tar.gz`; signed
publisher manifests record installed file hashes/sizes, executable bits, link
targets, and signature-attribute hashes/sizes. Release artifact handoff also preserves these links and modes.

## Native offline acceptance

```sh
python tools/bootstrap_ifw.py
python tools/check_dashboard_releases.py --ifw .tools/ifw
```

The checker downloads only the host platform's two release pairs, generates
throwaway independent publisher and authority TUF repositories, and assembles
signed baseline/current offline bundles. It then invokes the production native
acceptance checker on the exact candidate ZIP. No production signing/storage
credentials are used.

It installs both dashboards from empty caches, checks the `elastic`,
`advantagescope`, and combined `tools` profiles, installs the baseline, upgrades
both actual versions from the candidate bundle, compares every installed payload
against its signed manifest and a fresh install, checks obsolete-file removal,
and verifies that older media cannot downgrade either app. Hash checks are against
the signed source inventory, so a consistent extraction error in both fresh and
upgraded installations still fails. The report binds the candidate and baseline
ZIP hashes, native target, suite version, upstream versions, and file counts.

The entire install/maintenance worker has networking blocked by a Linux namespace,
macOS sandbox, or Windows program firewall rules. Downloads/package construction
happen before isolation. The worker runs `codesign` inside the macOS sandbox.
Windows rules cover Python and Qt; no dashboard process is launched by this gate.

[`dashboard-releases.yml`](../.github/workflows/dashboard-releases.yml) runs on
relevant pushes/PRs and manual dispatch on all four native runners. Logs,
provenance, and acceptance reports are retained as `real-dashboard-results-<runner>`
artifacts for 14 days. The large application payloads, test private keys, and
throwaway installation trees are not uploaded. The tooling regression
matrix still runs separately.

The native acceptance reports are uploaded as workflow artifacts. They identify the tested application, bundle, upstream versions and installed files.

This validates real installation and maintenance payloads. GUI startup, renderer
behavior, robot connectivity, first-run asset downloads, shortcuts, OS integration,
quarantine/notarization policy, and applications running during an upgrade remain
separate acceptance work. It is not a claim that all application features function
offline. Production bundle publication continues to require its exact candidate
checks and configured storage/signing workflows.

The [clean Desktop real-package workflow](../.github/workflows/desktop-real.yml) also exercises the NativeAOT C#/Avalonia manager with both pinned upgrades on freshly installed Ubuntu 24.04 and 26.04. It removes the original installer and all bundle copies before cached removal/reinstallation of each dashboard, under both Wayland and X11. See [the client acceptance guide](../docs/client.md). Dashboard application startup remains outside this installer gate.

The [static documentation recipe](static-documentation.md) packages the beta 1 user guide and Python API documentation as independent publishers, with local search and equation resources. It installs no Python runtime.

The [Romi/XRP training recipe](training/README.md) supplies optional vendor libraries, descriptors and XRP simulation inputs for the matching shared SDK, with offline Java/C++ functional checks.
