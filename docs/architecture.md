# Installer architecture

The implementation decision is **NativeAOT C#/Avalonia GUI/CLI plus a private Qt Installer Framework engine**, with Python tooling for package publication and offline assembly. The client is under development; passing the current acceptance suite does not complete the [production release gates](production-readiness.md).

## Client and installation boundary

The delivered application contains its public trust bootstrap, Qt worker, and platform runtime dependencies. The GUI and JSON CLI share the same verification, planning, and execution code. Python is not an installed-client dependency. The application persists itself and verified media/caches into the installation so that maintenance works after the original executable and USB bundle are removed.

The C# core authenticates registry and publisher metadata, checks compatibility, package ownership and payload hashes, and stages verified local repositories before launching Qt. Qt owns extraction/component operations and `components.xml`; the client does not create a competing mutable component inventory. Package scripts run with installation privileges and must be reviewed as trusted publisher code.

The public NativeAOT launcher extracts a private native application for each invocation. GUI launches also extract Avalonia rendering libraries; CLI launches omit those unused libraries. Both GUI and CLI use the same application; neither launches Python or requires a .NET installation. The installed copy is the public launcher with all embedded assets, not the temporary private executable.

Install, update, package removal and uninstall run in a private coordinator started
through another copy of that public launcher. Its extraction, installation lease,
Qt child and state commit outlive the front end. Current-user IPC carries the
operation only after a one-time peer proof, and the coordinator requires an explicit
apply acknowledgment before mutating packages. It rechecks the approved plan and
licenses; IPC grants no package trust. Disconnection cancels preparation, while an
acknowledged operation continues with bounded progress delivery. A configured TLS
session and credentials transfer in memory, preserving offline operation's lazy
network initialization. A local journal supports reviewed preparation cleanup,
completed-commit recovery and verified rollback after partial Qt mutation.
Process-termination acceptance and remaining power-loss qualification are documented
in [operation recovery](operation-recovery.md).

Linux uses host graphics, the Ubuntu 22.04 ABI baseline, and private client OpenSSL libraries. A narrowly scoped matched X11 keyboard fallback is available when the desktop lacks that bridge. Qt library/font paths are set only on its child process; the GUI does not inherit Qt's general library directory. Native Wayland is explicitly enabled; Avalonia currently describes that backend as experimental. See the [runtime contract](self-contained-runtime.md) and [client guide](client.md). Windows and macOS retain private native libraries and Qt assets.

A review binds the complete before and after package records, selected dependency closure, installation, operation and registry identity. The manager verifies the changed archives before starting a single journal. It installs additions first, checks that Qt advanced only approved dependencies to their exact target versions, then applies any remaining upgrades. It verifies the entire resulting inventory before committing. Unchanged components remain in the review fingerprint and require no Qt mutation or license acceptance. A real online change caches the selected dependency closure so packages originally installed from offline media remain available for cached reinstall. A repeated installation still authenticates metadata and checks the approved fingerprint but skips the bundle copy, payload staging, worker and journal.

Retiring a publisher removes its offers from the signed registry. Installed components remain in local inventory with their original records until explicitly removed. They receive no updates from an absent source. An unrelated change must satisfy their dependencies and file claims, including the shared Maven ownership rules. The offline publication gate checks the same combined inventory and verifies retained files after a candidate upgrade.

Package removal checks retained dependency/ownership records. `uninstall` removes all installed packages using local Qt operation records without repository access; user files, the manager and caches remain available for reinstall. Complete removal of the maintenance application/caches is a separate future operation.

## Independent publication and dynamic discovery

The authority's authenticated registry describes publishers, repository URLs, component allowlists, minimum revisions, profiles, and deterministic repository precedence. Core WPILib, Elastic, AdvantageScope, and RobotPy publish independently. Other publishers can be added through a new authorized registry revision without replacing installed executables, provided the existing schema, trust policy, target, and package operations can represent them.

Repositories are ordinary HTTPS-accessible files. Qt metadata and larger combined payload archives represent installable packages, rather than individual Maven dependencies. Each publisher has its own TUF root/targets/snapshot/timestamp roles and release catalogs. Tight ABI/version coupling belongs in package compatibility constraints or a shared core release, rather than an assumed atomic release across independent publishers.

