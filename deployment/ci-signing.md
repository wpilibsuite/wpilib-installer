# Signing and GitHub Actions publication

The prototype implements the following deployable workflows:

- [`publisher-release.yml`](../.github/workflows/publisher-release.yml) is reusable by core, Elastic, AdvantageScope, RobotPy, or another authorized publisher. Each caller retains its own signing key and storage credentials.
- [`publisher-renewal.yml`](../.github/workflows/publisher-renewal.yml) is called daily from each producer to renew its own TUF roles without rebuilding payloads.
- [`registry-renewal.yml`](../.github/workflows/registry-renewal.yml) runs in the registry authority repository, with daily renewal and explicit manual publication of reviewed changes.

All support Cloudflare R2/S3 (`storage.type: s3`, the backward-compatible default) and Artifactory (`storage.type: artifactory`). Install CI dependencies with `pip install '.[ci]'`. Clients still fetch ordinary public HTTPS files, and different publishers can use different backends. The API endpoint is for CI only. No cloud account, credentials, remote repository, or live deployment is configured by checking in these workflows. See the [Artifactory staging guide](artifactory.md) for repository setup, promotion behavior, and the required writer isolation.

The offline workflow, [`offline-bundles.yml`](../.github/workflows/offline-bundles.yml), publishes complete ZIPs and browser pages. See [offline download deployment](offline-bundles.md) for configuration, storage secrets, and preservation of the last successful selection.

## Approved production endpoints

The public HTTPS base URLs and backend roles were selected on **2026-11-30**:

