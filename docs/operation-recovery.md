# Interrupted-operation recovery

Status: reviewed rollback now restores verified pre-operation files, metadata and
owned Windows registration after partial Qt mutation. It preserves interrupted
versions before restoration and retires the journal to a sibling
`.operation.recovered-<id>` archive. Untouched preparation can still be cleared,
and proven Qt completion can finish bookkeeping. Power-loss acceptance remains
release work.

Proof version 9 includes the Qt installation log in the preimage. The private Qt
workspace lives inside the operation journal, so an abrupt stop preserves it with
the recovery archive without blocking a later operation. Earlier development
journal versions remain preserved and unsupported; existing committed installation
state remains compatible.

Recovery binds the current files, registration and affected running applications
to an explicit review. It checks free space, obtains separate shutdown consent,
preserves the interrupted state, restores and verifies the original state, and only
then clears the active journal. A crash during restoration can be reviewed again;
each attempt retains its interrupted versions. Changed reviews, damaged originals,
foreign registrations and unsafe filesystem objects fail closed. Unrelated user
files survive rollback and a later fresh installation; installer-state and payload
collisions remain rejected.

The focused NativeAOT recovery matrix at `6f06566` passed on all four targets,
including Windows standard-user copy/restore and interrupted restoration contracts
([run 46808175671](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46808175671)).
This establishes the native restoration primitives and journal contracts. Local
Linux packaged acceptance at `558d61e` also passes all 14 scenarios across the
boundary and focused partial-mutation runs. The fault injector now terminates only
its directly owned Qt process, avoiding a tree-enumeration race with tiny fixture
updates; it rejects an already-finished worker. All four partial operations restore
the verified prior state, preserve user files and complete retained maintenance.
The tested application SHA-256 is
`1efe2afdb27a6cf452342dc7603f7e7a098a2b0ca8a030d17f6299e5cfeb758a`.
Normal/minimum recovery dialogs were inspected. Thirteen additional network-disabled
Ubuntu 24.04 lifecycle checks pass, including actual low-space preflight rejection
and private worker isolation. Packaged recovery now passes on Linux and both
macOS architectures at `380930b`
([native run](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46816220343)),
and on Windows at `b0967c1`
([Windows retry](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46820363827)).
The Windows retry fixes the test observer's transient file-open denial while Qt
removes a file; an unreadable file does not count as mutation evidence. Each
partial-mutation scenario still requires observed changed bytes or removal,
nonzero termination of the owned Qt worker, verified restoration and successful
retained maintenance. These runs establish process-termination recovery, not
reboot, storage-fault or power-loss acceptance.
The expanded Windows non-administrator probe at `db65edb` also passes
([run 46812615744](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46812615744)):
15 file, 16 registry and four directory checks, plus snapshot and journal rollback
contracts. Filesystem symlink creation stays in the full privileged probe, which
also passes. The controller report proves the test account was not elevated.

The failure boundary, coordinator constraints and local recovery contract below
describe current behavior. Sections labeled as checkpoint evidence or groundwork
retain historical results; their limitations apply to those recorded revisions.

## Current failure boundary

A mixed install and upgrade has one approval, one pre-operation snapshot and one completion receipt. The journal records the IDs that change and, when different, the full selection reviewed by the user. Recovery reconstructs the fingerprint including unchanged dependencies and verifies the mutation set. An interruption between Qt commands requires rollback to the original inventory. The intermediate inventory never authorizes finishing. Run `tools/check_operation_recovery.py` with `--scenario install-between-qt-operations` to exercise this boundary with the development fault driver, then the packaged recovery and retained manager.

The manager holds its installation lock while invoking Qt. It checks the resulting
inventory, retains maintenance assets, and then atomically writes manager state.
If the coordinator exits between those steps, Qt and manager state can disagree.
A sibling operation journal now preserves the approved state and maintenance assets.
The client blocks normal operations while that record is active and offers a local
recovery review; it does not infer successful completion from matching versions.

