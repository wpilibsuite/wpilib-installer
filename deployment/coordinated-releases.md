# Coordinated and independent package releases

The [published HTTP layout](http-layout.md) describes the shared primary/backup
namespace for package feeds, offline bundles and manager downloads.

Upstream repositories keep their existing publishing process. Tag allwpilib,
GradleRIO and vscode-wpilib after their supporting releases are available, then
review the installer input locks and tag this repository. `org.wpilib.build`
remains one tested Gradle/plugin dependency closure, including native-utils,
ToolchainPlugin, DeployUtils, plugin markers and transitive Maven artifacts.
Those projects do not become separate installer feeds.

## Triggers and outputs

| Trigger | Build and acceptance | External publication |
| --- | --- | --- |
| Push/merge to `main` | Four native targets; matching development manager and offline bundle uploaded as GitHub artifacts | None |
| Manual `coordinated-release.yml` | Selected platform(s), producer manifest; optional debugger reuse | None |
| Push an installer `v*` tag | Same preparation and all four native gates; tag must equal the composition's `release` | Registry, publisher snapshots, offline bundles and accepted production managers, through separate protected environments |
| Manual `elastic-release.yml` or `advantagescope-release.yml` | Selected pinned release and older baseline on all four native targets | Only when dispatched at a repository tag with `publish=true` |

The workflow uses the tooling from the same immutable installer commit. No Python
package needs to be published to PyPI. Upstream repositories need no new actions
or credentials for this interim arrangement.

Successful full-catalog jobs retain `full-catalog-RUNNER-manager` and
`full-catalog-RUNNER-bundle` for 14 days. They use disposable development trust and
must be downloaded together from the same run and platform. VS Code is not
rehosted: the bundle artifact contains `EDITOR-DOWNLOAD.md` with its direct
Microsoft URL and checksum. An online manager can download that archive itself.

Production publisher jobs consume only the accepted same-run
`publisher-TARGET-PUBLISHER` artifact containing `release.tar`. No job downloads
an arbitrary upstream Actions run or signs a PR artifact. All four native build
jobs must pass before any publisher job starts. The handoff includes the reviewed
manifest and lock hashes; executable modes and symlinks survive the tar transfer.

