# Beta 1 language extensions

`wpilib-extensions-lock.json` pins the five original VSIX archives from
`v2027.1-1.0-beta` on Windows x64, Linux x64 and both macOS architectures. The
producer recipe verifies the original archives, all expanded
files, executable modes, notices, component ownership and exact editor/JDK
requirements. Original VSIX files remain unchanged under `vsCodeExtensions/`;
expanded installed extensions live under `extensions/`.

Three components preserve the approved publisher split:

| Component | Publisher | Extensions |
| --- | --- | --- |
| `org.wpilib.vscode.wpilib` | `vscode-wpilib` | WPILib |
| `org.wpilib.vscode.cpp` | `distribution` | Microsoft C/C++ |
| `org.wpilib.vscode.java` | `distribution` | Red Hat Java, Java debugger, Java dependency viewer |

The WPILib extension ships as `2027.1.1-beta-1`. Its expanded version is
`2027.1.1-beta-1.installer.3`. The adapter changes the macOS SDK lookup to
`~/wpilib/2027` and checks that the upstream project template already uses that
location. The `wpilibInstallerIntegration` manifest marker records the source
version, adapter revision and SDK folder. The original VSIX stays unchanged.

Beta 1 removed the upstream tool launcher. The managed extension contributes
**WPILib: Start Tool** to the command palette in trusted workspaces. It lists
installed tools from the manager inventory and runs the selected tool through
the retained manager using a fixed command and separate arguments.

See [build-time inventories](../README.md#build-time-inventories) for the
normalization command, cache policy and generated inputs for the packaging action.

The action emits two fragments. The distribution fragment requires composition
with that publisher's full JDK/Gradle/editor snapshot; it cannot be published on
its own. The WPILib extension fragment is its publisher's complete component set.
Pin the tooling/action revision when integrating producer CI.

The native editor remains an authenticated Microsoft sidecar. No editor binary
is included in these extension payloads. All extension license/notice files are
preserved; primary notices are also included in the package license review.

Local Linux evidence covers producer packaging, all
five real extension activations, fixed-root discovery, project creation and
Java/C++ offline wrapper builds in a path containing spaces. Fixture tests cover
all target recipes, corrupt inputs, publisher/ownership closure and same-version
mutation. The combined Linux NativeAOT gate also passes managed editor launch, Java
language-server classpath/definition lookup, retained extension removal and
reinstallation, and full uninstall while preserving the profile and projects.
Final cross-platform qualification, C++ language-server/debugger integration and
editor version upgrades remain separate gates.