| Role | Public base URL | Storage |
| --- | --- | --- |
| Primary | [https://packages.wpilib.org/installer/](https://packages.wpilib.org/installer/) | Cloudflare R2 |
| Backup | [https://frcmaven.wpi.edu/installer/](https://frcmaven.wpi.edu/installer/) | Artifactory |

Production registry, publisher and installer-download paths must be provisioned
under these bases. The exact season/channel/target/publisher subpaths and their
storage mappings remain deployment configuration work. These are public download
addresses: the R2 account's S3 API endpoint and the direct Artifactory API URL,
bucket/repository names and writer identities must be configured separately. Do
not derive an Artifactory API URL or repository name from `/installer/`.

The existing WPILibInstaller-Avalonia release workflow already publishes to these
two services; see the infrastructure reference below. That existing deployment
does not establish this repository's new registry/TUF publication or client
fallback. The checked-in `.json.example` files remain generic templates; production
trust bootstraps, reviewed publication configurations and mappings still need to
be integrated with the existing infrastructure and tested.

The approved production behavior is to **publish the same signed artifacts to both
endpoints** and have the **client automatically fall back to Artifactory when R2 is
unavailable**. The client transport and opt-in replicated publication tooling now
implement this behavior with local acceptance evidence. Production credentials,
public path mappings and final native/live-service acceptance remain open.

### Identical publication and automatic fallback

- Build, accept and sign one frozen release generation, then publish its identical
  bytes to both storage backends. This includes production-hosted package payloads,
  signed manifests, registry records, TUF metadata/root history, offline bundles
  and client-delivery artifacts authenticated under the platform policy below as
  those are implemented. Metadata renewal
  also signs once and distributes the same result to both. Preserve publisher and
  authority key separation; the two endpoints are replicas of each logical feed,
  not independently signed feeds with separate revision counters.
- Use matching public relative paths beneath `/installer/`. Verify lengths and
  hashes at both destinations before advertising new content. Publish immutable
  dependencies first, then mutable discovery heads only after their complete
  referenced generation exists at both endpoints. Head updates across providers
  are not atomic: record partial completion, preserve the frozen generation for
  retry, and report publication successful only after both destinations verify.
  Never rebuild or re-sign different bytes under an existing immutable identity.
- Authorize the primary/backup mapping in trusted bootstrap or authenticated
  configuration. Resolve the alternate transport URL without editing signed
  content or deriving trust from redirects. Keep one logical repository identity
  and shared trust/cache history across both hosts, including root, metadata and
  installed-version rollback floors. Third-party external archives such as the
  Microsoft editor remain at their explicitly authorized upstream origins; this
  replication contract does not rehost them.
- Prefer R2, with bounded attempts, then automatically try the corresponding
  Artifactory object on an availability failure without asking users to switch
  sources. Apply this to registry discovery, TUF root/metadata retrieval and
  hosted payload downloads, and to client-update downloads when implemented.
  Preserve the selected plan and exact expected artifact identity during fallback;
  a stale backup must not cause an unreviewed version change. Use the working
  backup for the remainder of an affected operation to avoid repeated primary
  delays, and prefer the primary again on a later operation.
- Distinguish availability failures (DNS/connectivity errors, timeouts, eligible
  HTTP failures or a missing required object) from certificate, authorization,
  signature, hash, expiry and rollback failures. Verification failures and user
  cancellation must not trigger availability fallback. Expected protocol responses,
  such as a missing next TUF root version, retain their protocol meaning. The
  implementation must define and test the eligible HTTP classifications. If both
  endpoints are unavailable, retain the existing verified-cache policy and error
  guidance; offline operations must not initiate mirror traffic.

Required acceptance covers identical signed bytes and renewal history at both
endpoints, interruption of either upload/head update and safe retry, primary
outages during discovery and downloads, stale/missing/corrupt backup objects,
no downgrade or trust reset on host changes, cancellation, both endpoints down,
and return to the primary. Exercise the final native client on all supported
targets and validate the real R2/Artifactory public mappings before closing this
gate. These are required checks, not a claim of current implementation or coverage.

The client now accepts an optional `transport_mirrors` array in its compiled,
trusted bootstrap. Production configuration uses:

```json
"transport_mirrors": [{
  "primary": "https://packages.wpilib.org/installer/",
  "backup": "https://frcmaven.wpi.edu/installer/"
}]
```

The native transport preserves signed URLs as logical identities and substitutes
only their delivery prefix. Eligible HTTP statuses are 404 (required objects),
408, 429, 500, 502, 503, 504 and Cloudflare 520–524; DNS/connectivity failure, interrupted response
bodies and attempt timeouts also select the backup. Metadata has a 120-second
attempt deadline and payloads a 10-minute deadline per endpoint. An unavailable
primary selects the backup for the rest of that operation; the next operation
prefers the primary again. Missing next-root metadata remains normal TUF protocol
absence. Verification, authorization, certificate failures and user cancellation
do not select a mirror. Cloudflare TLS errors 525 and 526 are also excluded.
A required-object 404 remains ineligible for cached metadata when its backup
also fails; mirror availability cannot weaken that existing cache policy.
External upstream archives are unaffected.

`tools/check_client_mirrors.py` passed 24 Linux NativeAOT HTTPS fixture checks,
including exact-plan payload fallback, resumed Range downloads, shared rollback
floors, bad signatures/hashes/certificates, both endpoints unavailable, verified
cache use and network-free offline operation. The native client CI now runs this
harness on every target; final-code cross-platform and real-endpoint acceptance
are still required.

### Frozen replicated publication and retry

Publisher release/renewal, registry renewal and accepted offline-bundle publication
support an optional `replica_storage` beside the existing R2 `storage` object.
See the [replicated publisher example](publisher-publications/elastic-replicated-linux-x64.json.example).
The same fields apply to authority and bundle publication configurations. Public
URLs must match the compiled bootstrap's trusted primary/backup mapping. Both
stores must start empty or with matching history; this does not silently adopt or
repair an independently published backup.

Preparation signs once into `build/publication-generation`, containing public
objects, a frozen manifest and baseline fingerprints. It makes no remote changes.
Publication uploads and verifies immutable dependencies at both stores, then
streams their public HTTPS bytes to check lengths and hashes before changing any
discovery head. Each head is conditionally updated (S3) or serialized (Artifactory),
then both API and public delivery reads must match. A partial head update remains
an explicit failed publication, with the exact generation retained for retry.
The workflows upload that directory even after failure; it contains no private
signing keys. Retain it until publication succeeds.

Retry a sealed generation under the **same primary destination writer lock**:

```sh
python -m installer_tooling.ci_publication resume \
  --config REVIEWED_CONFIG.json --generation RESTORED_GENERATION_DIRECTORY \
  --output build/publication.json
```

Use the artifact from the trusted publication job, under the same protected
environment and reviewed configuration. Do not accept arbitrary PR artifacts as
retry input. Retry uses storage credentials only and never rebuilds or signs.
The reusable [publication retry workflow](../.github/workflows/publication-resume.yml)
holds the original destination lock, restricts the environment to the approved
publication environments (including the nine `publisher-NAME` environments), and accepts a trusted same-run artifact. A caller
restoring a historical generation must review its producing run before staging
that artifact; the reusable job does not automatically consume arbitrary run IDs.
It accepts already-committed identical heads after a lost response, rejects
changed/corrupt frozen files and unrelated newer heads, and rechecks both public
replicas. A `preparing` generation is incomplete and cannot be resumed; no remote
changes were made by that generation. If a generation's authorization has expired,
operators must complete/reconcile the exact publication history and renew metadata
before advertising it as usable; replay does not extend signed lifetimes.

The Artifactory replica checks the primary's serialization key and its configured
writer repository. Every writer of that replica, including administrative jobs,
must use that same lock and restricted credentials. Do not run a separate signer
or backup-only writer for the same feed. Existing single-backend configurations
retain their behavior. Local contracts cover actual TUF signatures and renewal
history, interrupted uploads, partial heads, ambiguous responses, immutable
collisions, changed baselines, exact public bytes, Artifactory promotion and retry
without signing keys. Live-service and root-rotation operational acceptance remain
required.

## Existing release infrastructure reference

Use WPILibInstaller-Avalonia's `.github/workflows/ci.yml` at the tracked source
reference `a752f62048802c9e466e11d9d1fbe41f7c5b74d3` as the integration baseline.
Its release job waits for the build matrix, downloads and merges the build
artifacts, prints their checksums, and uploads those same files to Artifactory and
Cloudflare R2. Publication is restricted to `wpilibsuite` version tags. It does not
rebuild or re-sign separately for the two destinations.

| Existing publication step | Destination/configuration | GitHub Actions secrets |
| --- | --- | --- |
| JFrog CLI upload | `installer/<version-tag>/`; `jfrog/setup-jfrog-cli` reads `JF_ENV_1` | `ARTIFACTORY_CLI_SECRET` supplies the exported CLI server configuration |
| Rclone S3 upload | `s3:wpilib1-enam/installer/<version-tag>/`, Cloudflare provider | `CLOUDFLARE_ENDPOINT`, `CLOUDFLARE_ACCESS_KEY_ID`, `CLOUDFLARE_SECRET_ACCESS_KEY` |

Reuse these established services and provisioning conventions when wiring the new
release workflow. The existing client-download path convention is evidence for
versioned installer delivery; the new registry/publisher/TUF namespaces still need
explicit mappings. Protected publication now supports either scoped `S3_*`
credentials or the three existing `CLOUDFLARE_*` secrets. The secret endpoint must
match the reviewed storage configuration; it cannot override routing. For
Artifactory, choose a direct `ARTIFACTORY_ACCESS_TOKEN` or the exported
`ARTIFACTORY_CLI_SECRET` (`JF_ENV_1` is also accepted by the tooling). The adapter
decodes the [documented base64 JSON export](https://docs.jfrog.com/integrations/docs/jf-config-export)
in memory, checks its `artifactoryUrl` against the reviewed API endpoint, then
uses its access token or username/password authentication. It never passes the
whole export as an HTTP token, writes decoded secrets to disk or prints them.
Ambiguous credential sources fail before requests. Existing uploads provide the dual-destination
reference. Coordinated TUF/registry renewal, verified head publication and client
fallback now have local contract evidence as described above; production setup and
live-service acceptance remain required.

## Platform signing policy

**Windows Authenticode signing is deferred beyond the first release milestone.**
Do not block that milestone on acquiring a Windows signing identity or achieving
signed-publisher/SmartScreen reputation. Validate the actual unsigned manager's
download and launch experience, and make no signed-publisher claim. Preserve any
upstream signatures on unchanged third-party payloads. TUF, publisher/registry
signatures, signed offline authorization and hash verification remain required on
Windows as on the other platforms; this deferral does not change authenticated
distribution or identical publication to both endpoints.

**macOS signing and notarization remain required.** The identity and credentials
will be supplied through GitHub Actions secrets using the existing
WPILibInstaller-Avalonia convention:

| Secret | Purpose |
| --- | --- |
| `APPLE_CERTIFICATE_DATA` | Developer ID certificate/private-key import data |
| `APPLE_CERTIFICATE_PASSWORD` | Passphrase for that certificate import |
| `APPLE_KEYCHAIN_PASSWORD` | Signing keychain password |
| `APPLE_DEVELOPER_ID` | Code-signing identity |
| `APPLE_NOTARIZATION_API_KEY_BASE64` | Encoded App Store Connect API private key |
| `APPLE_NOTARIZATION_API_KEY_ID` | Notarization API key ID |
| `APPLE_NOTARIZATION_API_ISSUER_ID` | Notarization API issuer ID |

The reference workflow imports the certificate with
`wpilibsuite/import-signing-certificate`, selects `APPLE_DEVELOPER_ID` for signing,
and stores the API credentials using `xcrun notarytool store-credentials` under the
`wpilib-notarization` keychain profile. `APPLE_NOTARIZATION_PROFILE` is the generated
job environment value naming that profile, not another required secret. Its
`automation/macos_notarization.gradle` submits with `notarytool --wait` and staples
the accepted ticket.

Use the same secret names and credential flow for the new protected macOS release
jobs, adapting the build invocation to the NativeAOT launcher/application layout.
Keep certificate/private-key material in the runner's signing environment and out
of uploaded artifacts, caches and logs; clean up temporary key files. Production
macOS release jobs must require these inputs and successful signing/notarization;
ordinary fixture/PR jobs do not acquire release credentials. Validate the delivered
Intel/ARM applications, embedded runtime and retained maintenance under code-signing
and download-quarantine checks. Final artifact hashes and replicated bytes must be
captured after signing, notarization/stapling and final packaging. The supplied
secret convention is settled. The reusable
[`manager-release.yml`](../.github/workflows/manager-release.yml) implements that
handoff using the reviewed production bootstrap and explicit numeric bundle
version. For Mac targets it calls `manager-macos.yml`: the ARM build job holds the
`client-release` credentials and cross-builds, signs, notarizes and staples each
target. Only the signed ZIP and public build evidence transfer to the native target
runner, which checks the archive digest, architecture, signature and Gatekeeper
acceptance before running the full offline suite. The coordinated tag workflow tests its final signed ZIP
against the authenticated production bundle before calling `client-publish.yml`.
The shared credential-import action uses the existing `APPLE_*` secret names.
See [initial provisioning](production-setup.md) for independent feed signing keys.

The build signs the private Qt worker (with its JIT entitlement), wraps the native
private application and libraries in their own app bundle, and signs the outer
launcher. Each app is notarized and stapled before embedding or final packaging.
Every ZIP is extracted using ordinary files and Unix modes, as the launcher does,
then its signature and ticket are checked again. Retained maintenance includes
the outer app's resource seal and ticket in its recovery journal and preflight;
an unsigned replacement cannot silently drop them. No production credentials are
loaded in normal acceptance jobs: the macOS native client matrix uses explicit
`--macos-adhoc-signing`, exercises the same bundle layout, and verifies retained
signatures after installation, upgrade and maintenance. Ad-hoc reports never claim
Developer ID or notarization acceptance.

Focused signing/order/failure and recovery contracts are local checks. The new
native macOS path still needs final-code CI, and the protected release workflow
needs real secrets, notarization, download-quarantine and offline Gatekeeper
acceptance. The complete first-release package set also requires its own upstream
signature/notarization qualification; signing the manager does not sign packages.

## Keys and trust bootstrap

First create independent TUF roots and role keys using [the TUF setup guide](tuf.md). Root private keys remain offline. The keys below are additional archival signing keys; all release/registry jobs now require the three online TUF role secrets as well.

Generate a distinct ML-DSA-87 key for each publisher, one for the registry authority, and one for the bundle assembler. On a trusted administrative machine, this command writes a mode-0600 PKCS#8 PEM file and prints only the public key:

```sh
python -c 'from installer_tooling.common import keygen; print(keygen("/secure/location/registry.pem"))'
```

Repeat with distinct paths for the other roles. Keep recovery copies outside GitHub; do not use demo keys. Git ignores PEM files, but that is not a substitute for keeping them outside the checkout and artifacts. Place the authority public key in the trusted `deployment/registries/<target>.json` bootstrap. Place each publisher public key and the bundle public key in the approved registry configuration. PEM private keys go into Actions secrets as their complete multiline text; do not base64-wrap them.

For the interim installer-owned workflows, use a distinct `publisher-NAME`
environment per logical publisher instead of putting all publisher keys in
`publisher-release`. Pass `environment_name` to publication and renewal, and the
same environment to resume. See [coordinated releases](coordinated-releases.md).
The reusable publisher workflow allows new package releases only on tag refs;
branch/manual and scheduled metadata renewal remains available without rebuilding
packages. Manual dashboard publication must also select an installer repository tag.

| Repository/environment | Secret | Value |
| --- | --- | --- |
| Each producer / `publisher-release` | `TUF_TARGETS_KEY`, `TUF_SNAPSHOT_KEY`, `TUF_TIMESTAMP_KEY` | Separate online TUF role PEMs; used for releases and daily renewal |
| Each producer / `publisher-release` | `PUBLISHER_SIGNING_KEY` | That publisher's ML-DSA-87 PEM |
| Each producer / `publisher-release` | `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` | Credentials for only that publisher's storage |
| Each producer / `publisher-release` | `S3_SESSION_TOKEN` | Optional temporary AWS session token |
| Each producer / `publisher-release` | `ARTIFACTORY_ACCESS_TOKEN` | Publisher-scoped Artifactory access token, when using Artifactory |
| Registry authority / `registry-authority` | `REGISTRY_TUF_TARGETS_KEY`, `REGISTRY_TUF_SNAPSHOT_KEY`, `REGISTRY_TUF_TIMESTAMP_KEY` | Authority online TUF role PEMs |
| Registry authority / `registry-authority` | `REGISTRY_SIGNING_KEY` | Authority ML-DSA-87 PEM |
| Registry authority / `registry-authority` | `REGISTRY_S3_ACCESS_KEY_ID`, `REGISTRY_S3_SECRET_ACCESS_KEY` | Credentials for registry publication storage only |
| Registry authority / `registry-authority` | `REGISTRY_S3_SESSION_TOKEN` | Optional temporary AWS session token |
| Registry authority / `registry-authority` | `REGISTRY_ARTIFACTORY_ACCESS_TOKEN` | Authority-scoped Artifactory access token, when using Artifactory |
| Offline assembly repository | `BUNDLE_SIGNING_KEY` | Bundle ML-DSA-87 PEM, already used by the assembly workflow |

For example, `gh secret set REGISTRY_SIGNING_KEY --env registry-authority < /secure/location/registry.pem` installs the authority key without placing it in shell arguments. Configure environments before enabling jobs. Restrict deployment branches/tags to trusted release refs and protect workflow and configuration changes. The publisher workflow excludes PR, PR-target, and workflow-run events. These checks complement repository permissions; they do not make arbitrary trusted-branch code safe. Routine signing can run without environment reviewer prompts when branch protections provide the intended approval policy.

For AWS S3, grant `GetObject` and `PutObject` on the required prefix and sufficient `ListBucket` permission to distinguish an absent key from denied access. The helper does not list or delete objects. For ordinary R2 API tokens, use separate publisher and authority buckets: documented token scoping is by bucket, so a shared bucket does not isolate publishers just because their configured prefixes differ. [R2 credentials](https://developers.cloudflare.com/r2/api/tokens/).

Jobs with `replica_storage` require both an S3/R2 credential handoff and an
Artifactory credential handoff. Reusable publisher/renewal/retry workflows accept
the four legacy secret names explicitly; callers can map their existing secrets.
Registry and bundle jobs use `REGISTRY_` and `BUNDLE_` prefixes respectively for
these alternative names, preserving authority separation. Supply one handoff per
backend, not both legacy and direct credentials. Artifactory additionally requires a configured
authoritative GitHub writer repository and the primary destination's serialization
key. Signing keys retain the same separation regardless of the storage backend.

## Storage and configuration

Copy the checked-in `.json.example` files to `.json` after replacing placeholders:

- [`publisher-publications/elastic-linux-x64.json.example`](publisher-publications/elastic-linux-x64.json.example), in each producer's repository, selects the publisher, a trusted bootstrap path, and the destination storage.
- [`registry-publications/linux-x64.json.example`](registry-publications/linux-x64.json.example), in the authority repository, selects the bootstrap, reviewed editable registry, storage, and validity policy.
- Single-backend Artifactory alternatives: [publisher configuration](publisher-publications/elastic-artifactory-linux-x64.json.example) and [authority configuration](registry-publications/artifactory-linux-x64.json.example). For coordinated publication use [replica storage](publisher-publications/elastic-replicated-linux-x64.json.example); running two independent signers for one feed does not implement replication.

All referenced file paths are relative to the corresponding repository root. The publisher bootstrap is checked-in trusted configuration, never taken from the input artifact. The actual approved registry JSON follows the [registry contract](registries/README.md); it is not the signed envelope. Add analogous configuration files for the required platforms and seasons/channels. The renewal matrix reads every `deployment/registry-publications/*.json`, so it has no publisher or platform list compiled into the job.

`storage.prefix` is the exact repository root within the bucket or Artifactory repository, without a leading or trailing slash. `storage.public_url` must map that prefix to the public HTTPS root. For a publisher it must equal the URL authorized by the registry. For the authority, appending `/registry.json` must equal the bootstrap URL. These checks validate declared mappings; operators must configure the host/CDN to serve those actual object keys. For AWS, omit `endpoint_url` and set the appropriate region. For R2, use the account's HTTPS S3 API endpoint and region `auto`. For Artifactory, set the direct `api_url`, distinct staging/release repositories, and `writer_repository` as described in its guide.

The S3/R2 origin must support atomic `If-None-Match: *` creation and `If-Match: <etag>` replacement. This backend sets mutable heads to `Cache-Control: no-cache,max-age=0` and immutable objects to a one-year immutable cache policy. Configure the CDN to respect those headers and avoid long negative caching of newly created objects. S3/R2 now uses bounded-memory multipart uploads for files at least 64 MiB, with the immutable write condition on completion and cleanup on failure. Small uploads and individual parts send Content-MD5; completed download objects are checked against stored SHA-256 metadata and length. Artifactory uses serialized promotion instead, with head-cache rules configured on the server/proxy; it does not claim conditional-PUT support. [S3 PutObject conditions](https://docs.aws.amazon.com/boto3/latest/reference/services/s3/client/put_object.html), [R2 compatibility](https://developers.cloudflare.com/r2/api/s3/api/).

## Publisher release integration

The [catalog development plan](../docs/package-catalog.md) adds shared packaging recipes with two sources: pinned legacy/Maven release artifacts for development and local producer build outputs for eventual CI integration. Both emit the input contract below. The reusable publication workflow exists today; general SDK importers and producer-facing packaging actions remain implementation work.

The producer's build job must finish the platform signing/notarization required by the policy above and its tests before it hands off the payloads. Windows Authenticode signing is deferred; preserve existing upstream signatures where present. The input directory has this shape:

```text
release-input/
  spec.json
  payloads/
    dashboard/...
```

`spec.json` uses the existing `publish` command's specification: publisher, target, season, channel, positive increasing revision, and packages with ID, display name, numeric IFW version, dependencies, and relative payload directory. Supply the complete current component set for this publisher. Independent publishers do not supply each other's payloads.

Create a tar file with clean relative entries (no leading `./`) and upload that file as the same-run artifact:

```yaml
# At the end of the existing successful build/test/sign job:
- name: Package publication input
  run: tar -cf release.tar -C release-input spec.json payloads
- uses: actions/upload-artifact@v4
  with:
    name: installer-linux-x64
    path: release.tar
    if-no-files-found: error
```

Tar preserves executable modes that Actions artifacts otherwise discard. Extraction preserves contained relative symlinks and rejects traversal, escaping/dangling/cyclic links, hardlinks, devices, duplicate entries, and writes below symlinks. macOS signature attributes need the dedicated preservation recipe documented in [real package recipes](../packaging/README.md); generic tar handoff alone does not establish signature preservation. [Artifact permission behavior](https://github.com/actions/upload-artifact#permission-loss).

Add a dependent job to that producer's trusted release workflow. Replace `OWNER/INSTALLER_REPO` and `FULL_40_CHARACTER_COMMIT_SHA` with the published tooling repository and the same reviewed commit in both locations:

```yaml
publish-installer:
  needs: build-test-sign
  permissions:
    contents: read
  uses: OWNER/INSTALLER_REPO/.github/workflows/publisher-release.yml@FULL_40_CHARACTER_COMMIT_SHA
  with:
    tooling_repository: OWNER/INSTALLER_REPO
    tooling_ref: FULL_40_CHARACTER_COMMIT_SHA
    publication_config: deployment/publisher-publications/elastic-linux-x64.json
    artifact_name: installer-linux-x64
    spec_path: spec.json
    initialize: false
  secrets:
    PUBLISHER_SIGNING_KEY: ${{ secrets.PUBLISHER_SIGNING_KEY }}
    TUF_TARGETS_KEY: ${{ secrets.TUF_TARGETS_KEY }}
    TUF_SNAPSHOT_KEY: ${{ secrets.TUF_SNAPSHOT_KEY }}
    TUF_TIMESTAMP_KEY: ${{ secrets.TUF_TIMESTAMP_KEY }}
    S3_ACCESS_KEY_ID: ${{ secrets.S3_ACCESS_KEY_ID }}
    S3_SECRET_ACCESS_KEY: ${{ secrets.S3_SECRET_ACCESS_KEY }}
    S3_SESSION_TOKEN: ${{ secrets.S3_SESSION_TOKEN }}
```

For Artifactory, select its configuration and replace the three S3 secret mappings with `ARTIFACTORY_ACCESS_TOKEN: ${{ secrets.ARTIFACTORY_ACCESS_TOKEN }}`. Keep all four signing-key mappings. The called job uses the caller's `publisher-release` environment. Pass the named secrets explicitly, including when they exist only in that environment. The tooling checkout is explicit because a reusable workflow's default checkout is the caller repository. The workflow downloads only an artifact from the same run, not an arbitrary PR or unrelated workflow. [Reusable workflow secret/environment behavior](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows).

Set `initialize: true` only for intentional first publication. A missing TUF timestamp otherwise fails. Choose a persistent increasing revision counter per publisher/target, generated by the producer workflow; do not reset it when renaming or replacing a workflow. A stable release workflow's `github.run_number` can provide a counter if that workflow is the sole allocator. `run_attempt` is not a release revision. Publication checks the origin head and rejects reused or older revisions.

The job holds `installer-publication-<destination identity>` across generation and publication. It verifies the origin TUF chain and catalog, builds this publisher's complete snapshot, publishes immutable payloads, and publishes a catalog retaining up to eight revisions. R2 uploads directly; Artifactory stages, verifies, and promotes the exact files. Both publish versioned TUF metadata and replace only `tuf/metadata/timestamp.json` last. Old objects remain untouched. Audit artifacts contain identities and metadata versions, never private keys. See [TUF publication and daily renewal](tuf.md).

There is no shared publication job and no cross-repository dispatch credential required. The existing six-hour bundle schedule detects new releases. Deployments may add `package-published` dispatch after a successful head update to reduce that delay; this workflow does not send one. Online updates are available independently of bundle assembly.

## Registry initialization, changes, and renewal

1. Add reviewed bootstrap, approved registry, and storage configuration files. The authority key must match each bootstrap using that workflow; separate authorities need separately scoped jobs/environments.
2. Configure the `registry-authority` secrets and set repository variable `REGISTRY_RENEWAL_ENABLED=true`.
3. Run **Renew TUF registries and archival authorization** manually with `mode=apply`, the desired configuration filename, and `initialize=true` for first publication. This signs the approved JSON. An existing head is still verified and never reset.
4. For a later reviewed publisher/profile/key/policy change, run `mode=apply`, normally with `initialize=false`. Keep the bootstrap unchanged when only the approved publisher list changes.
5. Let the daily scheduled `renew` run maintain online authorization. It reads the current signed registry from the storage origin, verifies it against the bootstrap, and republishes the same configuration when at most three days remain. Defaults are seven days online and indefinite offline authorization under `wpilib-archive-v3`. Omit `offline_days` from publication configuration for this policy. When the registry record is not due, the job still renews all three online TUF roles without changing that record.

Renewal derives the next revision from the verified head, rather than from GitHub's workflow counter or a checked-in number. It can recover after online expiry while retaining revision history. It skips already occupied immutable revision paths from interrupted publication, including Artifactory staging-only revisions; occupied revision numbers are skipped without adopting their contents. A manual `apply` is the only operation that reads `approved_registry`; the scheduled path cannot accidentally restore stale contents from that file.

New signed registry revisions are discovered by clients automatically. Existing bundles retain their authority envelope, revision, hash, and archival policy. Bundles using `wpilib-archive-v3` require no offline renewal. Offline use never alters a client's cached online floor. The bundle job needs only its bundle key and the public bootstrap.

The online client and authority renewal helper authenticate the registry through TUF, independently of the archival `public_key` in an old bootstrap. To rotate the archival authority signer, replace `REGISTRY_SIGNING_KEY` and run renewal. A changed signer causes a new record revision even when renewal is not otherwise due; the three TUF role secrets authorize publication as usual. Existing online clients need no new archival pin. New offline bundles need a matching trusted bootstrap and a download scope whose page/upgrade baseline uses that pin. Preserve the old installer/bootstrap and media. See [separate online and archival authority](tuf.md#separate-online-and-archival-authority).

## Failure recovery and limits

- Failed payload uploads or promotions never advance a publisher's TUF timestamp. R2 uses conditional writes; Artifactory uses one authorized serialized writer and checks for an unexpected head change immediately before replacement. A timeout during the final head write can have an indeterminate outcome: inspect the live head before retrying. Rerun registry renewal to read the current head and skip abandoned revisions.
- Identical immutable bytes can be uploaded again, but different bytes at an existing path fail. Publisher retries may need a new revision because rebuilding an archive can change its bytes, and a staged signed manifest reserves its revision. Allocate a higher revision/new release run; never delete or overwrite the old revision to force a retry. Successful duplicate publisher revisions are also rejected explicitly.
- S3 accepts only `NoSuchKey` as absence. Artifactory checks both repositories exist and are readable before accepting individual artifact 404s. Permission errors, malformed metadata, signature failures, redirects, and transport errors fail closed. First initialization is explicit, not automatic error recovery.
- Monitor authority expiry and scheduled-job failures. Public repositories can have schedules disabled after inactivity; restore the job or manually renew before clients' authorization expires. [GitHub schedule behavior](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows).
- The offline bundle workflow requires Windows, macOS, and Linux native offline lifecycle gates plus validation of each exact candidate on its matching host before publication. Preparation signs a frozen candidate without remote writes; the publish job requires a matching report and unchanged upgrade baseline. Native jobs receive no signing/storage secrets; only preparation receives the bundle key. See its deployment guide for artifact handoff, platform coverage, and live-host setup.
- Storage behavior is covered by S3 SDK and Artifactory REST contract tests, failure simulations, and native Qt publication tests. Smoke-test a real destination and its public URL mapping before live releases. The native fixture workflows run in GitHub Actions without production signing/storage secrets. This checkout has not published releases to AWS, R2, or Artifactory.
- TUF online verification, long root-history catch-up, and online continuity across archival-authority rotation are implemented. Metadata signing does not implement platform code signing, emergency recovery, distribution of replacement offline trust pins, withdrawal administration, or a signing service. Online CI keys and authoritative origin state remain trusted publishing infrastructure; protect them independently from the public delivery mirror.