The checked-in `packaging/release.json` builds the alpha-8 SDK baseline directly
from Maven/Gradle plugin artifacts, original Gradle and Temurin archives, VSIXs,
tool archives and documentation sites. All workflows use the same producer recipes.
See [build-time inventories](../packaging/README.md#build-time-inventories) for
Maven trust, offline cache requirements and single-family build commands.

Two corrections have separately allocated internal package versions. Linux
preserves the original Temurin archive's 205 license symlinks, replacing the empty
files produced by the old importer. JDK, Gradle, build, Java, C++ and Java editor
support versions advance together to retain their exact dependency closure. The
user-guide package uses the upstream ZIP captured on 2026-12-14 because Read the
Docs replaced the alpha-8 snapshot; Python API docs still match alpha 8. The guide
excludes only the case-colliding `2026-Game-Data.html` redirect, preserving the
lowercase page. Upstream alpha-8 versions remain unchanged. `-producer` recipe selectors identify the corrected definitions.

Read the Docs download URLs are mutable, although their accepted bytes are pinned
by size and SHA-256. An upstream replacement therefore fails closed. Preserve the
verified objects in the download cache; durable immutable hosting of these site
snapshots is still needed for long-term cold-cache rebuilds. Never refresh hashes
without reviewing the new inventory and allocating a package version.

## Preparing a producer manifest

For a subsequent release, update `packaging/release.json` and
`packaging/release-composition.json` together. The corresponding `.example` files
provide a blank template for filling new producer sources. The example deliberately has
empty source lists instead of invented hashes; it is not a publishable release.
Update the composition, recipe locks and exact release selectors together. If the
resulting payload differs from a published version, review the generated
inventory and allocate a new version. Update the normalized digest for each
changed non-Maven package.

The manifest names a composition, channel and four target sections. The current
release uses `alpha`; channel selection is explicit, not inferred from the tag.
Production bootstrap and publication destinations must match that channel. Each target
must supply all 12 recipe families and revisions for all nine publishers. The
composition retains all 24 components, seven profiles, fixed installation year
folder and exact component versions for each target. Publisher revisions are
monotonic feed sequence numbers, independent of component versions. Allocate a
number greater than the current authenticated feed head, including intervening
independent dashboard releases. Reusing a component version for different bytes
is still prohibited.

Each recipe names a checkout-relative lock and an exact release selector.
For WPILib artifacts, update `wpilib_maven.version` and review the module groups
in `wpilib_maven.families`. Each group combines `group:artifact` names with
filename suffixes. The build substitutes the host classifier for `{host}`.
A group can override `version` for separately versioned libraries such as
mrclib, restrict `target` for the Windows runtime, or set `extract_to` for an
archive such as the API documentation. The generated URLs use the FRC Maven
release repository. Review the expanded target records in `release-inputs.json`.

Maintain `external_maven.central` and `external_maven.plugins` as shared SDK locks.
Each key is the exact repository-relative path. Each value contains the reviewed
size and SHA-256. Update these pins whenever the external dependency closure changes.

Use target-specific `sources` for other inputs. For example, a JDK archive can
select its installed subtree with this mapping.

```json
{
  "url": "https://PRODUCER/EXACT_VERSION/archive.zip",
  "size": 12345,
  "sha256": "REPLACE_WITH_REVIEWED_SHA256",
  "format": "archive",
  "select": [{"member": "jdk-VERSION", "destination": "jdk"}]
}
```

This is illustrative syntax, not an actual pin. `member: "."` selects the archive
root and `destination: "."` maps a selected subtree to the raw input root. A
selection may provide an explicit `files` allowlist relative to its member; the
Windows JDK uses this to select the matching allwpilib runtime DLLs without an
overlay. Archive-level `exclude_members` names reviewed regular-file exclusions
before extraction (for example a case-colliding documentation redirect). Missing,
duplicate or unsafe exclusions fail. A
regular object instead uses `format: "file"`, `destination: "relative/path"`, and
optional `executable: true`. File objects work for individual Maven artifacts,
POMs, Gradle module metadata, VSIXs, licenses and archives passed to a normalizer.
URL query strings are preserved for pinned downloads. Only generated WPILib
release inputs under `org/wpilib/` use build-time hashes. Other downloads must
match their reviewed size and SHA-256 even on cache hits. Overlapping destinations, traversal, escaping
symlinks and unknown archive formats fail; archive scripts are never executed.

| Family | Raw input layout / pinned source |
| --- | --- |
| `sdk` | Direct Maven artifacts under `maven/`, producer JDK under `jdk/`, and the original Gradle ZIP at the lock's `gradle.archive_path` path. The normalizer expands Gradle and adds locked notices. |
| `cpp`, `training` | Direct Maven artifacts at their locked paths. Normalizers add the locked notices and training definitions. |
| `tools` | Original allwpilib tool archives with the filenames in `archive_member`; Windows runtime DLLs under `runtime/` where required. |
| `docs` | Original allwpilib `documentation/cpp` and `documentation/java` trees, plus pinned `LICENSE.md` and `ThirdPartyNotices.txt`. The recipe acquires pinned MathJax and normalizes offline references. |
| `guide`, `python` | Original generated site rooted at `index.html`. The static-doc recipe adds pinned offline MathJax, notices and link adaptations. Python API documentation only; no RobotPy workload. |
| `extensions` | Exact upstream VSIXs at the paths in the extension lock. The normalizer applies the reviewed manager integration and checks the resulting inventory. |
| `compiler` | Original opensdk archive and notices selected by the toolchain lock. Linux declares `debugger_source`, pinning the checkout build recipe and root license. CI builds and validates that recipe before the Linux full-catalog job; `--debugger-inputs` supplies the three output files, whose inventories must match `v2027-1-gdb2`. Optional `sources` can instead map an already published pinned debugger tree. No legacy toolchain import is used. |
| `editor` | Direct Microsoft archive selected by the editor lock. No `sources`; the publication handoff contains its descriptor, not its bytes. |
| `elastic`, `advantagescope` | Official archive and license selected by `upstream-lock.json` and the exact tag. No `sources`. |

The recipe's source commits, normalized installed-file inventories, Maven
resolution evidence and license records remain part of review. The manifest
fetches the already resolved closure; it does not resolve `latest`, fill missing
transitives on the fly, or copy a developer's Gradle cache. Maven parents/BOMs,
classifiers and Gradle plugin dependencies must be included in the reviewed input
set. Identical shared Maven files use the existing shared-claim rules.

Validate and build locally without production credentials (on Linux first build
the debugger as shown in [CONTRIBUTING](../CONTRIBUTING.md#build-the-full-first-release-catalog)):

```sh
python -m installer_tooling.coordinated_release matrix --manifest packaging/release.json
python tools/prepare_coordinated_release.py --manifest packaging/release.json \
  --work build/producer-release --cache build/producer-downloads --ifw .tools/ifw \
  --debugger-inputs build/gdb-release/payload
```

Omit `--debugger-inputs` on Windows/macOS. The second command defaults to the host target and creates publisher handoffs,
a development bundle, bootstrap and separate local editor archive. Build the
matching manager with `tools/build_client.py --source
build/producer-release/registry-source.json` and the usual build options. Use
`--offline` once all pinned inputs are cached; a missing or changed object fails.
The four-platform native workflow also requires fixed-root installation, offline
project builds, editor integration, tools and retained maintenance.

## Independent dashboard releases

The checked-in plans are `packaging/dashboard-releases/elastic.json` and
`packaging/dashboard-releases/advantagescope.json`. They select real locked release
pairs and initially propose revision 1 on `2027/alpha`; these are preparation
plans, not evidence that a production feed exists. Before publishing, update the
exact tag/baseline, channel and per-target revision against the deployed feeds.
Add new upstream release assets, per-target normalized content digests and license pins to `packaging/upstream-lock.json`
and review the source/native-signature provenance before merging the plan.

```sh
gh workflow run elastic-release.yml
gh workflow run advantagescope-release.yml
# Explicit publication, after reviewing the plan and configuring its feeds:
gh workflow run elastic-release.yml --ref elastic-v2026.1.2 -f publish=true
```

Use an independent installer repository tag such as `elastic-v2026.1.2` or
`advantagescope-v26.0.2` for these manual publications. Those names do not match
the coordinated `v*` tag trigger. Dispatches on branches can prepare and validate,
but cannot publish packages, even with `publish=true`.

Preparation packages the official release on the matching native runner. macOS
verifies upstream code signatures after extraction. Acceptance restores the exact
handoff tar and exercises fresh install, workload/profile selection, installation
of the pinned baseline, offline upgrade and refusal to downgrade from older
media. A first publication without a baseline exercises reinstall instead. The
reports record the handoff hash. `initialize=true` explicitly permits an absent
publisher feed only for its first publication; subsequent revisions must advance.

These workflows use distinct logical publisher identities and keys, even while
this repository is their sole writer. Moving a project to upstream-owned actions
later requires transferring writer authority and configuring its reviewed trust
chain; do not add a second concurrent writer to the same feed.

## Production configuration and activation

Create reviewed public bootstraps and publication configuration files first; the
checked-in `.json.example` deployment files are not production configuration.
Each manifest entry points to its publisher/target configuration. Publication
preflight requires the matching primary and backup:

- `https://packages.wpilib.org/installer/SEASON/CHANNEL/TARGET/PUBLISHER` using R2/S3.
- `https://frcmaven.wpi.edu/installer/SEASON/CHANNEL/TARGET/PUBLISHER` using Artifactory.

Provision `publisher-core`, `publisher-distribution`, `publisher-gradlerio`,
`publisher-toolchains`, `publisher-vscode-wpilib`, `publisher-frc-docs`,
`publisher-robotpy`, `publisher-elastic` and `publisher-advantagescope` as protected
GitHub environments. Each holds only that publisher's `PUBLISHER_SIGNING_KEY`,
`TUF_TARGETS_KEY`, `TUF_SNAPSHOT_KEY`, `TUF_TIMESTAMP_KEY` and scoped storage
credentials described in [CI signing](ci-signing.md). Root private keys remain
offline. Environment branch/tag policies must allow the intended tag releases
and, for dashboards, trusted independent release tags.

Publication reuses the existing destination concurrency key and frozen-generation
replication. Coordinated and manual jobs targeting the same feed therefore
serialize in this repository. Both endpoints receive the same signed bytes.
Use the same publisher environment for metadata renewal and frozen-generation
resume; do not rebuild a partly published generation. A stale planned revision
fails safely and needs a newly reviewed number. GitHub cannot atomically advance
36 independent publisher feeds: a failure may leave some feeds published, so
preserve each job's report/generation and complete recovery before activation.

A coordinated tag now calls the production gates in order: registry authorization,
all publisher feeds, accepted offline bundles, production manager build/signing,
exact final-binary full-catalog acceptance, and manager publication. All manager
platforms must pass before any manager feed advances. Main and manual builds keep
disposable development trust and do not publish externally. Independent dashboard
releases advance only their publisher; the separately enabled bundle assembler can
then refresh offline media.

Use [production provisioning](production-setup.md) to create persistent authorities
and reviewed destination configurations before the first tag. The old installer's
Apple/Cloudflare/Artifactory secrets are reused; they do not replace the new TUF and
archival keys. Production macOS signing/notarization happens before acceptance.
Windows Authenticode and manual hardware acceptance remain deferred/outside CI.
