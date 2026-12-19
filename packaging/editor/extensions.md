# Alpha-8 language extensions

`wpilib-extensions-lock.json` pins the five original VSIX archives from
`v2027.0.0-alpha-8` on Windows x64, Linux x64 and both macOS architectures. The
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

The WPILib expanded extension is explicitly versioned
`2027.0.0-alpha-8.installer.1`. Its two reviewed macOS path expressions (SDK
lookup and newly generated Gradle settings) use `~/wpilib/2027_alpha7`. A
`wpilibInstallerIntegration` manifest marker records the source version, adapter
revision and SDK folder. The untouched original VSIX retains its upstream version.
Existing GradleRIO projects still discover the same SDK through the manager's
checked `~/.wpilib/2027_alpha7` compatibility alias.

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
