# Production-readiness plan

The selected implementation is the NativeAOT C#/Avalonia client in `client/` with a private Qt installation engine. The manager does not require a system Python installation. This repository has moved beyond choosing an implementation, but **there is no production release readiness claim**. Test artifacts embed disposable public trust and must not be distributed as the production installer.

## First release milestone

Scope and catalog design were approved on **2026-11-30**. The first release must
cover the components of the current **WPILibInstaller-Avalonia** installer: complete
Java/C++ workloads and tools, preserving its fixed installation-root rules. This
is the first production milestone, not a reduced preview. The catalog's component
boundaries, publisher ownership and profile defaults are accepted, subject to the
workload-selection behavior below; exact artifact locks and native acceptance
remain required.

Use the [released `v2027.1-1.0-beta` installer configuration](https://github.com/wpilibsuite/WPILibInstaller-Avalonia/tree/8b5904d6e2fad1b09ee2babb33b8e90213bce3ee)
for the component inventory, installation roots and producer versions.
Generate a disposable lower-version SDK cohort from the current recipes for
upgrade and obsolete-file cleanup coverage. Keep real editor, dashboard and
Linux compiler upgrade pairs. Earlier acceptance evidence applies to the
specific builds tested. The beta requires its own native release matrix.

| Included component family | First-release coverage |
| --- | --- |
| Java/C++ development | Shared SDK, Java and C++ SDKs, JDK, Gradle, GradleRIO, Systemcore compiler/debugger/sysroot, complete offline build/deployment dependencies, simulation assets and bundled vendor descriptors, including Romi/XRP support. |
| Editor | Managed VS Code and WPILib, C++ and Java extension sets, with working SDK discovery, project creation and offline builds. Preserve direct acquisition/import of the separately downloaded editor archive. |
| Tools | Glass, OutlineViewer, SysId, Data Log Tool, WPIcal, Elastic and AdvantageScope, including their private runtime dependencies. |
| Documentation | WPILib user guide and Java, C++ **and Python API documentation**. Existing Python documentation is explicitly retained without a Python runtime dependency. |
| Integration | Environment/launch wrappers, tool discovery, icons/shortcuts and editor setup supporting those workloads at the existing fixed roots. Shared generated state needs explicit ownership and safe removal. |

RobotPy's standalone runtime, host SDK/wheels, controller deployment assets and
Python editor workload are deferred. Their catalog entries remain future design
work, not first-release blockers. The first-release subset has **24 components and
7 catalog profiles across 9 publishers**; the `robotpy` publisher supplies only the
Python API documentation in this milestone. Systemcore remains the only robot
controller target. Host acceptance remains Windows x64, Linux x64 and macOS
Intel/ARM64; this component-scope decision does not enable Windows/Linux ARM.

### Fixed installation roots

Use the current installer's `InstallerResources.GetDefaultInstallDirectory`
contract. The selected release defines the installation year shown as
`<year-folder>` below.

| Host | Installation root |
| --- | --- |
| Windows | `%PUBLIC%\wpilib\<year-folder>`; use `C:\Users\Public` when `PUBLIC` is blank or unset. |
| Linux | `$XDG_DATA_HOME/wpilib/<year-folder>` when configured; otherwise `$HOME/.local/share/wpilib/<year-folder>`. |
| macOS | `$HOME/wpilib/<year-folder>`. |

The `v2027.1-1.0-beta` installer sets `wpilibYear = '2027'` in
`scripts/versions.gradle`. Use `2027` on each platform.
The client now accepts this exact value through the bootstrap's
`wpilib_year_folder` field and derives the platform default above. Focused
contracts cover the root rules and the same-root removal guard. Fourteen local
Linux native checks pass with networking disabled, covering default/XDG roots,
legacy removal, conflicting paths, retained maintenance and interruption after
compatibility-link publication. The journal publishes `$HOME/wpilib/<year-folder>`
only after successful package installation, without replacing existing files or
links. An existing link to that exact root is reused. The link remains after
package uninstall because the manager and its verified maintenance cache remain.
The same journal contract publishes `$HOME/.wpilib/<year-folder>` on macOS as an
alias to the approved `$HOME/wpilib/<year-folder>` root. Beta 1 GradleRIO uses the approved root directly. The alias preserves compatibility with older clients. Foreign aliases are
rejected before mutation, and interrupted publication is recoverable. Portable
contracts and the extended native macOS alias gates on Intel and Apple Silicon
pass; the final release matrix remains pending. Developer `--root` overrides and disposable fixture roots remain
test facilities.

### Existing same-root installations

**The first release may require removal of an existing legacy installation at the
same root before proceeding. In-place legacy migration is outside this milestone.**
Detect the conflicting installation and explain the required removal before any
package mutation. Do not adopt its inventory, automatically remove it, or overwrite
its files. Recheck the destination after removal and preserve unrelated user data
and installations in other seasonal roots. Root/link aliases must not evade the
conflict check. Normal upgrades and retained maintenance of installations created
by the new manager remain supported; those are not legacy migration.

Acceptance must cover a blocked same-root legacy installation with unchanged files,
clear removal guidance, a fresh install after removal, other roots left untouched,
and successful maintenance of an existing new-manager installation.
Fresh installation preserves unrelated personal files left after removal or
rollback. Existing installer state, legacy workload directories and any selected
payload-path collision are rejected before Qt starts; the client does not adopt
legacy installations. Local Linux NativeAOT acceptance now covers the
guard, alias rejection, unchanged legacy files, fresh installation after manual
removal, and normal upgrade/retained-maintenance behavior. That 55-check run used
local development mode without network isolation and is not four-platform release
acceptance.

### Guided workload selection

The first release requires a guided wizard. Its initial selection step shows
**Java**, **C++** and **Tools** as independent, multi-select workloads, with **all
three selected by default**. Package details are hidden behind **Advanced
selection**. Combining workloads forms one dependency-resolved selection; shared
packages appear once. Java/C++ select their SDK, editor support and documentation;
Tools selects the seven applications independently. Language selections do not
silently reselect tools when Tools is unchecked. These refinements are reflected
in the approved catalog profile defaults.
Advanced customization must remain visible as a customized selection when returning
to the workload step, without silently resetting choices. The remaining flow
covers source/media prerequisites, the fixed destination, change/license review,
installation progress and completion. See the [wizard acceptance
requirements](client-ux-acceptance.md#first-release-guided-wizard).
Release-configured bootstraps enable the fresh wizard and the same independent
Java/C++/Tools controls in maintenance. Maintenance initializes from installed
inventory, shows partial workloads as mixed selections, and preserves shared and
custom package choices when checking a source. Individual packages and additional
profiles stay under Advanced selection. Development bootstraps without a release
folder retain the package-oriented interface. Managed
UI checks exercise all eight selection combinations and preserved customization,
with populated, minimum-size and expanded-text screenshots. Completion and
maintenance now expose an installed-editor launch action and an installed-tools
menu. All seven tools use the retained manager’s verified launch commands, including
the tool picker in the WPILib editor extension. The adapter keeps
writable user settings, extension registration and Gradle wrapper cache in a
separate user profile, preserves existing JSONC settings and user extensions,
and verifies the package-owned launch inputs. Final platform/accessibility
acceptance remains open. Per-user Linux/Windows application entries and a macOS
manager alias are implemented with ownership receipts and independent retry;
focused ownership/interruption and real Linux desktop-launch contracts pass.
Running-application preflight lists affected processes in the change review.
The user can approve closing those exact processes; approval is never preselected
or retained by Retry. Windows requests normal window closure, and Unix sends
SIGTERM. Applications that remain open block mutation; there is no force kill.
Unchanged dependencies do not block unrelated operations. Local native shortcut
and shutdown-consent acceptance passes, including refusal without consent followed
by approved closure and removal of a real tool. Final platform checks remain pending.

On Linux, completion and installed maintenance now offer **Enable application
sandbox…** for installed VS Code and AdvantageScope. The review shows the exact
application paths and AppArmor policy before **Authorize setup…** invokes polkit.
The privileged helper rechecks the approved plan, compiles and loads only the
root-owned WPILib policy, and verifies the resulting kernel profiles. It preserves
global user-namespace restrictions and does not store credentials. Local managed
and NativeAOT checks cover normal/minimum review layouts, cancellation, unsafe or
changed policy refusal, load failure and retry. The clean Desktop activation and
renderer checks pass on Ubuntu 24.04 and 26.04 at the recorded
[Desktop checkpoint](#established-capabilities); interactive polkit authentication
is a separate manual acceptance item.

### Combined catalog acceptance

`packaging/release-composition.json` records all 24 exact component versions on the
four supported targets, their nine publishers and seven profiles. The composition
gate rejects missing components, changed versions, conflicting file ownership,
unresolved dependencies and cycles before publication. All first-release recipe
families now have concrete inputs, including the five pinned language extensions.
The expanded WPILib extension carries an explicit adapter version for the approved
macOS root and installed-tool discovery. The adapter invokes only the retained
manager’s fixed launch commands without a shell; original VSIX archives remain
unchanged.

`tools/prepare_coordinated_release.py` composes and signs a complete development catalog
with disposable trust. Its original Microsoft editor archive stays a separate
verified sidecar. `coordinated-release.yml` runs the combined NativeAOT installation,
fixed-root discovery, native editor launch, extension activation, generated offline
Java/C++ wrapper builds, both language servers’ definition lookup, seven native
tool launches and retained maintenance on
four hosts. This explicit milestone gate supplements the individual recipe suites;
adding the workflow is not evidence that its matrix passed. All 22 local Linux combined checks pass with external networking disabled,
including all 24 installed components, seven native tool windows, managed
extension activation and tool discovery, Java/C++ wrapper builds, Java classpath
lookup and both languages’ WPILib definition lookup, retained extension
reinstallation and full uninstall preserving user profiles/projects. This run uses
the exact rebuilt acceptance image with its declared desktop dependencies. The
22-check local run binds application revision `5fc1ff1`. Both macOS architectures passed all 22 combined checks at `a3880f7`, including
consented shutdown of a running tool. Repeated Windows full-catalog runs lost
host communication before returning acceptance evidence; preserving DHCP traffic
passed a short preflight but did not resolve the long-run loss. A separate
network-enabled Windows diagnostic cannot qualify as offline release acceptance. The
diagnostic did expose a separate concrete launch failure: the manager returned a
tool PID, but its public launcher waited indefinitely for pipe handles inherited
by the detached tool. Windows process starts now explicitly restrict inherited
handles to standard handles; the NativeAOT launcher regression passes on Windows
and Linux, including a child that stays running after the launcher returns. The
offline Windows combined catalog subsequently passed; later four-target evidence
is recorded under [Established capabilities](#established-capabilities). Production trust, protected endpoint
acceptance and manual hardware acceptance remain separate.

The combined gate now also opens the real editor after removing and reinstalling
the language extension packages. Its extension host must observe each changed
extension set while preserving and activating an unrelated user extension and
reading unchanged user JSONC settings. This verifies profile refresh through the
retained manager after original media is removed; it does not substitute for an
upgrade between different editor versions. All 26 expanded checks pass locally
with network isolation using both the existing `5fc1ff1` application and the
rebuilt `17ad4b0` application, in Linux CI at `c039475`, and on macOS ARM at
`f30fd55` ([26-check run](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46789804307)).
Windows passes its corresponding 25 checks at `7e9d332`
([run](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46793180140));
the extra Linux/macOS check covers their compatibility alias. Intel macOS was
pending at that checkpoint; later combined evidence is recorded below. The long
Windows SDK/catalog gates now use a disposable
non-administrator account with an account-scoped outbound block. Native probes
verify parent/child network denial, GUI access, local IPC, user-profile separation
and complete job-tree cleanup after success and timeout while the runner remains
connected. This replaces machine-wide isolation for those long suites; the
original runner-loss cause is not yet established. The full Windows catalog now
passes, and the later `380930b` SDK matrix also passes with offline enforcement.

At the `7e9d332` checkpoint, the four-platform editor, launcher, recovery and
publishing/tooling matrices pass, as do the UI checks and both Ubuntu Desktop
versions. The complete native client matrix also passes on all four platforms
([run](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46793103545));
that older SDK matrix was superseded and is not a completed pass. The earlier Windows SDK diagnostic completed
all 44 checks with networking enabled; its report remains explicitly diagnostic
and does not establish offline acceptance. These results validate their recorded
source revisions and artifact hashes, not a production-signed release.

The beta editor gate upgrades Microsoft VS Code 1.134.0 to 1.151.1.
The following results cover the previous upgrade from 1.133.0 to 1.134.0.
Both CLI identities and native windows are checked,
along with removal of obsolete owned files, unchanged user JSONC settings,
original-media removal, cache-only reinstall and final uninstall. All 20 local
Linux native checks pass with networking disabled using the `1e7a1d8` application
and the corrected upgrade harness. The four-platform upgrade matrix now passes
all 20 lifecycle checks per target at `458d4f0`
([run 46801193135](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46801193135)). The earlier Microsoft release is an acceptance-only fixture, not a change
to the approved alpha-8 catalog.

At `458d4f0`, the client matrix and both Ubuntu Desktop versions pass
([run 46801193347](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46801193347)),
and the Windows full catalog passes 25 checks
([run 46801198960](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46801198960)).
The SDK matrix passes Linux and both macOS architectures. Windows
found a standard-user backup ACL issue. The corrected owner/group handling passes
native standard-user recovery contracts and the later `380930b` offline SDK retry.

Verified rollback is now part of the first milestone. It preserves interrupted
versions and restores actual pre-operation bytes, metadata and owned registration,
including user-modified package files. Recovery binds consent to the inspected
state and asks before shutting down affected applications. Four-platform native
core contracts and local packaged Linux Qt interruption tests pass; see the
[recovery evidence and limits](operation-recovery.md). Packaged partial-Qt recovery
now passes on all four platforms; power-loss/reboot acceptance remains separate.
Production secrets and manual hardware acceptance
are still outside the work authorized for this implementation phase.

### Production HTTPS endpoints

The production public bases are approved:

| Role | Endpoint | Backend |
| --- | --- | --- |
| Primary | [https://packages.wpilib.org/installer/](https://packages.wpilib.org/installer/) | Cloudflare R2 |
| Backup | [https://frcmaven.wpi.edu/installer/](https://frcmaven.wpi.edu/installer/) | Artifactory |

Provision matching registry, publisher and download paths beneath these bases.
**Publish identical signed artifacts to both endpoints, and automatically fall
back from R2 to Artifactory when the primary is unavailable.** Build/sign once and
replicate the same release generation, preserving logical feed identity and trust
history across hosts. Verification failures must not become availability fallback.
Endpoint roles, identical publication and automatic client fallback are settled
requirements. Storage/API mappings, trust/signing ownership, protected publication
configuration and final acceptance remain release work. Client transport fallback
is implemented and has passed 24 Linux NativeAOT HTTPS fixture checks, including
payload resume and shared rollback history; the native CI matrix now includes
these checks. Publication workflows now support an opt-in frozen generation sent
to both stores, verified public bytes before head changes, retained retry artifacts
and recovery from partial publication without signing again. Local TUF/storage
contracts pass. Production configuration, final-code cross-platform and real
endpoint acceptance remain open. See the [deployment contract](../deployment/ci-signing.md#identical-publication-and-automatic-fallback).

### Platform signing and existing release infrastructure

**Windows Authenticode signing is deferred beyond this first milestone** because
no Windows signing setup has been established. It is not a first-release closure
gate. Windows still requires authenticated metadata, package/client hashes and
normal download/launch acceptance; existing upstream signatures remain intact.

**macOS signing/notarization remains required**, using the same GitHub Actions
`APPLE_*` secrets and Developer ID/notarytool credential flow as
WPILibInstaller-Avalonia. Identity/certificate and notarization inputs will be
provided through those secrets. The existing installer's release job already
uploads the same build outputs to Artifactory and Cloudflare R2; adapt that
established publication and credential setup for this repository's signed metadata,
replication and automatic fallback requirements. The [deployment guide](../deployment/ci-signing.md#platform-signing-policy)
records the exact secret names and [existing upload workflow](../deployment/ci-signing.md#existing-release-infrastructure-reference).
The protected macOS manager workflow and inside-out signing/stapling build path
are implemented, including recovery-safe retention of bundle seals and tickets.
Ordinary macOS CI exercises that layout with ad-hoc signing. Final native CI and
real Developer ID/notarization/quarantine acceptance remain open; local contract
tests do not establish those outcomes.

Authenticated manager publication now uses a separate TUF authority and the same
frozen-generation replication contract. A local test at `5fc1ff1` published the
exact manager that passed all 22 combined Linux native checks, verified identical
bytes in two disposable stores, and renewed metadata without changing that
release. This establishes the build/acceptance/publication binding with fixture
keys, not production endpoint or client self-update acceptance. See the
[manager delivery contract](../deployment/manager-delivery.md).
The client-side update review, authenticated staging, restart handoff and journaled
replacement are now implemented. Managed interruption/recovery and process-wait
checks pass, along with 14 network-isolated Linux NativeAOT replacement/restart
checks at `64742d6`, `df4aa53` and `5f09915`. The latter builds embed 24 original NuGet notice
files for 20 resolved inputs. Source-pinned license supplements now cover eight
of those inputs. The inventory still explicitly excludes complete native
transitive attribution, SDK packs and source/relinking obligations. The native CI
matrix includes manager replacement checks on all four targets. An initial Linux
CI run exposed a detached-GUI report timing race in the harness, now corrected
and passed locally. Windows passed all 14 checks at `114ed03`, and macOS ARM passed
all 14 at `b70a8b0`. The corrected harness and native manager replacement suite now
pass on all four targets at `7e9d332`. Production-signed replacement and live
deployment acceptance remain separate.

## Established capabilities

Recent automated evidence supplements the historical checkpoints above:

| Area | Completed evidence | Remaining boundary |
| --- | --- | --- |
| Full 24-component catalog | Linux and both macOS architectures at `885a69f` ([run](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46811891866)); Windows at `380930b` ([run](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46816222455)). Every passing report records verified offline operation and application/bundle hashes. | These are disposable-trust artifacts; subsequent changes still need relevant final-code validation. |
| Native manager and Qt interruption recovery | All four targets at `9bd7c9c`, including actual partial-Qt rollback, authenticated replacement/restart, HTTPS fallback, offline/online maintenance and both Ubuntu Desktop fixture suites ([run](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46833074248)). See [recovery limits](operation-recovery.md). | Reboot, storage faults and power loss are not established by process termination. Production macOS signing remains separate from the accepted ad-hoc bundle layout. |
| Editor version upgrade and retained maintenance | All four targets at `078159a` ([run](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46832232399)). New profiles use VS Code's current `extensions.autoUpdate: "off"` value; existing JSONC and unrelated extensions are preserved. | Exact production-signed artifacts and manual desktop acceptance remain separate. |
| Source input collection and delivery | [Four verified kits](self-contained-runtime.md#source-review-handoff) for `3855cda` cover 19 resolved packages per target, NativeAOT runtime notices, Qt recipes and sources, and all 31 Linux source packages. Modified managers ran on all four targets. The [source-built workers](manager-worker-validation.json) passed 277 native offline checks across four fixture managers and all four kit hashes matched clean CI. Coordinated tags require source-built workers. | Repeat local relinking against the final applications and verify public delivery on both replicas. |

The full-catalog reports contain 27 Linux, 26 macOS and 25 Windows checks. The
counts differ because of platform-specific alias and process checks. The failed
Windows job in the earlier combined run is not counted as a pass; the later
Windows report supplies that platform's evidence. The expanded SDK matrix now
passes on all four targets at `380930b`
([run](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46816220363)).

The expanded real-dashboard Desktop gate passes all 32 named checks on both
Ubuntu 24.04 and 26.04 at `078159a`
([run](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46832232657)).
It verifies administrator policy activation/reload, unchanged global restrictions,
visible AdvantageScope windows and namespace/seccomp-isolated children, followed
by retained maintenance. Interactive polkit authorization remains manual acceptance.
The earlier `821f0c2` workflow failed only because the host validator expected the
old 28-check count; it is not counted as a passing workflow.

The real-dashboard release matrix also passes on all four targets at `078159a`
([run](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46832232544)).
The refreshed SDK matrix at that checkpoint also passes on all four targets
([run](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46832232619)).
All required automated runs for that implementation checkpoint completed;
they do not validate the later local changes below or close the release gates.

- One GUI/CLI application, with retained private worker and verified caches for maintenance after original downloads are removed.
- Fresh online/offline installation, package-level updates, dynamic authenticated publisher registries, and independent publisher repositories.
- Exact and bounded dependency constraints shared by publisher selection and native planning, including rejection of incompatible partial upgrades.
- Native TUF verification with authenticated cache fallback, rollback checks, and root catch-up beyond 1,024 rotations. Offline archival authority is independent and permits matching bundles indefinitely.
- Latest-compatible per-platform offline bundles and browser pages, with last-success preservation on assembly/publication failure.
- R2/S3 conditional publication and Artifactory staging/promotion with serialized publisher index updates.
- Cross-platform native fixture and real dashboard installation checks; clean Ubuntu Desktop graphics/worker isolation and headless Linux acceptance. The [runtime policy](self-contained-runtime.md) and [client acceptance guide](client.md) distinguish exact coverage and limitations.

### Latest local development checkpoint

At the 2026-12-03 checkpoint, these follow-ups were committed locally. Their focused
checks and native Linux acceptance do not establish final-code Windows/macOS or
production acceptance:

| Revision | Change | Local evidence |
| --- | --- | --- |
| `3a9ee37` | Download progress uses signed archive sizes, deduplicates shared objects and accounts for cached/resumed data. | Focused progress contracts, rendered UI and native Linux checks. |
| `bd22d15` | Linux Wayland application ID and X11 window class match the owned branded desktop entry, including portable startup. | Native X11 icon pixels, Wayland application ID and desktop-entry resolution. |
| `a1ad8a7` | Maintenance uses installed-inventory Java/C++/Tools multi-selection, partial states and Advanced selection. | Focused contracts, seven populated installation states, all eight combinations, minimum-size screenshots and network-disabled retained Linux maintenance through removal/uninstall. |

Earlier follow-ups place bulk staging beside the destination, reuse the verified
bundle snapshot during journal staging, preserve an existing compatible Linux
parent-directory link, allow reviewed direct VS Code downloads with a bundle, and
give Qt flat component-tree locations so dotted IDs cannot expand the reviewed
selection implicitly. These are current behavior, not new release-scope decisions.
The most recent SDK run's Intel macOS job was canceled by the user; it is not a
passing all-platform checkpoint. Revalidate the relevant final code before release.

The 2026-12-04 release-workflow addition preserves upstream Maven/VSIX publishing,
assembles complete feeds from pinned producer inputs, builds development offline
media on main merges, and permits package publication only on tag refs. Elastic
and AdvantageScope have separate manual preparation/publication workflows with
distinct publisher environments. Both exact real Linux handoffs passed native
network-isolated fresh/profile/baseline/upgrade/no-downgrade acceptance. Focused
input/composition/publication contracts and workflow lint also passed (the linter
does not yet recognize GitHub's existing `concurrency.queue` field).

These workflows remain local and have not run on Windows/macOS CI. The checked-in
beta 1 producer manifest now supplies the direct inputs; main no longer falls
back to the historical installer. Linux retains real JDK license links with
versioned dependency updates, and the guide is a separately versioned current
snapshot. Read the Docs snapshot retention remains necessary for durable
cold-cache builds because its source URLs are mutable. Production
configuration, keys, identical live-endpoint publication and authority activation
remain open. See [coordinated releases](../deployment/coordinated-releases.md).

The earlier alpha-8 direct-producer checkpoint `435db55` passed 55 focused recipe/composition
contracts and workflow lint. All 32 SDK/C++/training/tool/documentation/extension
payload checks (eight families on four targets) matched their reviewed normalized
inventories on the Linux packaging host. The rebuilt Linux debugger matched all
three locked output files. The complete producer bundle and matching NativeAOT
manager passed all 27 network-isolated Linux full-catalog checks: fixed roots,
24 owned payloads, seven tools and editor, approved running-tool shutdown,
generated offline Java/C++ builds, language services, retained extension
maintenance without original media, and uninstall preserving user data. Local
evidence is under `build/alpha8-producer/evidence/native-report.json`. Payload
comparisons do not establish Windows/macOS native acceptance; that CI remains
pending, and these commits have not been pushed.

## Release gates

The 2026-12-04 metadata-request checkpoint `eab4540` passed the focused catalog
transport contracts, populated normal/minimum-size UI review, 74 native Linux
HTTPS online checks and 22 external-archive checks. The six-repository fixture
measured 12 requests for an unchanged warm refresh and zero additional requests
for GUI review. Apply still refreshed trust and rejected invalid signed metadata;
expired cached previews failed, and online GUI upgrades still downloaded missing
upstream archives. Evidence is under `build/metadata-requests/` in
`native-final-report.json` and `sidecars-final-report.json`. This projects to about
20 freshness requests before Apply and roughly 190 total requests for the current
default Linux wizard install, excluding retries, redirects and new root rotations.
Windows/macOS native validation remains pending; these commits remain local.

All unchecked gates below remain required before calling an installer production-ready. A successful fixture build is necessary evidence, not release approval.

- [ ] **Package catalog:** all 24 components have locked beta 1 recipes and four-target combined acceptance, with generated SDK upgrade coverage and separate editor-version upgrades. Final-code validation and exact release-artifact acceptance remain required. RobotPy runtime/workloads remain excluded; existing Python API docs are included.
- [ ] **Installation behavior:** fixed roots, legacy same-root refusal, tool/editor launch actions, reviewed process shutdown, retained maintenance and verified partial-Qt rollback are implemented. Complete storage-fault, reboot/replacement and power-loss acceptance; do not equate process-termination tests with those outcomes.
- [ ] **Client UX:** the guided multiple-workload wizard, advanced selection, review/progress/retry, network settings, cache maintenance and administrator-authenticated AppArmor review are implemented. Complete the manual keyboard/screen-reader journeys, interactive polkit authorization and remaining OS preference checks in the [UX checklist](client-ux-acceptance.md). Preserve the automated native and minimum-size evidence for the exact release build.
- [ ] **Trust and deployment:** provision the approved R2/Artifactory paths, production registry/publisher roots and allowlists, key custody/thresholds, protected environments and least-privilege secrets. Validate live identical publication, renewal and availability fallback; fixture trust must never enter a production bootstrap.
- [ ] **Client delivery:** protected macOS signing/notarization and authenticated manager update/replacement/recovery are implemented. Complete Developer ID/notarization/quarantine acceptance, local relinking of final applications and production source delivery. Windows Authenticode remains explicitly deferred. The BOM and collected source archive currently declare incomplete coverage.
- [ ] **Acceptance matrix:** run pristine supported Windows/macOS installations, macOS 14, representative Intel/AMD/NVIDIA Linux GPUs, physical international keyboards, filesystem/USB behavior and interruption scenarios. Linux/Windows ARM remain outside enabled release targets. Virtual graphics do not establish physical-GPU coverage.
- [ ] **Integrations and operations:** editor/tool discovery and launch are implemented. Confirm diagnostics/support procedures, retention/revocation communication, production renewal and offline-bundle freshness monitoring, and response ownership.
- [ ] **Release governance:** configure required status checks for current workflow names, release owners and rollback authority. Bind approval to the exact client hashes, platform-signing status, package set, trust roots and acceptance reports. Preserve publication gates for the exact candidate and upgrade baseline.

## Remaining release sequence

1. Provision production trust, reviewed R2/Artifactory storage mappings, protected environments and the macOS signing secrets. Build the production artifacts, bind acceptance to their exact hashes and validate Developer ID, notarization and quarantine behavior.
2. Follow the [source review handoff](self-contained-runtime.md#licensing-and-relinking) for each application and source kit. Record local rebuild results, verify identical authenticated downloads on both replicas and validate renewal and fallback.
3. Complete the remaining manual desktop, accessibility, interactive polkit, physical hardware, filesystem/USB, storage-fault, power-loss and reboot acceptance. Keep those outcomes separate from automated process-termination and VM evidence.
4. Record release owners, required status checks, operational monitoring and exact-artifact approval. Preserve the explicit Windows Authenticode deferral and the recorded automated evidence; subsequent relevant code changes require corresponding validation.

Development instructions are in [CONTRIBUTING.md](../CONTRIBUTING.md).

The manager's **Help and setup** menu links to documentation, known issues,
release notes and SystemCore beta information. Installed user-guide documentation
also appears under **Open a tool** and in OS shortcuts. On macOS, **Show VS Code in
Finder** reveals the installed application for adding it to the Dock. On Windows,
**Create shared shortcuts (administrator)** requests UAC authorization and creates
owned Start menu and desktop shortcuts for all users. These actions use committed
inventory and do not require the original bundle.

Editor defaults and managed extension discovery are prepared after installation
as well as before launch. A user-edited Gradle cache or invalid settings file
produces an integration warning without preventing unrelated shortcuts from
being created. Linux editor branding requires the rebuilt editor package;
existing bundles preserve their signed, original Microsoft metadata.

Offline Maven artifact indexes are regenerated after package changes and recovery,
with a standalone CLI refresh for externally installed artifacts. Native fixture
acceptance covers lifecycle updates, and SDK acceptance checks dynamic versions,
ranges and timestamped snapshots with fresh offline Gradle homes. Generated indexes
have retryable ownership receipts; foreign metadata needs explicit backed-up
replacement. This does not generate publisher snapshot/plugin maps or supply
missing dependencies. Final-code platform validation remains a release gate.

The 2026-12-04 local Maven checkpoint passed focused generation/ownership/fault
contracts, 19 Python SDK tooling tests, Linux NativeAOT build, 57 network-disabled
manager lifecycle checks, and real Gradle resolution using fresh offline caches.
The native probe also verified explicit backup/replacement of edited metadata.
Focused packaged recovery passed install completion and partial-Qt-update rollback,
including matching version indexes after a POM mutation was interrupted. Populated
managed wizard screenshots were checked at normal and minimum sizes. This checkpoint
has not been pushed or run through Windows/macOS CI.

The shared-Maven follow-up uses signed package inventories as artifact claims across
publishers. Matching files coexist without ownership errors; upgrades/removals retain
other consumers' files, and conflicting bytes remain blocked. Transaction completion
reconciles Qt extraction undo against those claims using verified recovery snapshots.
On 2026-12-04, local validation passed the focused claim contracts, recovery contracts,
30 Python tests (one optional test skipped), Linux NativeAOT build, and all 60
network-disabled native lifecycle checks. Three packaged recovery scenarios passed:
install completion, rollback after shared-file reconciliation, and rollback after a
partial Qt update that changed the shared dependency. The network-disabled Gradle
probe also compiled/executed a vendor library with WPILib and loaded a vendor plugin
beside GradleRIO, verifying marker/transitive resolution and a single shared Gson
artifact on the plugin classpath. These local commits have not been pushed; the
Windows/macOS final-code matrix remains pending.

## RobotPy qualification

The [expanded development release](robotpy-workload.md) has separate manifest
and composition inputs. Keep the existing three-workload release as the
production default until the following checks are complete.

- [ ] Accept the signed Python-only and mixed installations on all four targets,
  including Ubuntu 26.04, with clean profiles, offline simulation, editor
  debugging and retained maintenance.
- [ ] Complete the redistribution review for CPython, native libraries, wheels
  and VSIX packages and confirm the shipping artifact hashes.
- [ ] Deploy to a clean supported Systemcore on an isolated robot network,
  verify restart and deploy a second revision. Record the host and image.
- [ ] Review the expanded publisher revisions and registry profiles before
  switching the production manifest and bootstrap.
