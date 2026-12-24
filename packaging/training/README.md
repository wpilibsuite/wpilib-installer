# Romi and XRP support

The training recipe packages `org.wpilib.support.romi` and
`org.wpilib.support.xrp` as independently selectable core publisher components.
Each requires the exact tested `org.wpilib.sdk.common` version. Neither pulls in
a language SDK, editor or separate runtime by itself. A selected Java/C++ workload
provides the language tools used with these optional components.

The manifest selects beta 1 inputs for all four targets. Each target has
27 selected original files: Java libraries/sources/API archives, C++ headers and
native archives, the XRP simulation client, Maven metadata and both vendor
JSON descriptors. Normalization preserves those bytes and adds pinned upstream
WPILib notices under each component's own license directory. Native libraries
remain inside their original Maven archives; GradleRIO extracts the selected
configuration when building a user project. Hardware acceptance is separate.

See [build-time inventories](../README.md#build-time-inventories) for the
normalization command, cache policy and generated inputs for the packaging action.

Compose the resulting fragment with the complete core publisher before publication.


The SDK acceptance workflow installs training support independently, verifies its
shared-SDK dependency, upgrades the complete installed cohort and removes then
reinstalls both components from retained caches. Its Java acceptance copies the
installed vendor descriptors into a fresh project and resolves the vendor Java
libraries and XRP simulation archives offline. Its C++ acceptance links and runs
both training gyro APIs against the simulated host HAL in debug and release
builds. The existing Systemcore cross-build continues to exercise the base SDK;
training API execution is a host simulation check, not a robot deployment test.

Earlier alpha-8 Java and C++ functional checks pass with Docker networking disabled
and fresh Gradle caches. Eight Linux native lifecycle checks also pass offline with the real shared SDK: dependency selection/protection, retained-cache removal/reinstallation and uninstall preserving user data. Package handoffs are checked
on all four target layouts. Native lifecycle and final CI results are recorded
separately from recipe and build checks in the production-readiness plan.