The installation lease is now passed to Qt as its noninteractive standard-input
handle using the pinned [.NET process API](https://github.com/dotnet/runtime/blob/v11.0.0/src/libraries/System.Diagnostics.Process/src/System/Diagnostics/ProcessStartInfo.cs).
The manager retains its own handle until Qt exits. An abrupt manager exit leaves the same open file owned by Qt, excluding
another manager until the worker exits. No PID is used as lock ownership evidence,
and the manager's standard input is not changed. On Unix, explicitly disposing
the manager's FileStream unlocks the shared open file description, so the normal
path must continue waiting for Qt before releasing that stream.

Subprocess contracts on all four native targets cover normal completion, abrupt parent exit,
concurrent acquisition, startup failure and preserving parent input. A separate
check uses the actual pinned Qt engine, pauses it at a controlled loopback
repository, terminates the parent, and verifies exclusion until Qt exits. This
checks ownership during repository loading; it does not establish recovery from
interrupted extraction/removal. The four-platform native workflow includes both
checks and the normal packaged installation/maintenance suites. The current
coordinator checkpoint below includes these ownership checks. The worker ownership
fault check uses the managed core with the actual Qt engine; the lifecycle suites
use the packaged NativeAOT application.

Package versions alone cannot prove that Qt finished. Qt IFW 4.11.0 and 4.11.1 write component
inventory during installation and commits maintenance-tool data separately; its
normal exception path can undo operations in the current session. That is not a
power-loss recovery guarantee. See the pinned [Qt implementation](https://github.com/qtproject/installer-framework/blob/4.11.1/src/libs/installer/packagemanagercore_p.cpp)
and [rollback API](https://doc.qt.io/qtinstallerframework/qinstaller-packagemanagercore.html#rollBackInstallation).

## Execution boundary and journal contract

GUI and CLI install, update, package removal and uninstall now run in a private
coordinator process using the same shipped application and core code. The
coordinator owns the installation lock, Qt child, retained maintenance assets and
final state commit. Losing the front end before the apply acknowledgment cancels
preparation; after acknowledgment, the coordinator continues through inventory
verification and state persistence. This adds no public executable or installed
runtime. Verification, planning and cache cleanup still run in the front end.
Coordinator termination can still interrupt bookkeeping. The journal and explicit
recovery review described below handle verified preparation and completion records.
A partial Qt mutation can use the reviewed rollback described above when the
original snapshot and ownership evidence verify; ambiguous or damaged evidence
remains blocked.

Before mutation, persist a bounded operation record and stage the information
needed to finish bookkeeping. Bind it to the installation, bootstrap scope, exact
approved plan, before/after inventories and package records, authenticated source
identities, and retained application/worker versions. Reserve space for this state
before starting Qt. Keep the original offline registry identity across an online
update. Journal writes must survive process exit, and corrupt/truncated records
must fail closed.

The operation record is local bookkeeping, not a new package-signing authority.
It must not authorize arbitrary paths, changed package bytes, rollback of TUF
history, expired online metadata, or an unreviewed newer plan. Recovery that needs
another package mutation requires authenticated inputs and a new explicit review.
Finalizing an already completed operation must not fetch newer packages.

## Coordinator implementation constraints

Launch the coordinator through the retained/public application so it owns a fresh
private extraction. Starting it directly from the GUI's extracted directory would
let the GUI's launcher delete libraries/resources that the coordinator still
needs. The launcher must wait for its coordinator child before removing that
extraction. This preserves single-application delivery and avoids trusting an
unverified persistent executable cache.

Use a bounded, versioned, current-user IPC channel for the operation request,
progress, result and cancellation. Do not put proxy passwords in arguments,
journals or log frames. Preserve lazy network initialization: reading credentials,
settings or a missing additional CA file merely to launch an offline operation
would regress retained offline maintenance. A configured in-memory session must
be transferred without silently replacing it with different on-disk settings.

Make the apply handoff explicit. During preparation, disconnection or cancellation
must stop before mutation. Before Qt starts, the coordinator requests permission
to cross the apply boundary; the front end atomically checks cancellation, disables
further cancellation, and acknowledges the already reviewed operation. An absent
acknowledgment must not start Qt. Once acknowledged, front-end loss must not stop
Qt, inventory verification or state persistence. Acknowledgment conveys the user's
existing consent; the coordinator still verifies the approved plan and licenses.
It cannot accept a replacement plan merely because the channel is authenticated.

Treat output delivery separately from operation success. A closed reader, failed
progress callback or full logging channel must not stop draining Qt's pipes or
release the installation lease before Qt exits. Keep progress queues bounded;
diagnostics may be truncated with an explicit notice, but result/journal writes
must not silently disappear. The launcher now drains child output after a
destination write failure and reports output-delivery failure after the child exits. This prevents a full redirected
log file from stalling the child. It returns a nonzero delivery status without
claiming that package mutation failed. The coordinator has a separate bounded protocol described below. Independent
result persistence remains required; launcher output is not durable completion evidence.

A local diagnostic using the previous launcher completed 4 MiB with both a normal
reader and a closed reader. Redirecting to Linux `/dev/full` reproduced a stall:
the child could not complete its output and exited only when the test deadline
terminated it. Do not generalize the closed-reader success to every output error.
A packaged Linux offline install with a full log destination also completes,
verifies its payload, retains the updated manager and successfully uninstalls
through that retained manager with networking disabled (application SHA-256
`26e8e8b657d6612fc9d96d81371d7dbea4f0227bd626cf5d4873654694e1fa84`).
The [focused launcher matrix](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46353002091)
passes on Windows, Linux and both macOS architectures at `1708d74`: six checks per
target, plus two real full-device checks on Linux. It uses the production NativeAOT
launcher with a synthetic child. It is separate from the full client matrix for
the preceding worker-lease checkpoint.

The private coordinator and apply handshake are implemented. The public launcher
starts a detached copy with a fresh extraction; its inherited input carries only a
random pipe name and one-time 256-bit secret. A current-user asynchronous named
pipe must return that secret before receiving the operation or session credentials.
The request also binds the compiled trust bootstrap. Unix endpoints use a short
absolute `/tmp/wpilib-op-<random>` path, avoiding the domain-socket path limit under
macOS's long per-user temporary directories without changing other staging paths.
The pinned [.NET implementation](https://github.com/dotnet/runtime/blob/v11.0.0/src/libraries/System.IO.Pipes/src/System/IO/Pipes/PipeStream.Unix.cs)
supports absolute socket paths for this purpose. This protects the handoff
within the current user's session; it is not a boundary against a compromised user
account. No listening TCP port, persistent service or executable cache is added.

Length-prefixed JSON frames bound requests to 2 MiB, control messages to 1 KiB and
responses to twice the 64 MiB installed-state limit. A 64-message output queue,
8 KiB log messages, explicit truncation notices and a 15-second write deadline
prevent a stalled display from blocking an acknowledged operation. Critical apply
messages require a frontend acknowledgment; dropped logs cannot authorize Qt.
Errors retain allowlisted exception categories for existing retry/TLS guidance.

Network handoff is memory-only. It preserves a configured session's public CA
certificates and proxy credentials, removes proxy-password variables from the
coordinator environment and does not log the handoff. An uninitialized session
remains lazy, so invalid or missing online settings do not block offline work.

Core contracts exercise framing, peer proof, cancellation, disconnection on both
sides of apply acknowledgment, failed callbacks, slow readers and network handoff.
Subprocess tests terminate their actual frontend child before and after apply,
checking cancellation or lease ownership and completion respectively. Their
operation delegate is synthetic; they do not establish recovery from interrupted
Qt extraction. The managed GUI install/upgrade/uninstall checks pass locally. The packaged Linux
checkpoint passes 45 offline, 69 online and 11 school TLS-inspection checks,
including retained maintenance, offline-to-online upgrades and authenticated proxy
credential isolation (application SHA-256
`953208f9a772fe2fbe18508ae45b90a1a25111c0c8da630814283b1144797542`).
The subsequent request-validation and Unix endpoint fixes pass focused contracts
and a new packaged Linux check with networking disabled. That executable rejects
`--operation` on a mutating command before creating the installation, completes an
install with stderr directed to `/dev/full`, verifies the installed payload and
uninstalls through its retained manager (application SHA-256
`e2813426ca8bae8c32b8cd4070d940390196fc7848ce1374e3005176e21821da`).
Native acceptance of the coordinator checkpoint passes on all four targets:

| Target | Source revision | Passing CI evidence |
| --- | --- | --- |
| Linux x64 | `c862a5f` | [Native Linux job](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46358988257/job/141649702130) |
| Windows x64 | `d965c80` | [Windows run](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46360420576) |
| macOS ARM64 | `d965c80` | [macOS ARM run](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46360330520) |
| macOS Intel | `d965c80` | [macOS Intel run](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46360334009) |

Each target passes the core contracts, three actual Qt ownership checks, 45 offline,
69 online, 11 school TLS-inspection, 18/12 offline/online sidecar and 39 trust checks.
The online suite includes same-window retry through 1,030 root rotations. The
application hashes agree across each target's lifecycle reports. `d965c80` changes
the macOS test isolation and documentation; application code is unchanged from
`c862a5f`. The Linux job completed successfully before the remaining superseded
jobs in its containing run were canceled.

macOS offline acceptance now permits only coordinator Unix socket paths while
denying IP networking. A preflight and each isolated worker verify permitted
IPC and denied IPv4/IPv6 TCP/UDP operations. The first packaged macOS attempt
exposed the old harness's blanket denial of Unix sockets; it did not establish a
package failure. This policy is test tooling, not part of the shipped application.
The journal and recovery review now extend this coordinator checkpoint. Preserve
the existing cancellation, retry, network privacy and retained-maintenance checks
while adding acceptance for interrupted extraction and rollback.

## Implemented local recovery

The coordinator prepares `.INSTALLATION.operation` beside the installation while
holding its lease. It stages bounded before/after manager state, the public
application, macOS bundle information and any offline bundle being retained.
The immutable intent binds the bootstrap scope, exact approved plan, selection,
authenticated package/source records, fingerprints of the actual previous files,
and a digest-bound manifest of pre-operation backups including user modifications.
The intent stores no proxy credentials or executable commands. Backup entries use
relative installation paths; only fixed, derived destinations can be written during
recovery.

A separate start record precedes Qt invocation. After Qt exits successfully and
maintenance data normalization finishes, the coordinator verifies the complete
inventory and selected payload bytes, then saves a completion receipt binding the
actual affected files and Qt maintenance tree. Package versions alone never
produce that receipt. A missing completion receipt cannot authorize finishing the
installation. A valid start record may instead authorize clearing the operation
only when the complete saved preimage still matches. Corrupt, changed or mismatched
evidence disables recovery and preserves the operation record. Checksums detect corruption; the
journal is local bookkeeping under the current user, not a new trust authority or
a defense against compromise of that user account.

The current proof also binds `.wpilib-engine.ini`, optional `network.xml`, and
all entries beneath `installerResources`, including empty directories. These join
the executable/app bundle, component inventory and Qt data files. Saved settings
and component resources affect later maintenance; matching payload versions alone
cannot stand in for them. Private maintenance paths must not contain links or
reparse points. Completion additionally requires nonempty inventory, configuration
and data files, and a maintenance executable with executable permissions on Unix,
even after the final package is removed. A nonempty inventory file may describe an
empty package list.
Optional network settings may be absent, but creating them later changes the proof.
Diagnostic `InstallationLog.txt` is not completion evidence.

New intents use `proof_version: 10`, requiring shared Maven artifact reconciliation
before completion, in addition to rollback evidence and the Qt installation log preimage. The proof binds Windows registration preimages,
completion state, resumable public entry publication, directory/link metadata and
the installation root in the backup manifest. A pending journal with an earlier proof version remains
blocked and is preserved for repair; it is never silently upgraded by hashing its
current files. This changes pending-operation evidence only, not installed-state,
package, cache or repository formats. Focused contracts reject incomplete workers,
changed settings/resources, added or deleted resource entries, links, and obsolete
proofs. The native lifecycle harness also edits actual Qt settings, resources and
data after interruption and requires recovery to reject every changed state before
allowing recovery of the restored fixture. Earlier proof checkpoints are recorded
below; current native recovery coverage is summarized at the top of this document.

`--command recovery-status --root PATH` inspects without changing the installation.
It reports `pending`, `phase`, `action`, `can_recover`, explanatory `message`, and a
`plan_id` when the record is readable. The GUI **Recover interrupted operation…**
action presents the installation, operation and consequences. An explicit review
classifies the available action:

- `discard`: the original state, affected files and metadata, Qt data, Windows
  registration and maintenance destinations still match. A missing start record
  gives phase `prepared`; a valid start record without a completion receipt gives
  phase `original-intact`. Clear only manager-owned bookkeeping.
- `finish`: a valid completion receipt exists and files still match. Copy staged
  maintenance assets and commit the approved state, preserving the offline registry
  identity. Already committed destinations are accepted for idempotent retry.
- `rollback`: verified pre-operation backups and ownership evidence permit repair
  after partial Qt mutation. Review space and affected applications, preserve the
  interrupted state, restore and verify original files/metadata/registration, then
  retire the journal. A stopped restoration requires another review before retry.
- `none`: preserve the installation and evidence; normal mutation remains blocked.

CLI application requires the exact reviewed identity and separate consent:
`--command recover --root PATH --expected-plan PLAN_ID --confirm-recovery`.
Recovery uses the same private coordinator and installation lease. It performs no
network fetch and cannot substitute newer packages or overwrite an externally
changed maintenance destination. The original download can be removed once its
needed bytes have been staged. A launchable matching application is still needed
if a fresh installation was interrupted before its public manager was retained.

Journal and staged-state writes flush file contents before atomic name changes.
Unix name changes include parent-directory `fsync`; macOS file barriers also use
`F_FULLFSYNC`; Windows moves request `MOVEFILE_WRITE_THROUGH`. See the
[Linux fsync contract](https://man7.org/linux/man-pages/man2/fsync.2.html),
[Apple fsync/F_FULLFSYNC contract](https://developer.apple.com/library/archive/documentation/System/Conceptual/ManPages_iPhoneOS/man2/fsync.2.html),
and [Windows move contract](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-movefileexw).
These are implementation barriers, not completed power-loss qualification. Qt's
payload writes and filesystem/device behavior still need reboot and storage-fault
acceptance before claiming end-to-end crash durability. Interrupted unpublished
staging and interrupted retired-record cleanup may leave inert sibling directories;
the client does not recursively delete unknown files.

Local Linux checks pass with the actual Qt engine and signed fixture packages:
termination after preparation, after the start record, after install completion,
during application persistence, after upgrade/removal completion and after uninstall
state persistence. Recovery rejects missing/stale consent, verifies payloads, and
supports subsequent retained offline maintenance after original test downloads are
deleted. The fault injector is development-only managed code; recovery uses the
packaged NativeAOT application. Core contracts additionally reject changed payloads,
maintenance files, staged state, trust scope and unsupported destinations.
The native recovery review passes minimum-size and keyboard traversal checks.
`tools/check_operation_recovery.py` runs these scenarios in the existing native
matrix. Linux, Windows and both macOS targets pass the checkpoint. The local packaged GUI also applies
both supported recovery actions with explicit consent; blocked and expanded-text
reviews remain readable at the minimum size.

The first Linux run completed its lifecycle checks but its headless dependency
audit incorrectly relied on loader lines passing through the coordinator's bounded
progress queue. Its logs explicitly report omitted messages. The corrected harness
captures `LD_DEBUG_OUTPUT` files directly, retaining the same private-library and
no-graphics assertions. It passes 13 checks each in unmodified Ubuntu 22.04, 24.04,
26.04 and Debian 12 containers, locally and in the Linux rerun. Application code is
unchanged by this harness correction.

Windows client CI now uses the existing SDK/editor default-deny helper. It permits
only runner control processes, narrowly scoped Azure guest-agent traffic and OS DNS;
installer/coordinator/Qt processes remain denied. Real Windows preflight tests
check new child connection denial, restoration after errors and watchdog expiry.
The client test deadline precedes the independent firewall-restoration watchdog;
watchdog recovery invalidates acceptance. Local non-CI isolation is unchanged.


## Native checkpoint evidence

The initial recovery checkpoint's application changes are at `ea13fe5`; its
subsequent fixes changed acceptance tooling. The stronger maintenance-state proof
has a separate checkpoint below.
The two macOS jobs completed successfully before the containing run's superseded
Windows job was canceled. The original Linux job exposed the loader-evidence
harness problem described above; its targeted rerun passes.

| Target | Checked revision | Evidence |
| --- | --- | --- |
| Linux x64 | `48e2c80` | [Successful Linux run](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46369284092) |
| macOS ARM64 | `ea13fe5` | [Successful ARM job](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46367473512/job/141676558552) |
| macOS Intel | `ea13fe5` | [Successful Intel job](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46367473512/job/141676558438) |
| Windows x64 | `3d097ad` | [Successful Windows run](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46370086921) |

Each target passes seven interruption/recovery scenarios, 45 normal offline checks,
69 online checks, eleven school-inspection checks, 18/12 offline/online sidecar
checks and 39 trust checks, alongside the existing core and worker-ownership
contracts. The recovery review is captured at normal/minimum sizes and checked for
keyboard traversal and non-mutating dismissal. Downloaded reports agree on the
application hash within each target. This establishes the bounded process-death
recovery above, not the remaining full interruption matrix below.

### Maintenance-state proof checkpoint

The [complete client matrix](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46375047679)
passes at `7c4932e` on Windows x64, Linux x64, macOS ARM64 and macOS Intel.
Each target passes the seven actual-Qt interruption scenarios plus four additional
rejections after changing saved Qt configuration, network settings, component
resources and maintenance data. Restoring the test bytes permits recovery and
subsequent retained maintenance. Core contracts additionally reject missing
required files, changed resource membership, links, nonexecutable workers and
older proof formats.

Downloaded reports confirm all 45 offline, 69 online, eleven school TLS-inspection,
18/12 sidecar and 39 trust checks pass, with a consistent application hash across
each target's lifecycle reports. Linux also passes 13 headless checks each on Ubuntu
22.04, 24.04, 26.04 and Debian 12. Local focused/full core contracts and packaged
Linux recovery pass before this CI checkpoint. SDK/editor packaging and clean
Desktop suites were not rerun for this proof-only change. School TLS coverage uses
the controlled inspection fixture, not a school appliance. This checkpoint does
not establish partial-mutation repair, signed macOS xattr verification or power-loss
recovery.

### Signed macOS payload metadata

The C# client validates publisher-declared `xattrs` before accepting a package plan
and includes their sizes and allocation overhead in disk-space estimates. Only
regular files may declare supported macOS metadata; nonempty declarations are
rejected on other platforms. Each attribute uses the publisher format's bounded
size (at most 1 MiB) and SHA-256 record. Declared attributes with missing fields,
unsupported names or invalid sizes/hashes are rejected before Qt starts.

After installation and during completion recovery, the client reads declared
attributes directly through [Darwin's `getxattr` API](https://developer.apple.com/library/archive/documentation/System/Conceptual/ManPages_iPhoneOS/man2/getxattr.2.html),
using its native argument layout and `XATTR_NOFOLLOW`. Exact size and hash must
match, including empty values. The read buffer is bounded by the signed record.
This adds no shipped interpreter or helper executable. Names follow the native
[127-byte limit](https://github.com/apple-oss-distributions/xnu/blob/main/bsd/sys/xattr.h)
and reject embedded control characters. OS-added attributes not declared by the
publisher, including quarantine and provenance, are not compared or removed.

This strengthens validation of the existing signed package format and rechecks the
approved metadata whenever completion is evaluated. It does not change the journal
proof version or grant old receipts permission to bypass the new validation.
Attribute hashes establish agreement with the publisher, not validity of an Apple
code signature or successful notarization/Gatekeeper acceptance.

The native fixture now uses the normal publisher restore script for synthetic
code-signature metadata, Finder information and resource forks on macOS. Focused
contracts cover malformed declarations, unsupported platforms, missing/changed
values, empty values, unrelated attributes and links. Recovery acceptance adds
missing/modified attribute checks after both installation and upgrade, then restores
the fixture and verifies retained maintenance. Local schema/full core contracts,
shared-package generation and packaged Linux recovery pass.

The [four-platform client matrix](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46380546431)
passes at `3dfab24`. Both macOS architectures pass native API contracts and four
additional signed-metadata tamper rejections after installation/upgrade. All four
targets pass seven recovery scenarios, four Qt-maintenance tamper rejections, 45
offline, 69 online, eleven school TLS, 18/12 sidecar and 39 trust checks. Downloaded
reports agree on the application hash within each target, including the trust
suite. Linux passes all 52 headless checks across the four supported test images.

The [extended macOS ARM workflow](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46380571993)
also passes at `3dfab24`: 45 fixture checks and 41 real-package lifecycle checks.
It installs/upgrades pinned Elastic v2026.1.1 to v2026.1.2 and AdvantageScope v26.0.1
to v26.0.2, then exercises retained maintenance after deleting original application
and media. Its report includes signed attribute records for 245 distinct upstream
file paths; both the native manager and independent Python acceptance verifier
check installed metadata. The real-package application SHA-256 is
`25843290eaa371592d097f32ba7dfe9f5b40e16bad3b5b259c2b21ee0671eb8a`.
This is payload integrity and lifecycle evidence, not a new code-signing or
notarization claim. Partial-mutation restore, arbitrary metadata preservation and
power-loss acceptance remain open.

## Backup-copy groundwork

`RecoveryCopy` supplies the regular-file copies used by `RecoverySnapshot` during
journal preparation. It copies actual installed bytes, including user modifications, into a new file in
caller-owned private staging. It never overwrites an existing destination. Before
returning a backup record it flushes the copy and compares both source and copy
against the pre-copy digest and metadata. Cancellation and callback failures reject
the backup; cleanup only applies to the newly created staging file.

Linux uses bounded buffered copying, native ownership/permission/time operations,
and extended attributes (including POSIX ACLs). macOS uses cancellable
[`fcopyfile(COPYFILE_ALL)`](https://github.com/apple-oss-distributions/copyfile/blob/main/copyfile.h)
and verifies ownership, permissions, flags, modification time, extended attributes
and ACL text. Windows uses cancellable
[`CopyFileExW`](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-copyfileexw),
explicitly copies owner/group/DACL protection, and verifies data streams, file
attributes, creation/modification times and complete ordered ACEs plus inheritance
control flags. It selects legacy or automatic-inheritance security assignment to
match the source; converting between those models is not accepted as an exact
backup. It explicitly retains timestamps and cleared file-attribute bits on its
pre-created destination, including the archive bit set by native copying. It keeps
a write handle open for flushing files whose copied metadata makes them read-only.
On Unix, the final check reopens the source pathname: hashing only the original
open descriptor would miss replacement of that pathname during the copy.

This is not a complete filesystem snapshot contract. Access time, inode identity,
Linux creation time, Windows SACLs and filesystem-specific features outside these
records are not established restore guarantees. Extended-attribute reads reject
lists over 64 KiB, individual values over 16 MiB, or combined values over 64 MiB;
they never silently omit oversized metadata. Regular-file copying rejects special
files, links and Linux immutable/append-only files. Snapshot callers must establish private
staging ownership, safe ancestor paths and installation exclusion. Rechecking the
source detects changes but does not make live Unix files an atomic snapshot.

The focused `recovery-copy.yml` workflow builds a small NativeAOT probe on Windows,
Linux and both macOS architectures. The regular-file contracts pass 15 checks per
Unix target and 12 on Windows, alongside the structure contracts recorded below.
They cover actual metadata, independent copies, cancellation, callback failures,
read-only/empty files, existing destinations, Unix special-file rejection and
source replacement, and Windows protected/automatic/legacy ACLs and alternate
streams. SDK/editor packaging and Desktop VMs are separate acceptance scopes.

Journal preparation now captures affected package paths, the complete current Qt
maintenance tree, manager state, and destinations of staged maintenance assets.
Regular files receive independent copies named by a digest of their relative path
inside `snapshot-data`; `snapshot.json` records their verified bytes and metadata.
It also records absent paths and the directory/link metadata described below,
without traversing links. It includes ancestor structure and bounds enumeration to
200,000 entries and the manifest to 64 MiB, checking growth before final serialization.

The intent binds the manifest digest. Preparation verifies the original paths
again; starting Qt requires both original-state checks and verified backup copies.
Opening an interrupted journal also verifies those copies, so damage to a backup
cannot authorize completion recovery. Storage review and the final pre-copy check
include actual installed file sizes, metadata and alternate streams, including
user modifications. They do not rely on the old publisher's declared sizes.
Cancellation cleans only recognized, unchanged copies. Retirement similarly
preserves unknown, modified or undeletable backup files, along with their manifest
when any backup data remains. It never traverses a backup path back into the
installation. Inert leftovers may remain for diagnosis.

The [integrated lifecycle matrix](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46406109933)
passes on Windows, Linux and both macOS architectures at `d71aed2`. Each target
passes eight recovery scenarios, including prepared-update discard, plus two
directory-metadata, four maintenance-tamper and two backup-tamper rejections. Each
macOS target also rejects four signed-payload-metadata changes. The same packaged
applications pass 45 offline, 69 online, 11 school TLS inspection, 18/12
offline/online sidecar and 39 trust checks per target. Downloaded reports confirm
the counts and matching application hashes across each target's lifecycle suites:

| Target | Application SHA-256 |
| --- | --- |
| Linux x64 | `dd632132332772c0351c100cecb53a87de27ebf43c186dfaa376c173038f6766` |
| Windows x64 | `039ab1f49797167d57ac07a7c5ab604299252dcd4f58bd96dc75ab1df5e342ea` |
| macOS ARM64 | `90c110f92abe2343bcf2821885dc39ddcf7b8702bf8c0c9c978bb6b82b2a765f` |
| macOS Intel | `0066328d220174286ede1862b6edbd3deeabca0728498d12dc97466871dd7211` |

The same Linux application passes 52 headless checks across unmodified Ubuntu
22.04, 24.04 and 26.04 and Debian 12 images without networking, graphics or FUSE.
This checkpoint does not rerun the separate installed Desktop VM suites.

The [real-package matrix](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46405942276)
passes on all four targets at `529fcb1`: 45 fixture and 41 real-package checks per
target. It installs and upgrades Elastic v2026.1.1 to v2026.1.2 and AdvantageScope
v26.0.1 to v26.0.2, then completes retained maintenance after the original application
and media are deleted. Its application sources are identical to `d71aed2`; the
intervening commit only formats test code. The final client run also passes the
formatting gate. No subsequent application changes are represented by these runs.

At this historical snapshotting checkpoint, only preparation discard and
completed-operation commit were enabled. The later implementation described at
the top adds verified partial-operation rollback, including directory/link metadata,
Windows registration, preserved interrupted versions and resumable restoration.
Storage-fault, reboot and power-loss qualification still remain release gates.

## Directory and link metadata groundwork

`RecoveryCopy.InspectStructure` reads one directory or link without enumerating
children or following the link target. It retains actual metadata values for a
future restore, including process-readable extended attributes and ACLs. Linux
uses `statx(AT_SYMLINK_NOFOLLOW)` and
[`llistxattr`/`lgetxattr`](https://man7.org/linux/man-pages/man2/listxattr.2.html),
including POSIX access and default ACL attributes. macOS uses no-follow
`getattrlist`, attribute reads and
[`acl_get_link_np`](https://developer.apple.com/library/archive/documentation/System/Conceptual/ManPages_iPhoneOS/man3/acl_get_link_np.3.html).
Both retain owner, group, mode and nanosecond modification time; macOS also retains
its file flags and ACL text. A link retains its target text, including dangling
and relative targets.

Windows opens with `FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS`,
then reads attributes, creation/modification times, owner/group/DACL security and
named stream values from the object. The
[handle-based stream enumeration](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-getfileinformationbyhandleex)
avoids enumerating streams through a junction or symbolic link. Before reading a
stream, its volume/file ID must match the original object's handle. Symbolic links
and junctions retain their native reparse data, including tag and relative-link
flags; other reparse tags are rejected.

Reads are cancellable and bounded. Attribute limits match the file-copy primitive;
Windows uses at most 1 MiB each for security and stream enumeration, 1,024 stream
entries, 16 MiB per stream and 64 MiB of stream values per object. The final encoded
record is capped at 64 MiB. It captures twice and rejects differences, without
claiming an atomic snapshot of concurrently modified Unix paths. Access time,
filesystem identity, Windows SACLs, Windows extended attributes and other
filesystem-specific features are outside this contract.

Focused NativeAOT capture checks pass on all four targets: six structure checks on
Linux and seven on each macOS/Windows target, alongside the existing file-copy and
snapshot contracts. Linux and both macOS targets pass at `d802f1e` in
[run 46404558294](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46404558294).
That run's Windows fixture incorrectly used the file timestamp API on a directory;
the test-only correction at `67be91b` passes the
[Windows retry](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46404862784).
Downloaded reports confirm the counts. Tests inspect real directory attributes,
ACL values and streams; detect metadata changes; and cover relative, dangling and
directory symbolic links, Windows junctions, cancellation and wrong object types.

Journal preparation now stores these values in snapshot schema 2, including the
installation root (or its absence). Storage review includes their encoded size.
Original-state verification compares the captured root and directory/link records,
so changing metadata also invalidates preparation discard. A pending older journal
remains blocked; it cannot acquire missing pre-operation metadata by inspecting an
already interrupted installation. Local managed integration contracts pass. The
packaged Linux manager passes eight interruption scenarios, including prepared
update discard with root/nested-directory metadata tamper rejection, four
maintenance-tamper and two backup-tamper rejections, and retained maintenance after
removing original downloads (application SHA-256
`08b130b64bd61a76550b9dd80d596dd10a93b00963e58a2d3dfe2597392b102c`).
Cross-platform packaged integration acceptance is recorded above.

This historical checkpoint established metadata capture. Restoration and resumable
repair were integrated later; see the current rollback contract above.

## Recovery classification

The following records the earlier classification and registration checkpoints.
For the current `discard`, `finish`, `rollback` and `none` actions, use the
[local recovery contract](#implemented-local-recovery) above.

On restart, first establish that no coordinator or Qt worker can still mutate the
installation. A PID alone is insufficient because it can be reused. Define and
test lock handoff, worker ownership and abrupt coordinator death before enabling
any repair action.

Then distinguish these outcomes:

- **No mutation began:** discard only staged manager-owned bookkeeping, after
  confirming the original installation remains intact.
- **Qt completed and durable completion evidence is valid:** verify inventory,
  affected payload records and maintenance data, then finish the staged manager
  commit. A matching inventory alone is insufficient.
- **Original state intact after start:** verify the complete actual preimage before
  discarding the pending operation. This covers a worker that never mutated, or a
  rollback that restored everything exactly; the start marker alone cannot prove
  either history. Preserve pre-existing user modifications by checking captured
  bytes and metadata, not substituting publisher manifest hashes.
- **Partial, ambiguous or externally changed installation:** preserve evidence and
  user files, block normal mutation, and show an explicit repair/reinstall plan.
  Do not silently bless the current inventory or delete the installation tree.

The new `original-intact` classification requires a valid, intent-bound start
receipt, no completion receipt, verified backup copies, and the same full original
state checks used immediately before Qt starts. Recovery runs under the installation
lease, so a still-running worker excludes it. The review identity now includes the
start receipt; changed evidence requires new consent. Apply repeats verification
before retiring the journal, without changing installed paths or contacting a
repository. The GUI describes clearing the saved operation, not successful package
installation or inferred Qt rollback.

Local managed contracts cover fresh and existing installs, captured user edits,
missing/stale consent, changed payloads, changed Windows registration, corrupt
receipts, and valid-but-changed receipts requiring a new review. The standalone
Linux harness passes ten scenarios: started install/update cleanup, blocked actual
Qt changes without a completion receipt, and the existing preparation/commit and
retained-maintenance cases. Its native review passes minimum-size and keyboard
checks. That checkpoint did not enable partial-state restoration or prove Qt restores all
metadata on every failure. Subsequent native acceptance and explicit manager
rollback are recorded above.

The rollback snapshot must cover more than package payloads. Include the Qt
configuration, resources and application/data files above, and account for the
Windows uninstall registration written by
[Qt's `registerMaintenanceTool`](https://github.com/qtproject/installer-framework/blob/4.11.1/src/libs/installer/packagemanagercore_p.cpp).
Filesystem restoration alone cannot establish that this external state was restored.
In the pinned Qt source, `registerPath()` uses `ProductUUID` under the Windows
Uninstall key, choosing HKCU or HKLM from `AllUsers`. If the UUID is missing, Qt
generates one and saves it in maintenance configuration. A fresh-install recovery
journal now reserves and persists a fresh per-user registration identity before
starting Qt, then passes it through Qt's supported
[internal key/value arguments](https://doc.qt.io/qtinstallerframework/ifw-cli.html).
Existing installations use validated identity/scope from their saved configuration
and a bounded capture of the exact key's values and security. Never infer a key to
delete from display name alone or snapshot the whole shared Uninstall branch.
Native acceptance must verify registry state as well as restored files.

A read-only `RecoveryRegistration` primitive now captures the exact GUID-named key
in the 64-bit HKCU or HKLM view. It preserves native value types and raw bytes,
including default/empty values, unexpanded strings and non-terminated strings,
plus the owner, group and DACL security descriptor. Absent and empty keys differ.
It limits values to 16 MiB each, 1,024 values, a 1 MiB security descriptor and a
64 MiB encoded record. Unexpected subkeys, key classes, registry links and value
types outside the supported scalar/string/binary set fail closed. Each capture
uses read-only handles, checks native last-write information, then reopens and
compares a second capture. This detects observed changes; it is not a registry
transaction or a lock against other processes.

`QtSavedVariables` reads the pinned IFW writer's serialized `QVariantHash` from
its maintenance INI. It accepts the canonical General-section keys and bounded
QString values, rejects duplicate/aliased keys, unsupported variants, invalid
encoding, trailing data and settings larger than 1 MiB. This is a narrow reader
for the private worker format, not a general Qt deserializer. Existing Windows
installations must provide a canonical, nonempty braced GUID and recognized
per-user/all-user scope. Whitespace-normalized GUID aliases are rejected because
Qt uses the spelling literally when naming its registry key.
An existing key must have exact typed `InstallLocation` and `UninstallString`
values naming this installation and either its legacy private Qt executable or
its exact public maintenance command. Display names do
not establish ownership. Fresh installations reserve a new GUID with an absent
key; both fresh and maintenance invocations explicitly pass that identity/scope
to Qt through supported arguments.

Proof version 5 embeds the registration preimage in intent and the completed
registration in the completion receipt. These records share the journal's 8 MiB
limit, checked before file backups; actual intent size is included in disk-space
preflight. Start and prepared discard compare current registration with the
preimage. Completion requires Qt's saved identity to match the reserved identity,
valid ownership values, and a key for a fresh install or previously registered
installation. A previously missing legacy key may remain absent during maintenance.
Finishing a completed commit rechecks the complete registry record, so registry-only
changes cannot be hidden behind matching package inventory and files. Non-Windows
journals explicitly carry null registration records. Earlier pending proof versions
stay blocked; normal installed states remain compatible when their Qt settings are
valid. That capture checkpoint exposed no registry restore/delete API; owned-key
restoration was added with the current rollback flow. SACLs, arbitrary registry
trees and registry last-write restoration remain outside the recovery contract. Native registry contracts use only randomly named, owned
Windows fixture keys.

The integrated journal passes the [four-target native client matrix at
`066670b`](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46416763417),
and the Windows-only GUID spelling correction passes the [final Windows run at
`8396079`](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46417488922).
The later correction changes only Windows registration identity parsing; Linux and
macOS operation paths are unchanged. Downloaded reports confirm eight interruption
scenarios per target, including prepared discard, blocked unproven mutation,
completed commit and retained maintenance after original downloads are removed.
Windows adds four registry-only tamper rejections across fresh/existing preparation
and completed installation/update. Each test restores its owned fixture and proves
that the original recovery plan becomes usable again. The Windows core contracts
also reject occupied fresh GUIDs, foreign ownership values, missing required
registration and changed preimages/completion state.

For the same per-target application hashes, reports confirm 45 offline lifecycle,
69 online/cache, eleven school TLS-inspection, 18/12 offline/online sidecar and
39 trust-policy checks. Linux adds 52 networkless headless checks across Ubuntu
22.04/24.04/26.04 and Debian 12. The local Linux standalone application also passes
all eight recovery scenarios. These are actual Qt/fixture lifecycle checks, not
partial-transaction restoration or power-loss acceptance. Neither a matching
registry record nor a matching package inventory authorizes an unproven rollback.

Focused NativeAOT acceptance passed on Linux and both macOS architectures at
`02513f5` in [run 46412907019](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46412907019):
three registration guards per target, the existing fifteen file-copy contracts,
six Linux/seven macOS structure contracts and snapshot contracts. That run's
Windows job identified a fixture string-normalization issue; a Windows retry then
identified a descriptor-layout comparison issue. The final
[Windows run 46413895082](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46413895082)
at `e04ccf9` passes all thirteen registration checks, twelve file-copy contracts,
seven structure checks and snapshot contracts. The intervening changes are
Windows-specific: read-only predefined hive handles, native fixture writes that
retain unterminated strings, and descriptor comparison independent of SID/ACL
section offsets while preserving flags and ACL contents/order. Linux/macOS guards
are unchanged. Downloaded JSON reports were inspected; this establishes native
capture, not journal integration or restored registration after partial Qt work.
Preserve user modifications and platform metadata, including macOS extended
attributes, when designing backup and restore. The completion proof now verifies
publisher-declared macOS attributes as described above; it does not establish
rollback of arbitrary filesystem metadata or external OS registration effects.

### Public Windows maintenance publication

After Qt completes and the retained public application has been durably copied,
commit publishes `UninstallString`, `ModifyPath`, `DisplayIcon` and `NoModify` in
that same GUID-named key. The commands name `WPILibManager.exe` with
`--maintenance-action uninstall|modify --root "<installation>"`. Windows argument
quoting includes trailing backslashes; tests use installation paths with spaces.
Modify loads local installed packages. Uninstall opens the ordinary removal review,
requiring the user's Apply action; an empty installation stays in the local view.
No operation, source selection or preaccepted consent flags may accompany this
entry. Package removal still retains the manager and private engine, as the review
explains. This does not yet uninstall the manager application itself.

Proof version 6 derives the four target values from code and the installation root,
never from journal-provided commands or paths. A completed receipt authorizes only
exact prefixes of that fixed sequence. Every other value, value-name spelling and
owner/group/DACL must still match the receipt. Out-of-order changes and unrelated
edits block recovery. Each write uses a handle opened on the exact key without
following a final registry link, with same-handle comparisons around publication.
No key creation, deletion, ACL replacement or arbitrary preimage restoration is
introduced. A missing legacy registration remains missing. Existing private entries
migrate at the next committed package operation; opening the manager or checking
for updates without package changes does not rewrite registration. The narrow writer uses
[RegSetValueExW](https://learn.microsoft.com/en-us/windows/win32/api/winreg/nf-winreg-regsetvalueexw)
and [RegFlushKey](https://learn.microsoft.com/en-us/windows/win32/api/winreg/nf-winreg-regflushkey)
before committing the manager state. A resumed final prefix still flushes the key.
On a fresh install, Qt initially registers its own maintenance tool before the
manager can publish the public commands. If interrupted at that point, use the
matching public installer to review recovery; this checkpoint does not establish
an Apps & Features entry that opens the public manager at every crash boundary.
[The pinned Qt implementation](https://raw.githubusercontent.com/qtproject/installer-framework/4.11.1/src/libs/installer/packagemanagercore_p.cpp)
registers during initial worker persistence. Removing that transient exposure is
part of the remaining interrupted-installation work.

Registry comparisons are race detection, not an atomic lock against external
registry writers. Abrupt process tests do not establish physical power-loss safety.

Focused Windows contracts interrupt each value and the flush boundary, reject
foreign edits while publication is partial, and finish from the saved receipt.
Native acceptance additionally launches the actual registered commands after the
original application and bundle have been removed, verifies review cancellation
preserves state, then checks the retained empty-installation entry. This checkpoint
passes on all four native targets. Older pending journals stay blocked and
preserved. This does not add partial Qt rollback, application self-removal, or
power-loss acceptance.

Registration preflight now projects the four publication values before Qt starts.
It rejects a key that would exceed capture's 1,024-value limit and verifies that
the longer public command still fits recovery's ownership-string limit. Existing
value names are matched case-insensitively, so replacements do not consume new
slots. Completion and recovery repeat these checks before manager publication writes.
Portable contracts cover exact capacity, case aliases, absent keys, no mutation
and the longer command boundary. Native Windows contracts additionally require
rejection before an active journal, successful publication at exactly 1,024 values
without changing unrelated values, and rejection of growth during Qt before a
completion receipt. The expanded focused NativeAOT probe includes journal contracts;
its new native boundary checks pass in the
[focused matrix at `d32fbad`](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46432392378)
for Windows, Linux and macOS ARM. The
[Intel rerun at `85828a9`](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46433173320)
also passes after applying the application's existing current-linker setting to
the probe. Adding journal contracts brings in .NET's GSS native archive, which
Xcode 16's classic Intel linker cannot link. Downloaded reports confirm native
copy, structure, registry, snapshot and journal contracts on all four targets.
These focused probes use fixture worker files and do not replace the actual Qt
lifecycle checkpoint recorded below. The production change adds Windows-only
preflight checks; the other platforms' operation paths are unchanged.

The Linux and macOS jobs pass at `1fe596c` in the
[native matrix](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46425574011).
Its Windows core fixture incorrectly attempted to stage the deleted original
application during a subsequent maintenance check. The fixture now uses the
retained manager; the complete
[Windows rerun at `413e9ae`](https://github.com/PeterJohnson/wpilib-installer/actions/runs/46426245620)
passes. That correction and the development helper's ability to run without an
original bundle do not change application code.

Verified reports contain thirteen Windows interruption scenarios (including each
of four registration values and the final flush boundary), eight per other target,
and three public maintenance entry checks per target. They also retain 45 offline,
69 online/cache, 11 school-inspection, 18 offline sidecar, 12 online sidecar and 39
trust checks per target; Linux adds 52 checks in the four headless base images.
Windows reports retain four unrelated-registration tamper rejections, and core
contracts additionally reject out-of-order publication and unrelated edits at each
interrupted publication boundary. Minimum-size Linux, Windows and macOS ARM
removal-review screenshots were inspected. These use actual Qt with signed fixture
payloads, not a new real-package or clean Ubuntu Desktop checkpoint.

| Target | Tested application SHA-256 |
| --- | --- |
| macOS ARM64 | `de658b4e90a3b3f35825b3d7e64bf5a79703812d301755fc81d639e8b2f70416` |
| macOS x64 | `cf51bd9d3afd54dab574e1bbd5fe44dbda229aae2a2b5ba80c35492af1548094` |
| Linux x64 | `a8bec0b3784619911a233a3a1f296ca22a81b1dcf7314f5d1a481ab7021fe598` |
| Windows x64 | `22336a877f4d2313b2b7c86fe33472c13a232398488da5d660a4086b0890d390` |

Expose a short recovery status, the affected installation and operation, useful
next actions, and detailed diagnostics. Returning to maintenance must work without
the original installer/media when the necessary authenticated assets are retained.
Missing assets must produce a specific request for compatible media or connectivity.

## Acceptance required before release

Inject termination before Qt starts, during extraction/removal, after Qt inventory
writes, after worker exit, and during maintenance/state persistence. Also exercise
closed output consumers, front-end disconnection before/during mutation, worker
nonzero exit, failed rollback, disk exhaustion during mutation and commit, reboot,
concurrent launch, stale process identity, malformed records, modified user
files, and Windows replacement/reboot behavior. Repeat relevant scenarios for
fresh installation, upgrade, package removal and uninstall on all native targets.
Verify both the recovered files and the next offline/online maintenance operation;
a readable journal or successful relaunch alone does not satisfy the gate.
