# Authenticated manager delivery

See the [published HTTP layout](http-layout.md) for manager archive/evidence paths,
platform executable names, package feeds and offline bundle downloads.

Manager downloads use a separate `client_updates` TUF repository in the reviewed
registry bootstrap. Its repository ID and role keys must be independent of the
package registry. Package-publisher authority cannot authorize a new installer.
The public repository lives beneath the approved `installer/` endpoints, with
matching relative paths on R2 and Artifactory. This feed does not change the
approved package catalog or its archival authorization.

`client-publish.yml` is a protected reusable workflow. The coordinated tag workflow calls it after every production manager passes
exact-binary native acceptance. The trusted caller supplies
an immutable tooling SHA, a reviewed publication configuration, and a same-run
artifact containing:

- `manager-application.zip`, unchanged after platform signing and notarization;
- `assets/bootstrap.json`, `manager-provenance.json`, and `manager-sbom.cdx.json`;
- `assets/manager-source.tar` when named by the build provenance (all new clean
  builds retain it), and `assets/manager-sources.zip` from the
  [source kit assembler](../docs/self-contained-runtime.md#manager-source-kits)
  for that exact build on coordinated tags;
- `assets/macos-signing.json` for macOS, recording accepted worker, private app and
  outer app notarization and the final ZIP hash;
- `acceptance.json`, with passing named native checks, target and exact public
  executable SHA-256, produced by the acceptance job for that delivered binary.

The configuration explicitly selects the release version and monotonically
increasing sequence. The protected caller supplies its immutable build SHA through
`--source-revision`; an optional configured SHA must match it. This avoids a
self-referential commit hash in a checked-in release configuration. The publisher verifies the
archive layout and executable, bootstrap equality, clean build identity, bound
provenance/SBOM hashes and exact native acceptance before signing discovery
metadata. Ad-hoc macOS builds are rejected. Windows metadata explicitly records
that Authenticode is deferred. Local provenance and a JSON acceptance report are
not independently trusted attestations: the protected caller must validate their
producing jobs and artifact provenance before invoking publication. These checks
do not waive source/license obligations or manual release approval.

Source artifacts are immutable release objects with authenticated hashes and
lengths in the same manager catalog. The source-input ZIP must retain the exact
manager source snapshot, provenance and BOM, match the application/target/source
identity, and pass every manifest file hash and size check before publication.
Both replicas receive identical bytes before discovery advances. Source artifacts
have an independent 8 GiB bound; the updater validates their catalog records but
downloads only the application it needs. The input manifest's completeness and
remaining-work declarations are preserved: publishing collected source inputs is
not a declaration that all source/license obligations are closed.

Coordinated tags first compile the private worker using the
[reviewed source inputs](../docs/self-contained-runtime.md#production-worker-provenance).
Before approving release, check the worker build receipt and six Qt SPDX
documents in the matching kit. Check the [graphics attribution](../docs/manager-graphics-review.json)
against the package versions and notices in the kit. Review changed dependencies
for additional license terms. Test the [recipient procedure](../tools/manager-kit.md)
on the final application for each target, including ad hoc signing on macOS.
Record the application and kit hashes alongside the result.

On coordinated production tags, the source job runs on Ubuntu after native
acceptance, outside the signing environment. It accepts only the successful
native route for that target. It checks the actual application against its
evidence and stages `production-manager-with-sources-<target>`. The publisher
consumes that artifact. A collection or verification failure stops this
manager release. The lower-level catalog format still accepts historical
managers without a source ZIP. Renewals preserve their original byte identities.

The public ZIP's `WPILib-LICENSE.txt` directs recipients to the adjacent
`manager-sources.zip` and carries the WPILib license and Qt/IFW license texts.
For the release review, link **Manager source, licenses and relinking instructions**
beside each application's download. Resolve the link to the same catalog entry's
`source_inputs` path on each replica. Include that ZIP with any physical offline
redistribution. Identify the Qt Installer Framework, Qt and KD Tools.
For KD Tools, see [GNU Library GPL v2 section 6](https://spdx.org/licenses/LGPL-2.0-only.html)
and `notices/ifw-notices/08-LICENSE.LGPL.txt`. Its sources are in
`src/libs/kdtools` inside the IFW tree. Rebuild IFW and regenerate the worker
after modifying those sources. Verify that
access requires no extra payment or account and that the source remains
available as long as the binary is distributed. Check distribution terms
against [GPLv3 section 6](https://doc.qt.io/qt-6/gpl.html),
[LGPLv3 section 4](https://doc.qt.io/qt-6/lgpl.html) and the bundled licenses
and exceptions before approving the actual release.

Renewal verifies each immutable artifact's recorded SHA-256 and length through
the same origin checksum contract used after upload (R2 object metadata and
Artifactory storage checksums). It does not pass executable/source archives
through the 8 MiB metadata reader. A frozen renewal records these observations
for both replicas and rechecks them before advancing discovery heads; a missing,
changed or divergent artifact blocks renewal. Public payload byte verification
still occurs when publishing a new generation, and clients verify downloaded
payload bytes against authenticated hashes.

Use the [replicated configuration example](manager-publications/linux-x64.json.example)
with actual reviewed deployment mappings. Provision independent
`MANAGER_TUF_TARGETS_KEY`, `MANAGER_TUF_SNAPSHOT_KEY` and
`MANAGER_TUF_TIMESTAMP_KEY` secrets in the `client-release` environment. Storage
uses the same S3/Cloudflare and Artifactory credentials and serialized-writer
contract as package publication. Initial publication requires `initialize: true`;
ordinary releases require a higher sequence and a distinct version. A rollback
must be a new reviewed sequence rather than replaying old metadata.

The publisher freezes the final ZIP, evidence and signed TUF generation once,
replicates the identical bytes, verifies both public copies, and advances discovery
only after immutable dependencies exist on both destinations. Upload interruption
retains `publication-generation/` for the shared `publication-resume.yml` workflow
under the same protected `client-release` environment and writer lock. Retry does
not rebuild or re-sign. `mode: renew` verifies all referenced origin artifacts and
refreshes TUF expiry without changing the release identity; the deployment owner
must schedule it before timestamp expiry.

Focused tests exercise real TUF signing and replicated publication with disposable
keys, exact hash binding, sequence rejection, renewal, changed acceptance,
unsafe ZIP entries and rejection of unsigned macOS release inputs. No production
keys or live endpoints were used. The client discovery/staging layer now verifies
the independent authority, scope/bootstrap binding, monotonic release identity,
platform-signing declaration, exact archive bytes and a fixed extraction layout.
Managed and Linux NativeAOT interoperation tests exercise real TUF signatures,
expiry, rollback rejection, changed downloads and cache re-verification using inert
fixture executables. These tests never execute a candidate and do not establish
platform signature or replacement acceptance.

The client now includes an **Update manager…** review, followed by an explicitly
approved download and restart. It verifies the complete staged layout again before
execution, waits for the original frontend's exact process identity to exit, and
uses a private coordinator to commit only manager assets and release state.
The handoff uses currently valid cached metadata, without forwarding session proxy
credentials across restart. Changes to the installation or release invalidate the
review. Package maintenance preserves the manager release and cannot replace it
with older installation media. The installed release is also a rollback floor if
the download cache is removed.

Replacement uses the existing operation journal, including explicit recovery of
interrupted commits. macOS swaps the complete bundle using `renamex_np(RENAME_SWAP)`;
unsupported volumes fail without a non-atomic fallback. The new app must pass
codesign and Gatekeeper checks before execution. Ad-hoc signatures are allowed only
with the disposable loopback fixture policy; protected manager publication rejects
that policy. Windows does not require Authenticode in this milestone.

Managed recovery/process-identity contracts and normal/minimum-size review checks
pass locally. Fourteen Linux NativeAOT checks pass at application revision
`64742d6`, including the restarted retained GUI at normal and minimum sizes, with
external networking disabled. `check_manager_update.py` and the native CI matrix cover two
distinct executable fixture variants, approved replacement, old-media maintenance,
stale consent, rollback rejection and retained GUI restart. Those native gates
must pass on the final code before claiming cross-platform acceptance; real macOS signing,
quarantine, production endpoints and release approval remain separate.

For CLI maintenance, review `--command check-manager-update --root ROOT`, then use
`--command prepare-manager-update --root ROOT --expected-plan PLAN --confirm-manager-update`.
This returns the authenticated candidate path. The normal GUI handles shutdown,
candidate handoff and restart. `update-manager` is an internal coordinated apply
operation and refuses to run from an older or unverified application path.
