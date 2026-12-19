# Package catalog — approved design and release scope

All **24 first-release components** now have locked alpha-8 inputs and shared recipes, composed by `tools/prepare_coordinated_release.py` from [the release catalog](../packaging/release-composition.json). Combined native checkpoints cover all four supported targets; see [production readiness](production-readiness.md#established-capabilities) for exact revisions and limits. Production activation, final signed-artifact acceptance and producer rollout remain separate from recipe implementation.

**Status: catalog design approved on 2026-11-30; first-release recipes implemented, production release not approved.** Component boundaries, publisher ownership and profile defaults are accepted with the first-release workload refinements below. Concrete release versions and compatibility constraints come from the recipe locks and composed catalog. The [machine-readable companion](package-catalog-draft.json) retains its historical filename and remains design data, not a deployable registry or publisher specification.

The full design has **28 component IDs across 9 publishers**, and 9 profiles. The [first release milestone](production-readiness.md#first-release-milestone) covers the current WPILibInstaller-Avalonia components: Java/C++ development, editor support, seven tools, bundled Romi/XRP support and all four existing documentation components, including Python API docs. It defers `org.robotpy.python`, `org.robotpy.sdk`, `org.robotpy.deploy` and `org.wpilib.vscode.python`, plus the `python` and `python-cli` profiles. This leaves **24 first-release components and 7 profiles across 9 publishers**; `robotpy` supplies documentation only. Individual Maven artifacts, wheels, shared libraries and VSIX dependencies belong in each recipe's locked closure.

Controller scope is decided: **Systemcore only; roboRIO support is out of scope.** Romi/XRP support remains optional for users but is part of first-release component coverage. Systemcore package availability still requires release-specific validation; RobotPy deployment is a later milestone.

## Accepted catalog decisions

| Decision | Accepted design | Implementation / acceptance follow-up |
| --- | --- | --- |
| SDK granularity | Shared SDK data, Java SDK and C++ SDK; separate GradleRIO, Gradle and JDK | Enables language selection without turning Maven into an installer package registry. Shared-coordinate ownership is enforced by the composed catalog and recipe checks. |
| Editor granularity | VS Code, WPILib extension, and C++/Java/Python extension sets | Supports command-line-only installations and different editor release schedules. A language extension set is a tested group, not every VSIX separately. |
| Tools | Seven individually selectable desktop applications, with private app runtime dependencies | Tools-only does not automatically install a JDK, SDK, editor or compiler. Verify actual upstream linkage before claiming that independence for every tool/version. |
| Default workloads | Independent Java, C++ and Tools selections, all enabled initially; language selections include their editor support, guide and language API docs, while Tools selects all seven applications | The guided wizard hides package details under Advanced selection. Language profiles no longer implicitly select tools, so deselecting Tools has a clear effect. Shared dependencies are included once. |
| RobotPy | Standalone Python, one host SDK/tool closure, and one controller deployment asset closure, deferred beyond the first release | Existing Python API documentation remains in the first release without any Python workload dependency. |
| Controller scope (decided) | Systemcore only, with one Systemcore cross-toolchain component | Compiler/sysroot, deployment runtimes and SDK artifacts must match the selected Systemcore release and ABI. |
| Documentation | Four independent optional components | Can be read without installing SDKs; full offline platform bundles still contain them. |
| Publishers | Producer-aligned feeds plus one distribution-maintenance feed for curated third-party runtimes/editor assets | Nine-feed topology accepted; publication/renewal ownership and compatibility-search capacity still need operational validation. |

Implement importers and producer actions against these approved boundaries. Concrete versions, sizes, monotonic version mapping and release-specific ABI constraints still require locked inputs and acceptance; they are not implied by catalog approval.

## Scope and evidence

The first-release component and fixed-root reference is the tracked current local
WPILibInstaller-Avalonia source at `a752f62048802c9e466e11d9d1fbe41f7c5b74d3`
(`2027_beta1`). `scripts/maven.gradle` includes the five native tools, Romi/XRP and
the four documentation sets; `scripts/vscode.gradle` includes WPILib, C++ and Java
extensions; the dashboard, JDK, Gradle, toolchain and wrapper recipes complete the
inventory. `WPILibInstaller.Common/Utils/InstallerResources.cs` defines the approved
root rules. See the [milestone contract](production-readiness.md#first-release-milestone)
for exact scope and roots. The `2027_beta1` source configuration is unreleased.
The selected testing baseline is **released `v2027.0.0-alpha-8`**. Generate the lower-version SDK cohort from current recipes. Audit baseline/current-scope differences and lock any additional
inputs; this does not claim beta-1 artifact availability or equivalence.

The earlier inspected legacy source is [`WPILibInstaller-Avalonia` at `66733df`](https://github.com/PeterJohnson/WPILibInstaller-Avalonia/tree/66733df2c2953821a29b43ee8e5b90db4331ac16). Its `scripts/versions.gradle` and `gradleriobase/build.gradle` describe a 2027 alpha/Systemcore setup. It is historical source-inventory evidence; the selected released artifact baseline is alpha-8. Import only artifacts compatible with that Systemcore release. Exclude roboRIO-specific toolchains, libraries and deployment assets; obtain missing Systemcore inputs from locked Maven/upstream or producer outputs.

Relevant source inventory includes [`scripts/maven.gradle`](https://github.com/PeterJohnson/WPILibInstaller-Avalonia/blob/66733df2c2953821a29b43ee8e5b90db4331ac16/scripts/maven.gradle), [`scripts/vscode.gradle`](https://github.com/PeterJohnson/WPILibInstaller-Avalonia/blob/66733df2c2953821a29b43ee8e5b90db4331ac16/scripts/vscode.gradle), `scripts/{jdk,toolchain,gradlew,tools,vars}.gradle`, `gradleriobase/build.gradle`, and the archive/tool/editor/shortcut services. This identifies the five native WPILib tools, two independent dashboards, build closure, editor extensions and setup operations; final release locks remain authoritative for exact contents.

The official [installation guide](https://docs.wpilib.org/en/latest/docs/zero-to-robot/step-2/wpilib-setup.html) corroborates the current seven-tool selection and separates native desktop simulation prerequisites from the robot cross toolchain. The draft deliberately changes the legacy tools-only JDK default to explicit runtime dependencies. The [WPILib extension manifest](https://raw.githubusercontent.com/wpilibsuite/vscode-wpilib/main/vscode-wpilib/package.json) declares a VS Code engine requirement; recipe locks must inspect the actual selected VSIX and all extension dependencies. These moving references were consulted on 2026-11-27, not pinned as release inputs.

RobotPy's [deployment implementation notes](https://robotpy.readthedocs.io/en/latest/dev/deploy.html) distinguish host commands from controller runtime and wheel caches. This motivates separate host and controller asset components. Their exact release-specific wheel lists, controller support and cache integration still need validation.

## Dependency notation and platform policy

Every dependency in the tables is a **direct required component** for the Systemcore catalog. Profiles select root components and automatically include their transitive dependencies. A profile is not an installed package. Documentation and applications appearing together in a profile do not acquire hard dependencies on one another.

- `same-sdk-release` / `same-robotpy-release`: release-cohort equality or an explicitly approved compatibility relation, including partial upgrades against already-installed versions.
- `tested-sdk-build-pair`: an approved SDK/GradleRIO combination, not arbitrary newer GradleRIO.
- `tested-controller-abi`: compatible controller OS/architecture, compiler/runtime ABI and SDK release.
- `python-abi`: the supported CPython ABI/platform and runtime range, not simply “Python newer than X.”
- `tested-compatible`: a reviewed consumer/runtime or editor engine range; exact bounds come from locked artifacts and native tests.

**The symbolic names above still require concrete release-specific constraints.** The [implemented dependency contract](package-dependencies.md) accepts exact versions and inclusive-minimum/exclusive-maximum ranges, as well as historical minimum strings. It validates partial upgrades against all installed packages. The first-release recipes pin their tested closures and enforce concrete constraints during composition and client planning; symbolic constraints for deferred components still need release-specific bounds and functional acceptance. Named cohorts are not wire syntax. Merely publishing components in one repository snapshot does not make arbitrary partial upgrades compatible.

Intended host targets are Windows x64, Linux x64, macOS x64 and macOS ARM64. Every package needs a validated host/Systemcore availability matrix before entering a real registry. Windows/Linux ARM are future targets, not implied by legacy download URLs. Platform-independent material can have identical payloads across host feeds. The default browser bundle contains the complete latest-compatible catalog for one host, season and Systemcore release context, not all hosts or old releases; install profiles select a subset from it.

Paths below describe ownership boundaries within the [approved fixed seasonal roots](production-readiness.md#fixed-installation-roots). Relative payload layouts still require integration with existing consumers. `maven/<...>/` denotes disjoint explicit coordinate/file sets, never ownership of the entire shared directory. Existing real dashboard IDs and `tools/elastic` / `tools/advantagescope` paths are retained. New layouts require compatibility adapters where existing tools expect legacy locations; catalog approval does not establish editor, launcher or tool-discovery compatibility.

## Component catalog

All entries are first-release components except the explicitly deferred Python
editor support and three RobotPy workload packages. Python API documentation is
included. The JSON companion records each entry's `release_scope`.

### Build and SDK

| Package ID / name | Contents and proposed ownership | Direct dependencies | Publisher / development input |
| --- | --- | --- | --- |
| `org.wpilib.jdk`<br>Java JDK | Full pinned JDK, including compiler and runtime; used by Java and Gradle-based C++ builds.<br>**Paths:** `jdk/ (versioned physical backing recommended)` | None | `distribution`<br>Legacy JDK payload or locked vendor archive |
| `org.wpilib.gradle`<br>Gradle distribution | Pinned Gradle distribution plus wrapper bootstrap archive/cache seed; not project build outputs or user caches.<br>**Paths:** `gradle/distributions/; managed wrapper seed` | `org.wpilib.jdk` (tested-compatible) | `distribution`<br>Legacy Gradle ZIP or locked upstream distribution |
| `org.wpilib.build`<br>GradleRIO build support | GradleRIO, plugin markers, build/deploy plugins and transitive Maven/POM closure; owns coordinates also used by SDK packages when shared.<br>**Paths:** `maven/<explicit build-support coordinates>/; build-support/` | `org.wpilib.gradle` (tested-compatible) | `gradlerio`<br>Legacy build closure or locked GradleRIO/Maven artifacts |
| `org.wpilib.sdk.common`<br>Shared WPILib SDK data | Shared SDK Maven coordinates, native/JNI and simulation dependencies used by both languages, common vendor descriptors and season data; excludes build-owned coordinates and tool executables.<br>**Paths:** `maven/<explicit common coordinates>/; vendordeps/<core descriptors>/; sdk/common/` | `org.wpilib.build` (tested-sdk-build-pair) | `core`<br>Legacy Maven/resources or locked allwpilib/Maven closure |
| `org.wpilib.java`<br>WPILib Java SDK | Java API artifacts, annotation processing, test dependencies, language-specific examples/template inputs and sources/Javadocs used by the IDE; full selected-host/controller closure, including controller JVM deployment assets if required by the selected release deployment model.<br>**Paths:** `maven/<explicit Java-only coordinates>/; sdk/java/` | `org.wpilib.sdk.common` (same-sdk-release) | `core`<br>Legacy payload or allwpilib/Maven Java outputs |
| `org.wpilib.cpp`<br>WPILib C++ SDK | C++ headers/libraries, sources, native test dependencies, example/template inputs, host simulation and controller build variants.<br>**Paths:** `maven/<explicit C++-only coordinates>/; sdk/cpp/` | `org.wpilib.sdk.common` (same-sdk-release)<br>`org.wpilib.toolchain.systemcore` (tested-controller-abi) | `core`<br>Legacy payload or allwpilib/Maven C++ outputs |
| `org.wpilib.toolchain.systemcore`<br>Systemcore cross toolchain | Host-executed compiler, linker, debugger and sysroot for the selected Systemcore release; not a desktop compiler.<br>**Paths:** `toolchains/systemcore/ (legacy layout compatibility mapping required)` | None | `toolchains`<br>Pinned legacy toolchain or matching opensdk release |

### Optional training support

| Package ID / name | Contents and proposed ownership | Direct dependencies | Publisher / development input |
| --- | --- | --- | --- |
| `org.wpilib.support.romi`<br>Romi support | Bundled Romi Java/C++ artifacts and vendor descriptor, with required host simulation pieces. Data for either selected language, not another full SDK.<br>**Paths:** `maven/<Romi coordinates>/; vendordeps/Romi*` | `org.wpilib.sdk.common` (same-sdk-release) | `core`<br>Legacy artifacts or matching allwpilib/Maven outputs |
| `org.wpilib.support.xrp`<br>XRP support | Bundled XRP Java/C++ artifacts and vendor descriptor, with required simulation client. Python bindings are a separate RobotPy closure decision.<br>**Paths:** `maven/<XRP coordinates>/; vendordeps/XRP*` | `org.wpilib.sdk.common` (same-sdk-release) | `core`<br>Legacy artifacts or matching allwpilib/Maven outputs |

### Editor

| Package ID / name | Contents and proposed ownership | Direct dependencies | Publisher / development input |
| --- | --- | --- | --- |
| `org.wpilib.vscode`<br>Managed VS Code | Dedicated portable editor and bundled editor runtime; no dependency on Java/C++/Python SDKs.<br>**Paths:** `vscode/; dedicated writable editor user-data location excluded from payload ownership` | None | `distribution`<br>Legacy separate editor download or locked official portable archive |
| `org.wpilib.vscode.wpilib`<br>WPILib VS Code extension | WPILib VSIX and its embedded templates/examples/resources; future update discovery and language-aware integration.<br>**Paths:** `extensions/wpilibsuite.vscode-wpilib/; vsCodeExtensions/<WPILib VSIX>` | `org.wpilib.vscode` (tested-compatible) | `vscode-wpilib`<br>Pinned release VSIX or signed/tested producer output |
| `org.wpilib.vscode.cpp`<br>C++ editor support | Pinned C/C++ extension and its offline language/debugger dependencies.<br>**Paths:** `extensions/<C++ extension IDs>/; vsCodeExtensions/<C++ VSIXs>` | `org.wpilib.vscode` (tested-compatible) | `distribution`<br>Locked legacy VSIX or upstream VSIX closure |
| `org.wpilib.vscode.java`<br>Java editor support | Pinned Java language, debugger and dependency-view extensions with complete offline dependencies.<br>**Paths:** `extensions/<Java extension IDs>/; vsCodeExtensions/<Java VSIXs>` | `org.wpilib.vscode` (tested-compatible)<br>`org.wpilib.jdk` (tested-compatible) | `distribution`<br>Locked legacy VSIX set or upstream closure |
| `org.wpilib.vscode.python`<br>Python editor support (deferred) | Pinned Python editing/debugging extension closure. Exact extension set and offline language-server redistribution need review.<br>**Paths:** `extensions/<Python extension IDs>/; vsCodeExtensions/<Python VSIXs>` | `org.wpilib.vscode` (tested-compatible) | `distribution`<br>Locked upstream VSIX closure; new recipe |

### Desktop tools

| Package ID / name | Contents and proposed ownership | Direct dependencies | Publisher / development input |
| --- | --- | --- | --- |
| `org.wpilib.glass`<br>Glass | Glass executable and private native/runtime resources; Windows app-local runtime libraries where required. No Gradle or SDK needed to launch.<br>**Paths:** `tools/glass/; per-tool launch descriptor` | None | `core`<br>Legacy tools/artifacts or matching allwpilib/Maven native release |
| `org.wpilib.outlineviewer`<br>OutlineViewer | OutlineViewer executable and private native/runtime resources; Windows app-local runtime libraries where required. No Gradle or SDK needed to launch.<br>**Paths:** `tools/outlineviewer/; per-tool launch descriptor` | None | `core`<br>Legacy tools/artifacts or matching allwpilib/Maven native release |
| `org.wpilib.sysid`<br>SysId | SysId executable and private native/runtime resources; Windows app-local runtime libraries where required. No Gradle or SDK needed to launch.<br>**Paths:** `tools/sysid/; per-tool launch descriptor` | None | `core`<br>Legacy tools/artifacts or matching allwpilib/Maven native release |
| `org.wpilib.datalogtool`<br>Data Log Tool | Data Log Tool executable and private native/runtime resources; Windows app-local runtime libraries where required. No Gradle or SDK needed to launch.<br>**Paths:** `tools/datalogtool/; per-tool launch descriptor` | None | `core`<br>Legacy tools/artifacts or matching allwpilib/Maven native release |
| `org.wpilib.wpical`<br>WPIcal | WPIcal executable and private native/runtime resources; Windows app-local runtime libraries where required. No Gradle or SDK needed to launch.<br>**Paths:** `tools/wpical/; per-tool launch descriptor` | None | `core`<br>Legacy tools/artifacts or matching allwpilib/Maven native release |
| `org.wpilib.elastic`<br>Elastic | Complete official WPILib application distribution and its bundled runtime, resources and licenses.<br>**Paths:** `tools/elastic/; licenses/elastic/` | None | `elastic`<br>Existing pinned upstream adapter, then producer release output |
| `org.wpilib.advantagescope`<br>AdvantageScope | Complete official WPILib application distribution and its bundled runtime, resources and licenses.<br>**Paths:** `tools/advantagescope/; licenses/advantagescope/` | None | `advantagescope`<br>Existing pinned upstream adapter, then producer release output |

### RobotPy (deferred beyond the first release)

| Package ID / name | Contents and proposed ownership | Direct dependencies | Publisher / development input |
| --- | --- | --- | --- |
| `org.robotpy.python`<br>Standalone Python | Supported relocatable CPython, standard library, packaging/bootstrap tools and required private native libraries. No system Python dependency.<br>**Paths:** `robotpy/python/ (ABI/version-specific backing)` | None | `robotpy`<br>Locked standalone Python distribution or RobotPy-provided runtime |
| `org.robotpy.sdk`<br>RobotPy host SDK and tools | One coherent host wheel closure: WPILib bindings, commands, CLI/deployer, tests/pyfrc, simulation and required native dependencies; locked baseline wheelhouse and managed seed environment. No arbitrary project extras.<br>**Paths:** `robotpy/host-wheels/; robotpy/sdk/; generated project venvs excluded` | `org.robotpy.python` (python-abi) | `robotpy`<br>Pinned RobotPy host wheels or producer outputs |
| `org.robotpy.deploy`<br>RobotPy controller deployment assets | Offline Systemcore Python/runtime archive and controller wheel closure, matched to the host SDK. Host deploy command lives in SDK; this component supplies robot-side assets.<br>**Paths:** `robotpy/target/systemcore/; pip_cache/pkg_cache compatibility mapping` | `org.robotpy.sdk` (same-robotpy-release) | `robotpy`<br>Pinned target runtime and wheels or RobotPy producer outputs |

### Documentation

| Package ID / name | Contents and proposed ownership | Direct dependencies | Publisher / development input |
| --- | --- | --- | --- |
| `org.wpilib.docs.guide`<br>WPILib user guide | Offline WPILib documentation site, images and local search assets; no SDK dependency.<br>**Paths:** `documentation/guide/` | None | `frc-docs`<br>Pinned legacy docs archive or docs CI output |
| `org.wpilib.docs.java`<br>Java API reference | Offline rendered Java API reference; source/Javadoc artifacts needed for IDE navigation remain with the SDK.<br>**Paths:** `documentation/java/` | None | `core`<br>Legacy docs or allwpilib documentation ZIP |
| `org.wpilib.docs.cpp`<br>C++ API reference | Offline rendered C++ API reference; source headers remain with the SDK.<br>**Paths:** `documentation/cpp/` | None | `core`<br>Legacy docs or allwpilib documentation ZIP |
| `org.wpilib.docs.python`<br>Python API reference | Offline RobotPy API reference; no Python runtime needed to read it.<br>**Paths:** `documentation/python/` | None | `robotpy`<br>Pinned docs archive or RobotPy docs output |

## Profiles and dependency closure

These are accepted default selections, not hard coupling between tools and SDKs. The common seven-tool set is Glass, OutlineViewer, SysId, Data Log Tool, WPIcal, Elastic and AdvantageScope. The initial wizard uses `java`, `cpp` and `tools` as independent workload selections, all selected by default. Maintenance uses the same controls initialized from installed inventory, including partial workloads and custom packages. Their union deduplicates shared dependencies. Package-level customization is available under Advanced selection; the other first-release catalog profiles remain available for advanced use. Future Python profiles are deferred.

| Profile | Explicit selection | Automatic requirements | Components after closure |
| --- | --- | --- | ---: |
| C++ development | C++ SDK, WPILib/C++ editor support, guide and C++ API docs | Shared SDK, GradleRIO support, Gradle, JDK, Systemcore toolchain, VS Code | 11 |
| Java development | Java SDK, WPILib/Java editor support, guide and Java API docs | Shared SDK, GradleRIO support, Gradle, JDK, VS Code; no C++ cross toolchain | 10 |
| Python development (deferred) | RobotPy deployment assets, WPILib/Python editor support, seven tools, guide and Python API docs | RobotPy host SDK, standalone Python, VS Code; no Java/Gradle/C++ toolchain | 15 |
| Tools only | Seven tools | Only private dependencies inside their payloads | 7 |
| C++ SDK without editor | C++ SDK | Shared SDK, GradleRIO support, Gradle, JDK, Systemcore toolchain | 6 |
| Java SDK without editor | Java SDK | Shared SDK, GradleRIO support, Gradle, JDK | 5 |
| Python SDK without editor (deferred) | RobotPy deployment assets | RobotPy host SDK and Python | 3 |
| Offline documentation | Guide and all three API references | None | 4 |
| All first-release components | Every first-release component for this host/Systemcore release, including Romi/XRP and Python API docs; no Python workload | The Systemcore toolchain | 24 |

Counts are graph checks of the catalog design, not counts of validated release artifacts. A real feed may expose only the subset validated for its host and Systemcore release; omit profiles that cannot be fully satisfied. Profile combinations are unions, so Java+C++ share the JDK, build support and common SDK. Selecting all three initial workloads produces 21 components; the advanced full selection additionally includes Romi, XRP and Python API docs. Each language can be installed without the editor via the corresponding advanced profile. A project choosing a different JDK/Python installation is a future provider/override feature; the default package graph does not rely on system installations.

The WPILib VS Code extension is selected for all language profiles for common tooling and future installer update discovery. Its Python integration and behavior when Java/C++ packages are absent need acceptance; if that cannot be supported, the Python profile must omit it or use a separate lightweight integration. Optional language actions should explain missing SDKs rather than silently downloading unselected packages.

This diagram summarizes required edges; the JSON/tables contain the full graph and constraint annotations:

```mermaid
flowchart TD
  Java[Java SDK] --> Common[Shared SDK]
  Cpp[C++ SDK] --> Common
  Common --> Build[GradleRIO build support]
  Build --> Gradle[Gradle distribution]
  Gradle --> JDK[JDK]
  Cpp --> Cross[Systemcore cross toolchain]
  Romi[Romi support] --> Common
  XRP[XRP support] --> Common
  WPIVS[WPILib extension] --> Editor[VS Code]
  CppVS[C++ editor set] --> Editor
  JavaVS[Java editor set] --> Editor
  JavaVS --> JDK
  PyVS[Python editor set] --> Editor
  Deploy[RobotPy controller assets] --> PySDK[RobotPy host SDK]
  PySDK --> Python[Standalone Python]
  Tools[Seven independent tools: no SDK edges]
  Docs[Four independent documentation packages]
```

## Contents that must not fall between package boundaries

| Legacy/input family | Proposed owner or handling |
| --- | --- |
| WPILib shared utilities, math, networking, HAL, CameraServer/cscore, ntcore, AprilTag, native/JNI dependencies, bundled third-party libraries | Assign each locked Maven coordinate once to build support, shared SDK, Java or C++ according to its consumers. Include debug/release and host/controller variants required by approved examples; do not split every library into an installer component. |
| Command frameworks and core vendor JSON | Language binaries in Java/C++ (or shared if actually common), descriptors in shared SDK. Include the command-framework generations present in the selected season; do not introduce unavailable generations into old baselines. |
| POMs, parents/BOMs, Gradle module/Ivy metadata, plugin markers, wrapper archive, unit-test dependencies | Part of the owning complete build/SDK closure. A clean offline build must prove completeness; a set of top-level JARs is insufficient. |
| Sources, Javadocs, headers, templates/examples | IDE-consumed artifacts stay with their SDK or VSIX owner. The separate docs components hold rendered sites. Embedded VSIX examples are not copied into a second component at the same installed path. |
| Simulation GUI, driver-station simulation and websocket/XRP modules | Include required host simulation artifacts in the SDK closure; these do not install FIRST Driver Station or a native host compiler. Training-specific artifacts may belong to Romi/XRP after exact ownership analysis. |
| Windows MSVC app runtime DLLs | App-local in each native application payload or its existing bundled closure; avoid a machine-wide redistributable installer dependency by default. Measure duplication before considering a new shared runtime package. Compiler/build tools remain external. |
| MavenMetaDataFixer, ToolsUpdater, old installer/shortcut binaries | Packaging-time transformations or new reviewed client integration; do not ship the old installer/updater stack as a hidden runtime dependency. |
| `tools.json`, launch wrappers, icons, `wpilibvars`, editor settings, shortcuts | Per-package static descriptors/assets; a single client integration owner reconciles shared generated indexes/settings and removes only its own entries. Global integration is not a fake `org.wpilib.runtime` dependency of every package. |
| User Gradle caches, editor profiles/extensions, Python virtualenvs, robot projects and downloaded project extras | User/generated state, separate from immutable payload ownership. Seed scoped caches/managed environments without claiming ownership of unrelated user files. Explicit cleanup policy is still needed. |
| AdvantageScope Linux AppArmor support and macOS signing/xattrs | Preserve upstream metadata; audit any machine policy changes as an explicit OS integration operation with privilege and undo rules. A payload-only recipe does not establish that the app launches correctly. |

Maven ownership must be resolved before packaging: the build-support component owns its entire plugin closure; SDK packages exclude identical coordinate files already owned there and depend on build support. Shared SDK owns the remaining intersection of Java/C++ needs; language packages own the residuals. If this produces a circular dependency or incompatible shared coordinate versions, revise the split or isolate repositories; do not accept duplicate ownership or overwrite files. Generated Maven indexes need one reconciliation owner, not conflicting publisher scripts.

For Python, `org.robotpy.sdk` owns the complete host wheel set, including the deploy CLI and its host dependencies. `org.robotpy.deploy` owns only controller runtime/wheel assets; host and target wheels live in different trees even when their project names match. Prefer package-owned immutable seed content and project-specific environments over allowing pip to overwrite Qt-owned files. Native wheel ABI/platform tags and standalone Python redistribution/support must be checked. Vendor/project-specific requirements require their own locked extension bundles or a separate sync/export operation and are not covered by the baseline's offline guarantee.

Application recipes must also inventory first-run downloads (for example dashboard asset libraries). Include everything required for the promised baseline in locked payloads, or declare the feature/download outside that offline guarantee. Existing installer lifecycle checks do not establish full application functionality offline.

## Publisher and CI ownership

| Publisher | Components / eventual writer | Development source strategy |
| --- | --- | --- |
| `core` | Shared SDK, Java/C++, Romi/XRP, five WPILib native tools, Java/C++ API docs; allwpilib release CI | Partition allwpilib Maven artifacts using the same recipes. |
| `gradlerio` | Build-support closure; GradleRIO release CI | Resolve and lock the release's actual plugin/deployment closure. |
| `toolchains` | Controller cross compiler/sysroot package for the feed; owning toolchain release CI | Extract the pinned upstream toolchain distribution. If two independent owners emerge, separate their feeds before activation. |
| `distribution` | JDK, Gradle, managed VS Code, curated C++/Java/Python editor sets; distribution-maintenance CI | Locked third-party archives/VSIX sets; a complete snapshot is composed by one workflow owner. Components may update independently, but all current component definitions must remain in its publication input. |
| `vscode-wpilib` | WPILib extension; extension release CI | Existing release VSIX initially, local build output later. |
| `frc-docs` | User guide; docs CI | Pinned offline archive initially, versioned docs output later. |
| `robotpy` | Python API docs in the first release; runtime, host SDK and controller assets deferred; coordinated RobotPy release assembly | Pinned upstream runtime/wheels/docs, then producer artifacts. This publisher composes its own multi-repository inputs. |
| `elastic` | Elastic; its release CI | Existing real release adapter, then direct signed producer output. |
| `advantagescope` | AdvantageScope; its release CI | Existing real release adapter, then direct signed producer output. |

Every row is an independent TUF repository with its own publication/renewal owner, using the existing signing/storage handoff. Only the authority changes the registry/profiles; only the offline assembler gathers a cross-publisher platform set. A publisher CI run must provide its complete current component set, even if one component changed. There is no cross-project release lock or shared publication job for Elastic/AdvantageScope.

The nine-publisher topology is approved, but its capacity still needs acceptance. Current selection searches at most eight revisions per publisher and 4,096 combinations, and requires every configured repository for a complete authenticated view. Exercise the approved graph with realistic release histories and unavailable feeds before deployment; revise the design explicitly if acceptance reveals a capacity problem. Do not simply enlarge limits or weaken verification. A target-specific registry must omit unavailable components/profiles deliberately, rather than silently publish an incomplete bundle. For the first release, the `robotpy` feed contains only Python API documentation, and the distribution feed omits Python editor support.

## Version, upgrade and uninstall policy

- Keep original upstream versions and source identities in provenance. Installer component versions must increase when payload/recipe content changes, including repacks of unchanged upstream releases. Where an upstream three-part version fits, a fourth packaging revision is a candidate convention. Four-part upstream versions, pre-releases and build metadata require an explicit monotonic mapping; the current client accepts at most four numeric parts. Do not truncate or compare SemVer/Python versions as if they were already IFW versions.
- Shared SDK/Java/C++ partial updates must leave the installed set compatible. A new common SDK must not strand an old installed language SDK. Offer a complete required upgrade set or refuse the plan. Cross-publisher availability and exact/range constraints must apply during offline assembly and installed-state planning.
- JDK feature lines, Python ABIs and controller toolchain ABIs need compatibility boundaries. The accepted design uses one approved runtime per season and does not promise general provider resolution. Lock and test the concrete JDK/Systemcore combinations; Python runtime/ABI work is deferred with RobotPy workloads.
- Removing an SDK must not remove independent tools/docs; removing a runtime or common SDK still needed by retained packages must be rejected or present an explicit dependent-removal plan. Do not automatically remove dependencies that users explicitly selected. The client distinguishes explicit choices from required dependencies within a plan and rejects removal of dependencies still needed by retained packages. Persisted install intent and automatic orphan cleanup are separate future work.
- Removing every component should lead to the separately reviewed full-uninstall flow: optional retained caches/user configuration, safe self-removal and OS uninstall integration. Current package removal intentionally retains the manager and caches; this catalog does not silently change that policy.

## Outside the baseline, and release inventory follow-up

| Item | Proposed treatment |
| --- | --- |
| FIRST/NI Driver Station, game tools, robot imaging software, radio tools, LabVIEW | External products/workflows for now; no fabricated cross-platform packages or automatic redistribution. A future authorized publisher can add supported packages. |
| Visual Studio desktop C++ tools, Xcode/command-line tools, Linux desktop compiler and platform SDKs | Explicit external prerequisites for applicable native desktop build/simulation features. The installer itself remains self-contained; that does not make every SDK capability independent of host development tools. Review standalone Linux host compiler packaging separately if desired. |
| Arbitrary Java/C++ vendordeps, Python vendor wheels, PathPlanner/Choreo/other separately released apps | Future opt-in publisher/extension catalogs, each with an owner, complete offline closure and licensing/acceptance. Do not imply all community packages are included. |
| Older Java tools (e.g. SmartDashboard, Shuffleboard, RobotBuilder, PathWeaver or team-number utilities) | Conditional legacy-import inventory, not claimed present in the inspected 2027 source. If the chosen last-release baseline includes them and preservation is required, add explicit rows with real runtime dependencies before implementation; do not silently drop or resurrect retired tools. |
| RobotPy optional utilities, vendor support and Romi/XRP Python extensions | Resolve the chosen RobotPy baseline's supported defaults first. Add separate aggregate optional packages only when there is a useful user-facing boundary and a complete tested wheel closure. |
| Package sizes and exact versions | Produce from the locked release inventory. No estimates are asserted in this review draft. |

The testing basis is released alpha-8, with a generated lower-version SDK cohort for manager upgrades. Require removal of an existing same-root legacy installation before a fresh install; in-place legacy migration is outside this milestone. Remaining release inputs include final shipping version/channel and operational publisher/signing ownership; concrete ABI/dependency constraints and version mapping must be derived and validated from the locks. Fixed root rules, component boundaries, workload defaults and publisher topology are settled. Fixed-root integration, legacy conflict detection and guided installation/maintenance are implemented; final-artifact and manual acceptance remain required. RobotPy runtime choices and extras belong to a later milestone and do not block the first release. Continue shared recipe/import/producer paths and acceptance as described in the [catalog implementation plan](package-catalog.md).