Publisher catalog schema 2 contains an ordered, bounded history of release-manifest references, each with a revision, byte length and SHA-256. Clients verify the small catalog through TUF, fetch the referenced immutable `releases/<revision>/release.json` files on demand, check their exact bytes and independent publisher signatures, and then choose a compatible package set. This avoids repeating every installed-file inventory in one TUF target. The catalog and each manifest retain independent 8 MiB bounds, with at most eight retained manifests per publisher. Payload archives are still fetched only for selected packages. Older inline catalogs remain readable, and format changes preserve the same publisher rollback identity.

The local `.wpilib-manager.json` aggregates installed package records across
publishers and has a separate 64 MiB bound. Its schema remains unchanged. The
client serializes and checks the planned state before previewing or applying a
package change, then writes it atomically only after Qt's complete inventory
matches the plan. This permits the combined SDK, compiler, tools and documentation
inventory to exceed one publisher's limit without increasing any network or TUF
metadata limit. Both local state and individual metadata reads are bounded while
streaming, even if a file grows after its initial length check.

CI publishes immutable content first and advances mutable indexes last. R2/S3 uses conditional replacement; Artifactory uses staging, verification, promotion, and a serialized writer per publisher/destination. Metadata renewal does not rebuild payload archives. See [CI signing](../deployment/ci-signing.md), [TUF operations](../deployment/tuf.md), and [Artifactory](../deployment/artifactory.md).

