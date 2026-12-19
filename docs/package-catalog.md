# Package catalog development and producer CI

Implement the [approved component catalog, dependencies, and profiles](package-catalog-review.md) within the [first-release scope and fixed roots](production-readiness.md#first-release-milestone), agreed on 2026-11-30. Its [JSON companion](package-catalog-draft.json) is non-deployable design data. Component boundaries, publisher ownership and workload defaults are approved; symbolic constraints still require concrete release-specific versions and ABI acceptance. The first release covers the current WPILibInstaller-Avalonia Java/C++ workloads, editor, tools, training support and documentation, including existing Python API docs. RobotPy workloads and Python editor support are deferred.

[The release manifest](../packaging/release.json) selects producer artifacts for
all 24 components. The [composition](../packaging/release-composition.json) defines
the exact versions, publishers and profiles. Systemcore is the controller target.
Upstream repositories keep their current workflows.

## One package definition, multiple input sources

Each component should have one reviewed definition for its stable ID, publisher, target, installed paths, dependencies, version mapping, licenses, and installation/removal operations. Source adapters obtain and normalize the inputs; the common recipe produces the package. Switching from imported release artifacts to producer build outputs must not change the component identity or installation contract.

```text
Versioned Maven artifacts ─────┐
Pinned upstream archives ──────┼─> common component recipe ─> spec.json + payloads
Producer CI build outputs ──────┘                            └─> release.tar
                                                                  │
                                                   independent publisher workflow
                                                                  │
                                                    TUF repository / offline bundle
```

The common output is the existing publisher input contract: `spec.json`, relative payload directories, and a tar handoff preserving executable modes and contained links. Recipes also record source provenance and any transformations. The same package validation, publication tooling, client, and offline assembler consume either source. Maven remains a packaging input; users download larger combined installer packages, not individual Maven artifacts.

Do not create temporary public component IDs for imported packages. Development repositories use separate trust and publication destinations; the approved component IDs are the intended final ones. Existing synthetic fixture IDs do not, by themselves, establish compatibility or a migration promise for installed development builds.

## Development inputs

Use the released alpha-8 SDK and the [build-time inventory rules](../packaging/README.md#build-time-inventories).
Include plugin markers, transitive artifacts and parent/BOM metadata. Verify the
complete closure with a fresh Gradle cache offline. Preserve executable modes,
contained links, signature metadata, licenses and notices.

Download only the selected host platform's package set, plus platform-independent material and cross-compile target artifacts that those packages require. A Linux development installation can still need Systemcore-target libraries; filtering to the host classifier alone is incorrect. Use a verified download cache so repeat packaging can run without network access once inputs are present. Missing inputs must fail with their identities, not silently produce an incomplete package.

Do not blindly re-run the legacy installer's setup steps. Inventory them and assign each to a recipe transformation, an explicit reversible component operation, or future OS integration. Maven metadata generation, Gradle setup, VS Code settings/extensions, tool launchers, and shortcuts need this review. Generated metadata must have clear ownership, especially when multiple components share a Maven directory. User-edited configuration and project files are not disposable package payloads.

## Editor layout and activation contract

The five extension archives and the separately downloaded VS Code application
have independent version identities. Editor upgrade acceptance uses direct
Microsoft archives for versions 1.133.0 and 1.134.0.

The pinned Linux editor's `resources/app/LICENSE.rtf` contains the same restriction
on sharing/publishing the product as Microsoft's [VS Code binary license](https://code.visualstudio.com/license)
(section 5). The source repository's MIT license is not the binary distribution's
license. Do not assume that the distribution publisher may rehost/repack this
archive or put it in a publicly hosted offline ZIP. A separately established
redistribution authorization would need to be recorded before doing so.

The implementation preserves direct acquisition from Microsoft's locked
URL. The browser download page can list the matching editor archive beside the
WPILib bundle, with its exact version, length and digest; users transfer both files
to the offline machine. Authenticated external-asset descriptors and the native import path verify the
exact archive and preserve its license and notices. Connected bundle GUI installs
visibly default to downloading missing archives after review; users can disable
that option for strictly offline installation. CLI bundle installs require explicit
`--download-assets`. A supplied archive or verified cache is preferred, and package
versions stay pinned to the bundle. The [managed editor recipe](../packaging/editor/README.md)
now locks the real Linux, Windows and universal macOS archives and emits identical
metadata-only packages from producer archives. Its native
Qt gate covers initial installation and same-version maintenance. Separate native
editor-version upgrade and full-catalog gates cover actual editor launch, extension
activation, SDK discovery, generated offline projects and language services; exact
checkpoint evidence is recorded in [production readiness](production-readiness.md#established-capabilities). Replacing Microsoft
VS Code with a source-derived editor is a separate compatibility decision, including
the licenses of its language extensions.

The shared publisher/composition path now supports an optional `data_archive` on a
package alongside its ordinary `payload` directory. The record contains `path`
(relative to `spec.json`), `prefix` (a literal install-relative directory), `size`,
and `sha256`. For example, an archive rooted at `VSCode-linux-x64/` with prefix
`editor` must exactly match a normalized payload rooted at
`editor/VSCode-linux-x64/`. ZIP and tar.gz inputs retain their original bytes.

Publication copies and hashes the input, safely extracts it for comparison with
all declared payload records, and rejects differences in names, content, executable
modes or contained symlinks. A generated Qt component script extracts the original
archive under the prefix; Qt owns installation, replacement and removal. After
`repogen`, publication checks that the archive digest and length still match.
Composition and `release.tar` preserve the archive and rewrite only its local
handoff path. Inputs requiring extended-attribute restoration are not supported by
this unchanged-archive mode yet; the existing normalized macOS recipes remain the
path for those packages. Native tests exercise both formats, version replacement,
obsolete-file removal, failed-publication preservation and uninstall.

The ordinary `data_archive` mode hosts the archive and includes it in offline
bundles. For a distribution that must be acquired directly, use the separate
**metadata-only external handoff**: `external_archive` contains `url`,
`download_name`, `prefix`, `size` and `sha256`; the package supplies exact
`file_records` instead of a local `payload` directory. Composition and `release.tar`
then contain metadata only, without an upstream binary or extracted payload.

The registry authority must approve the publisher's exact `external_origins`.
Sources use direct HTTPS URLs; redirects are rejected even to another approved
origin. Pin a stable final asset URL, not an expiring redirect. Explicit loopback
HTTP origins are supported for acceptance fixtures. The publisher downloads the
locked input privately and uses the same extraction/inventory check as ordinary
unchanged archives. Release schema 2 signs an `external_files` mapping from Qt
archive names to their direct URLs and browser names, with lengths/digests in the
ordinary signed file table. Only `DownloadableArchives` entries may be external.
The local publisher and both CI publication paths omit those archive bytes from
hosted output. Indexes, scripts and other metadata remain hosted and verified.

The Python reference adapter can acquire these archives explicitly online, import
local files with repeatable `run --asset PATH` arguments, and replay verified
cache entries offline without fetching. Offline bundle schema 4 binds the exact
`external_downloads` list to its signed publisher releases and pinned registry,
while omitting upstream archive bytes. Browser publication schema 2 lists direct
upstream links, filenames, lengths and SHA-256 values alongside the bundle ZIP.
Users transfer those intact files with the ZIP and installer. Only selected
packages require their sidecars; removal needs no archive. Local files are copied
into the private cache and verified before Qt runs.

The C# manager now supports release schema 2 and bundle schema 4, including
registry-approved direct downloads, repeated `--asset PATH` arguments, GUI archive
selection, prerequisite review and the shared verified cache. Missing media never
initiates an offline fetch; removal requires no original archive. Native client
acceptance covers isolated offline installation/upgrades, retained maintenance,
redirect rejection and offline-to-online updates on all four CI targets.

The automated publication gate acquires exact candidate and baseline sidecars into
private temporary storage before isolating the native worker. It verifies them
again inside isolation and imports them into independent empty caches for each
operation. Acceptance suite 3 binds all required archive hashes/lengths. Acquisition,
verification or installation failure preserves the last successful public bundle;
no upstream archive enters shared CI caches or uploaded artifacts. Do not enable
the editor recipe in the production registry until the real editor/layout checks
are complete. Older clients reject release schema 2 and bundle schema 4. No Microsoft
editor binary is rehosted by these changes.

The external-asset contract must bind each archive's repository filename, HTTPS
source, browser download name, length and SHA-256 to the authenticated publisher
manifest and authority-approved source policy. Only declared data archives may be
external; repository indexes, scripts and trust metadata remain ordinary verified
publisher files. Publication and offline assembly must omit external archive bytes
from hosted output while preserving the exact required identities. Offline clients
must verify local sidecars or retained cache entries before invoking Qt, and must
never turn missing local media into an implicit online fetch. Reject unsupported
manifest/bundle formats in older clients. Exercise wrong-file/corruption rejection,
selection of packages that need no sidecar, offline install and upgrade, and
maintenance after both the original bundle and sidecars are removed before enabling
this recipe in the catalog. Both reference-adapter and installed-client tests cover
these sidecar flows with synthetic upstream archives; they do not establish real
editor compatibility or redistribution rights.

The historical alpha-8 WPILib VSIX (`21f0f21418ffad867c763d6b3bf2ac299f9a4b7a8d41c18a9cafe324fdedeac4`),
from the [extension inputs](../packaging/release.json), computes a
fixed `2027_alpha7` SDK location in its bundled `extension/out/extension.js`:

- Windows: `%PUBLIC%/wpilib/2027_alpha7` (with `C:/Users/Public` as the fallback).
- Linux: `$XDG_DATA_HOME/wpilib/2027_alpha7` when that variable is absolute;
  otherwise `$HOME/.local/share/wpilib/2027_alpha7`.
- macOS: `$HOME/.wpilib/2027_alpha7`.

It does not expose an SDK-root preference in its extension configuration. The
installer's arbitrary-root CLI build checks therefore do not establish editor
compatibility. The production decision is now to preserve the current legacy
installer's [fixed roots](production-readiness.md#fixed-installation-roots), including
`$HOME/wpilib/<year-folder>` on macOS. The [locked extension recipe](../packaging/editor/extensions.md)
now supplies the explicitly versioned `2027.0.0-alpha-8.installer.1` expanded
WPILib extension, with corrected SDK discovery and generated Gradle settings.
The original VSIX remains unchanged. Alpha-8 GradleRIO uses the manager's checked
historical-path alias to reach that same SDK; neither home redirection nor a
second installation is used. Native editor/profile qualification remains required.

Editor acceptance must activate the installed extensions and exercise project
creation and offline builds from the selected SDK, including a path with spaces,
SDK upgrades, and retained maintenance. Check the actual native extension servers
and first-run downloads, preserve editor/extension licenses, and keep generated
settings and user extensions separate from immutable package-owned files. Listing
installed extensions is a useful prerequisite, not the complete functional gate.

## Initial catalog work

The following are recipe families to implement, not a final list of component IDs. Keep independently updated components separate while making tightly coupled SDK closures explicit.

| Family | Development source | Eventual producer integration |
| --- | --- | --- |
| WPILib Java/C++ libraries, headers, native libraries, examples and documentation | Legacy release payloads and locked Maven closure matching its SDK/GradleRIO version | Release outputs from allwpilib and the relevant SDK producers, normalized by the same recipes |
| Gradle/GradleRIO offline support and vendor metadata | Legacy archives plus exact plugin, wrapper/distribution, dependency and vendor inputs | Producer build outputs or locked dependencies assembled by the owning release workflow |
| JDK and native toolchains | Legacy payloads or the exact upstream distributions named by its release configuration | A distribution-maintenance workflow using the same pinned upstream recipes; not every third-party dependency has a WPILib-controlled CI |
| VS Code and extensions | Legacy payloads where present, supplemented by pinned editor/VSIX assets | Extension producer CI plus a pinned editor-distribution recipe |
| WPILib desktop tools | Legacy or Maven release artifacts, including runtime dependencies | Respective tool/allwpilib release outputs |
| Elastic and AdvantageScope | Existing pinned official WPILib release adapters | Each project's release CI, preserving its independent repository and schedule |
| RobotPy | Pinned standalone Python and compatible wheel/runtime closure; do not assume it exists in the legacy installer | RobotPy's release workflows using the same Python/runtime recipes |

For ordinary shared files, choose one owner and declare package dependencies. Standard non-executable Maven artifacts may instead have identical signed file claims in multiple components; see the [shared Maven contract](client.md#shared-maven-artifact-claims). Define version ordering and a packaging revision scheme before publishing: corrected or differently assembled content needs a new component version, even when the upstream version is unchanged. A higher repository revision alone does not make same-version replacement safe. Retain the original upstream version separately in provenance.

## Producer workflow interfaces

Develop small, versioned packaging actions/scripts alongside each importer. A producer should supply its already built, tested, and platform-signed outputs plus the recipe, target, version, and provenance. Packaging should not repeat the producer's build or require downloading the old monolithic installer. For dependencies not built in that repository, the recipe can continue consuming reviewed locked upstream inputs.

The packaging interface should:

1. Validate native architecture, required files, compatibility, licenses, signature metadata, and ownership using the common recipe.
2. Emit the existing `spec.json`/payload tree and `release.tar`, together with an inventory/provenance report; use native runners where signature verification requires them.
3. Run on PRs with disposable trust and no publication credentials. Package creation must be independently usable as a local script, so it can also drive import tests.
4. Hand the same-run artifact to the existing SHA-pinned [`publisher-release.yml`](../.github/workflows/publisher-release.yml) on authorized releases. Publication and renewal retain publisher-specific secrets, TUF roles, Artifactory/R2 behavior, and serialized index updates.

A publisher release currently supplies its complete current component set. A repository producing only part of a publisher's catalog must not replace the catalog with that subset. During integration, either compose that publisher's complete input in its owning workflow or give independently released components their own authorized publisher repository. Do not introduce multiple uncoordinated writers to one feed. Independent Elastic, AdvantageScope, and RobotPy publication remains the intended arrangement.

The first [SDK producer-facing action](../.github/actions/package-sdk/action.yml) is implemented for the locked Linux/Windows/macOS Java closures; the catalog recipes are implemented, while producer adoption remains operational work. The reusable publication workflow is implemented today. See [CI signing and handoff](../deployment/ci-signing.md). Pin both the action/tooling and reusable workflow to reviewed immutable revisions when integrating them into producer repositories.

## Equivalence and acceptance

Equivalence means the same supported installed functionality and component contract, not necessarily byte-identical compressed archives. For inputs from the same upstream release, compare installed file inventories, hashes, modes, links, signature metadata, dependencies, and licenses between import and producer-output paths. Explicitly record allowed differences such as source provenance and regenerated metadata. Do not claim equivalence to a release by comparing only two newly generated inventories; use the locked upstream contents and expected layout as the reference.

For each recipe, add its import/build-output parity checks and native installation tests together. Test fresh installation, a real older-to-newer upgrade, removal and reinstallation from retained caches after deleting original media, and dependency-removal protection. Include an upgrade pair with removed/renamed files, or a separate targeted case if the real pair does not have them. Preserve package-owned/user-owned file boundaries.

SDK acceptance must also compile representative Java and C++ projects with networking disabled and no pre-existing user Gradle/Maven caches, using the installed toolchain and package closure. RobotPy needs equivalent offline Python import/build or tooling checks against its bundled runtime and wheels, with deployment assets validated for the selected Systemcore OS/architecture and Python ABI. Installation hashes alone do not establish a usable development environment. Physical-device deployment and application-specific integration remain separately identified coverage.

## Producer rollout

The alpha-8 catalog and recipe/acceptance entry points are implemented. Continue
producer adoption through the existing shared handoff:

1. Validate each producer's output against the locked imported baseline, including installed inventories, provenance and offline functional checks.
2. Pin its action/tooling and reusable publication workflow to reviewed immutable revisions; provide complete publisher composition and assigned signing/storage ownership.
3. Validate upgrades from imported packages to producer-built packages in development feeds, coordinate version allocation, and activate production publication only after release approval.
4. Retain the pinned import path for historical baselines and regression tests.

Importing legacy release payloads is separate from adopting an existing legacy installation. The first release requires the old installation at the same root to be removed first; detect it and stop without mutation, then allow fresh installation after removal. In-place legacy migration is outside the milestone. New-manager upgrades, fixed-root integration and package uninstall have automated lifecycle coverage; complete manager self-removal and final release acceptance remain separate in the [production-readiness plan](production-readiness.md#existing-same-root-installations).
