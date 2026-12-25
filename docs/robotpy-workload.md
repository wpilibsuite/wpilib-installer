# Python (RobotPy) workload

**Beta 1 development catalog.** See the [project commands](../client/README.md#python-robotpy). A student can select
**Python (RobotPy)** alone, install from offline media, create a working robot
project, run tests and simulation, and verify the Systemcore deployment cache
without internet access. Deployment over the robot network still needs
physical acceptance. The computer can start without Python, Java, Gradle or a C++
toolchain. The manager itself stays self-contained.

Keep the [first-release scope](production-readiness.md#first-release-milestone)
and its 24-component checks intact during development. That catalog includes
the Python API reference. The [demo](../tooling/installer_tooling/assets/demo.json)
already has a `python` profile with synthetic packages and a fixture-only
`org.wpilib.runtime` dependency. Use it to test the client separately from the
real RobotPy payloads.

## What users select

On a release that supports Python, show **Java**, **C++**, **Python (RobotPy)**
and **Tools** as independent choices, initially all checked. Keep individual
packages and the editor-free profiles under **Advanced selection**. The same
profiles drive the GUI and `--command install --profile NAME`.

| Selection | Explicit roots | Packages including dependencies |
| --- | --- | ---: |
| `python-cli` | `org.robotpy.deploy` | 3 |
| `python` | `org.robotpy.deploy`, `org.wpilib.vscode.wpilib`, `org.wpilib.vscode.python`, `org.wpilib.docs.guide`, `org.wpilib.docs.python` | 8 |
| Python and Tools | Python plus the seven existing tool roots | 15 |
| All four workloads | Union of the four profiles, counting shared packages once | 26 |
| `full` | Every component, including the existing Romi and XRP packages | 28 |

The seven tool roots belong exclusively to Tools. The `documentation` profile is independent of every SDK.
These counts follow the [design graph](package-catalog-draft.json) with that
change and the expanded `full` profile. Test the exact sets as well as the counts.

## Package contracts

Use the four reserved IDs and the existing [seasonal installation root](production-readiness.md#fixed-installation-roots).
The three RobotPy packages form a chain. A team can also select just the host
SDK in Advanced for simulation.

| Component | Publisher | Owned files under the root | Direct requirement |
| --- | --- | --- | --- |
| `org.robotpy.python` | `robotpy` | Relocatable CPython, standard library, venv and pip bootstrap, private native libraries in `robotpy/python/` | None |
| `org.robotpy.sdk` | `robotpy` | Locked host wheels in `robotpy/host-wheels/`, requirements with hashes, project starter and launch helpers in `robotpy/sdk/` | Exact tested `org.robotpy.python` |
| `org.robotpy.deploy` | `robotpy` | Controller Python archive and target wheels in `robotpy/target/systemcore/{pkg_cache,pip_cache}/` | Exact tested `org.robotpy.sdk` |
| `org.wpilib.vscode.python` | `distribution` | Pinned Python editing, language service and debugger extensions in `extensions/` and `vsCodeExtensions/` | Tested `org.wpilib.vscode` |

Keep the deploy command in the host SDK. Only an explicit user deploy touches a
controller. Keep `org.wpilib.docs.python` in the same RobotPy publisher snapshot
and verify that the API reference matches the selected bindings. Preserve the
existing direct VS Code download or verified offline sidecar flow. A CLI-only
install needs no editor archive.

## Build and qualification

[The expanded manifest](../packaging/release-robotpy.json) binds the original
manifest by SHA-256. It changes the Python documentation and extension inputs
and adds the RobotPy producer to the [28-component composition](../packaging/release-composition-robotpy.json).
Use `--manifest packaging/release-robotpy.json` with
`tools/prepare_coordinated_release.py` and the coordinated release workflow.
Use the same debugger input and other prerequisites as the standard catalog.
The original manifest and bootstrap keep their three-workload defaults.

For a smaller signed development installation, use a fresh directory and the
[normal build tools](../CONTRIBUTING.md). On Linux run the installation check
on Ubuntu 26.04. The native manager must be built against the new bootstrap.

```sh
python tools/check_robotpy_install.py --work build/robotpy-media
python tools/build_client.py --source build/robotpy-media/registry-source.json --ifw .tools/ifw --assets build/robotpy-client/assets --output build/robotpy-client/download
python tools/check_robotpy_install.py --work build/robotpy-media --app build/robotpy-client/download/wpilib-manager
```

The disposable local publisher supplies a second revision to test mismatched
and matched upgrades. Keep its signing keys and fixture store private.
[The package workflow](../.github/workflows/robotpy-packages.yml) also runs
the baseline probe. Only the signed bundle and matching development manager
are needed for a fresh offline install.

The SDK and deployment packages use `2027.1.0.2003` for this revision of
beta 1. The editor and API docs retain their initial beta 1 revision. Reserve
the fourth field's 1000, 2000, 3000 and 4000 ranges for alpha, beta, release
candidate and stable revisions respectively. The runtime uses the CPython
version followed by a packaging revision. Never reuse a version with changed
contents. The input lock binds each host's normalized files and notice counts.
The installer retains the original wheels and VSIX archives. Missing notices
for the WPILib bindings and pytest-reraise are supplemented from their sources.
The signed notice inventory is an input to redistribution review.

Python editor support packages the Open VSX builds of ms-python.python
2026.14.0, ms-python.debugpy 2026.6.0 and detachhead.basedpyright 1.40.3.
The installed Python manifest omits the optional online extension pack.
Revision 4 of the WPILib adapter supplies the RobotPy commands, leaving
existing interpreter settings untouched.

## Acceptance criteria

### 1. Prove the offline inputs first

The [input lock](../packaging/wpilib-robotpy-lock.json) pairs WPILib
`v2027.1-1.0-beta` with [RobotPy 2027.1.0b1](https://pypi.org/project/robotpy/2027.1.0b1/)
and its `commands2` and `sim` extras. The [checker](../tools/check_robotpy.py)
verifies each archive's length and SHA-256, inspects the interpreter architecture,
and resolves the starter's requirements against wheel metadata, including
transitive dependencies, target-specific markers, ABI tags and Python versions.
It never resolves floating versions or builds from source.

| Target | CPython | Wheels | Local evidence |
| --- | --- | ---: | --- |
| Linux x64 | 3.15.3 | 49 | Offline installation, robot test and visible simulation on Ubuntu 26.04. |
| Windows x64 | 3.15.3 | 51 | Static checks including MSVC runtime and colorama. |
| macOS arm64 | 3.15.3 | 49 | Static checks for macOS 14. |
| macOS x64 | 3.15.3 | 49 | Static checks for macOS 14. Uses Intel-compatible bcrypt 5.0.0 and cryptography 48.0.1 wheels. |
| Systemcore | 3.15.1 | 32 | Static checks, deployer cache validation and offline pip dry run using the robot's environment markers. |

**RobotPy requires Ubuntu 26.04 as its Linux x64 baseline.** The beta 1 wheels
require glibc 2.41 because `libMrcLib.so` in `robotpy-native-wpihal` imports
`sched_setattr@GLIBC_2.41`. Ubuntu 26.04 provides glibc 2.43. The
[manager's glibc 2.35 baseline](self-contained-runtime.md) remains unchanged.

The Ubuntu 26.04 test used Xvfb and SDL's software renderer.
The [probe](../tools/robotpy_probe.py) used a fresh virtual environment in a
path with spaces, read-only staged inputs and loopback networking only. It
checked that a robot callback ran while the simulator owned a visible window.
The 1,961 staged entries total about 203 MB, excluding the project, editor,
installed-manager cache and recovery space. Each project has its own runtime
under `.venv/base/python` so editor and command-line bytecode caches stay
outside the signed installation. The local probe does not cover a clean
Desktop, other operating systems or a physical Systemcore.

#### Repeat the dependency checks

From the repository root on Linux x64, use the [development environment](../CONTRIBUTING.md#prerequisites)
and GNU `readelf`. Build the Ubuntu 26.04 image and populate the verified
cache while connected, then repeat with a fresh work directory offline.

```sh
docker build -f tools/containers/native-tools.Dockerfile -t wpilib-native-tools-runtime:26.04 .
python tools/check_robotpy.py --work build/robotpy-inputs --all-hosts --prepare-only
python tools/check_robotpy.py --work build/robotpy-check --all-hosts --offline
python -m unittest -v tests.test_robotpy_packages
```

Omit `--all-hosts` for Linux and Systemcore alone. Both runs must use the same
`--cache` (default `build/upstream-cache`). Inspect `report.json` and `26.04.log`
in the check directory. The probe verifies the container's Ubuntu release and
requires the offline install, deployment cache check, robot test and visible
simulation to pass on the baseline.

When updating the lock, resolve binary wheels per platform using the selected
[standalone Python](https://github.com/astral-sh/python-build-standalone/releases/tag/20261215).
Review pip's installation reports and upstream hashes. Group pins shared by
every platform under `shared`, desktop-only common pins under `hosts` and
universal Mac wheels under `macos`. Keep remaining pins target-specific.
Use the [deployer's runtime](https://github.com/robotpy/robotpy-installer/blob/2027.1.0b1/robotpy_installer/python_runtime.py)
and [Systemcore wheel selection](https://github.com/robotpy/robotpy-installer/blob/2027.1.0b1/robotpy_installer/installer.py)
for the controller. Validate changes with both checks above.

### 2. Deliver a working `python-cli` installation

Extend [the input checker](../tooling/installer_tooling/robotpy_packages.py)
into a publisher recipe. Review redistribution and notices for the runtimes and
wheels. Check [license metadata limits](package-licenses.md), signed manifest
sizes and recovery space. Keep the Linux runtime's case-colliding terminfo
aliases out of the portable payload. Generate file inventories and handoffs
through [producer_recipe.py](../tooling/installer_tooling/producer_recipe.py).
Use the family name `robotpy`. The existing `python` family builds API docs.
Map upstream versions to monotonic numeric component versions and enforce the
[dependency contract](package-dependencies.md) before Qt runs. Exercise these
packages first with a small signed development bundle and the existing manager.
Qt installs immutable files. Neither install nor maintenance runs pip.

Provide one documented project setup helper for both terminal and editor.
Have it locate the bundled interpreter relative to itself and create a
project-local `.venv` on request. Install only locked host wheels with
`--no-index --find-links <host-wheels> --require-hashes --only-binary=:all:`.
Keep bytecode and pip writes out of package-owned trees. Leave system Python,
global PATH, user settings and existing environments alone. Offer explicit
recreation when a project uses an incompatible interpreter or SDK.

Ship a runnable starter with `robot.py`, tests and a pinned `[tool.robotpy]`
section in `pyproject.toml`. [Upstream init](https://github.com/robotpy/robotpy-installer/blob/2027.1.0b1/robotpy_installer/cli_init.py)
alone creates a placeholder. Run `python -m robotpy test` and
`python -m robotpy sim` in the project environment. For deployment, pass
[`deploy --cache-root`](https://github.com/robotpy/robotpy-installer/blob/2027.1.0b1/robotpy_installer/cli_deploy.py)
a private cache view over the installed Systemcore files. The beta deployer
looks up the runtime using the URL basename containing `%2B`. Package ownership
requires the decoded `+` name. The helper copies the archive into a private temporary cache under the expected spelling. Never rely on a warm
[user cache](https://robotpy.readthedocs.io/en/latest/dev/deploy.html).
Report missing project requirements explicitly. Vendor libraries, arbitrary
extras and other controller targets fall outside the initial offline guarantee.

### 3. Add editor support and prove Python works alone

Extend [extension packaging](../tooling/installer_tooling/extension_packages.py)
and [EditorIntegration.cs](../client/core/EditorIntegration.cs) with the
reviewed extension IDs and versions. Verify that the WPILib extension activates
without Java or Gradle. Add Python project creation, interpreter selection,
test, simulation, debug and deploy actions upstream or in the
[versioned adapter](../tooling/installer_tooling/assets/wpilib_editor_adapter.js).
Use the same helper and target cache as the terminal. Respect a user's existing
interpreter choice. Show how to install missing components for partial setups.

Extend the [real editor probe](../tools/editor_probe/test.js) to check the
selected language and tool set. With Python alone, create a project in a path
with spaces, resolve a WPILib symbol, hit a simulation breakpoint and run tests
offline. Repeat with Java and C++ installed and verify their projects still work.

### 4. Integrate the catalog and selection controls

* Introduce a distinct expanded composition alongside the [current composition](../packaging/release-composition.json).
  Give [first_release.py](../tooling/installer_tooling/first_release.py) and
  [coordinated_release.py](../tooling/installer_tooling/coordinated_release.py)
  explicit scope checks for both catalogs. The new scope requires 28 components,
  9 profiles and the same 9 publishers, with exact versions for every target.
  Extend recipe dispatch, publisher allowlists, registry profiles, coordinated
  manifest and offline bundle generation together. Compose complete `robotpy`
  and `distribution` snapshots and verify both online and offline plans.
* Update [WorkloadSelection.cs](../client/core/WorkloadSelection.cs) and
  [Program.cs](../client/app/Program.cs) together. The wizard opens before source
  verification, so use the release bootstrap to indicate initial availability
  and reconcile with authenticated profiles on each source check. Preserve
  advanced choices and explain unavailable selections. Older releases keep
  three choices. Never infer availability from the Python documentation.
* Maintenance starts from inventory and retained profiles. Treat installed
  RobotPy components as evidence of a partial workload when its roots are
  incomplete. Docs, shared editor files and tools alone leave Python unchecked.
  Simply adding `python` to the list would count Python API docs as distinctive
  and miss an SDK-only installation. Test both cases. When removing Python from
  a mixed install, keep shared editor files, the guide and unrelated custom
  packages. Keep removal explicit and reject breaking dependency changes.
  Preserve projects, virtual environments and user caches.

### 5. Qualify before enabling the expanded release

| Check | Acceptance |
| --- | --- |
| Contracts | Test both catalog scopes, exact closures, corrupt inputs, wrong ABI, missing wheels and incompatible partial upgrades. Verify rejection before mutation and a successful matched upgrade. |
| Selection | Extend `--workload-selection-tests`, `wizard-check` and `maintenance-workloads-check` to derive combinations from available workloads. Update [native fixture expectations](../tools/check_client_offline.py). Check 15 nonempty selections plus empty, old catalogs, Back, customization and source refresh. |
| UI | Regenerate UI text and inspect populated, minimum-size and expanded-text screenshots with [dev_ui.py](../tools/dev_ui.py). Verify keyboard navigation, accessible names and mixed states. |
| Native lifecycle | Add a focused RobotPy suite to [package validation](../.github/workflows/package-validation.yml) and [path selection](../.github/package-checks.json). Test clean offline CLI and editor installs, online add/update, rollback, removal and reinstall on all four hosts. Exercise retained maintenance after removing original media and clearing download caches. Verify the SDK payload stays unchanged after use. |
| Coordinated release | Extend [check_first_release.py](../tools/check_first_release.py) with scope-specific expectations and real Python projects. Run the client, affected package and coordinated matrices against the final code. Verify mixed workloads at the fixed roots, older bundle compatibility and the exact shipping artifacts. |
| Hardware | On a clean supported Systemcore with only the robot network available, deploy the starter, verify it runs after restart, then deploy a change. Record the image, runtime, packages and host used. Simulation and cache checks leave this gate open. |

Enable the four-choice default only after the expanded catalog passes these
checks. Update the catalog design, user guide and readiness checklist together
when the new scope is adopted.