Production requires one signed generation replicated identically to the R2 primary
and Artifactory backup. The client must automatically try Artifactory when R2 is
unavailable, using an authorized endpoint mapping and the same logical repository
identity, verified cache and rollback history. Endpoint selection changes transport,
not signed content or trust. Frozen-generation replication and client availability
fallback are implemented with automated storage and native HTTPS fixture coverage.
Production trust, storage mappings and live endpoint acceptance are still required;
see the [replication and
fallback contract](../deployment/ci-signing.md#identical-publication-and-automatic-fallback).

## Package catalog migration

Develop the real catalog from pinned legacy-installer releases and Maven/upstream artifacts while building the producer-facing packaging actions in parallel. Both input paths feed the same component recipes and existing publisher handoff, so producers can adopt publication independently without changing installed package identities. This work must include offline SDK functional checks and an audit of legacy setup operations, not just archive splitting. See the [catalog development and producer CI plan](package-catalog.md).

## Online and archival trust

The native client uses `Tuf` 1.1.1 for online TUF verification; historical proof validation calls its public threshold verifier. It authenticates registry refresh and publisher catalogs, verifies cached metadata again before use, enforces expiration/rollback protection, and rejects invalid metadata rather than treating it as a transport failure. Transport failures may use still-current verified caches. Root catch-up is bounded per operation and resumable from verified progress; expired bootstrap roots and histories longer than 1,024 rotations do not bypass chain verification.

The installed manager shares one transport policy across TUF metadata and payload
clients. Per-user settings support system/direct/manual proxies and optional public
PEM root CAs. Manual credentials stay in memory or come from a named environment
variable; they are never saved with settings or attached to origin requests. The
application preserves system TLS trust and permits an additional root only when
issuer trust is the sole outstanding certificate failure. Hostname, validity,
usage, redirects and TUF verification retain their checks. TLS failures cannot
trigger availability fallback. Offline and explicit cache operations initialize
no transport, allowing maintenance after proxy/CA resources disappear. See the
[network configuration contract](../client/README.md#proxy-and-tls-settings).

For each repository, a catalog proof holds the timestamp, the exact versioned snapshot and targets it references, and the hash-named catalog body. Under the repository lock the manager preserves the current TUF view and the last application-accepted view, which may differ after an unsuccessful catalog check. A delayed acceptance cannot replace a newer current view. Once a pointer is durable, cleanup can reclaim unreferenced complete proofs. Failed cleanup is retried on later refreshes. Root rotation history and authenticated rollback checkpoints remain separate and can grow with actual root rotations.

Offline bundles use a separate archival authority with explicit indefinite authorization. The signed bundle binds its registry revision/hash, exact publisher manifests and archives, and matching archival trust. No clock adjustment or network connection is needed to use matching old media. An offline bundle cannot silently teach a client to trust a new key, erase newer online cache state, or request a downgrade of an installed component.

An old offline installation can later update online using its original online root and the preserved root history. Online root/key rotation is independent of the archival authority embedded in old media. Disconnected clients cannot learn subsequent revocations; this is an explicit archival policy, not an online expiration exception.

## Browser-downloadable offline bundles

The assembler reads the registry and selects the latest compatible publisher revisions for one OS/architecture. It includes that complete current package set, its authenticated registry snapshot and trust evidence, and a signed binding. It excludes other platforms and unrelated historical versions. The user downloads the platform ZIP and matching installer through a normal browser and can carry both on USB. For distributions that require direct upstream acquisition, the signed bundle records additional archive identities and the browser page links those upstream files. Users carry these intact sidecars with the ZIP; the installed client verifies them before use, without an implicit offline fetch.

Profiles are registry data. The first-release wizard offers independent Java,
C++ and Tools workloads, all selected initially; maintenance initializes the same
controls from installed inventory. Advanced selection exposes individual packages
and additional profiles. All 24 first-release components have locked alpha-8
recipes and combined native acceptance checkpoints. RobotPy runtime/workloads and
Python editor support are deferred; existing Python API docs are included. See the
[catalog contract](package-catalog-review.md) and [exact acceptance scope](production-readiness.md#established-capabilities).

Offline publication validates the exact candidate and upgrade baseline on native platforms before promoting the download page/index. Declared upstream archives are acquired into private temporary storage before isolation, reverified inside the worker and never uploaded with candidate artifacts or shared caches. Failed assembly, validation, upload or promotion preserves the last successful bundle. Producer release notifications and reconciliation can refresh bundles without blocking independent online releases. See [offline publication](../deployment/offline-bundles.md) for storage layouts and signing requirements.

## Repository responsibilities

- `client/`: installed application, TUF verification, caches, planning, UI/CLI, and worker execution.
- `tooling/installer_tooling/`: publisher/authority operations, assembly, recipes, and native publication gates.
- `installer_tooling.qt_engine`: build the private worker and inspect Qt inventory.
- `installer_tooling.reference_client`: Python acceptance adapter for tests and publication gates; not shipped to end users.
- `tools/` and `.github/workflows/`: repeatable builds and acceptance entry points, including fresh Desktop VMs and headless containers.
- `packaging/` and `deployment/`: reviewed upstream inputs and deployment contracts.

Package IDs, wire schemas, `.wpilib-manager.json`, cache locations, and Qt inventory are compatibility contracts. See the [development guide](../CONTRIBUTING.md) for build and test commands.

## Production decisions and remaining work

The first-release component scope, fixed installation roots, guided multi-select
Java/C++/Tools wizard, primary R2/backup Artifactory public endpoints, identical
signed publication to both and automatic client fallback are settled.
Windows Authenticode signing is deferred beyond the first milestone; macOS signing
uses the established WPILibInstaller-Avalonia GitHub Actions secret convention.
That repository already dual-publishes its build outputs to Artifactory and R2 and
provides the release-infrastructure reference for this integration.
Released `v2027.0.0-alpha-8` is the testing baseline; the current source's
`2027_beta1` configuration is unreleased. Existing same-root legacy installations
must be removed before fresh installation, so in-place legacy migration is outside
the first milestone. Existing new-manager upgrades and maintenance remain required.
Fixed roots and legacy conflict detection, verified rollback, reviewed application
shutdown, guided AppArmor setup, authenticated manager updates, macOS signing
automation, replicated publication, editor/tool integration and complete catalog
packaging are implemented. Remaining gates include production credentials and
exact signed-artifact acceptance, source/relinking review, manual UX and the wider
clean-machine/hardware, storage-fault and reboot matrix. RobotPy workloads are
deferred; existing Python API documentation remains in scope. The [readiness
plan](production-readiness.md) is the current checklist, with [deployment
configuration](../deployment/ci-signing.md#approved-production-endpoints) recording
the selected endpoints and remaining operational inputs.
