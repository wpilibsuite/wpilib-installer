# Documentation

- [Client](client.md): application structure, installation/maintenance operations and acceptance workflows.
- [GUI and CLI usage](../client/README.md): source selection, direct VS Code downloads, retained maintenance, recovery and network settings.
- [UX acceptance](client-ux-acceptance.md): fresh-install and maintenance workloads, progress, accessibility and manual checks.
- [Interrupted-operation recovery](operation-recovery.md): current rollback behavior, recovery commands, evidence and durability limits.
- [Architecture](architecture.md): client/worker responsibilities, publication, online trust and offline media.
- [Production readiness](production-readiness.md): approved first-release scope, fixed roots, guided workload UX, implemented capabilities and remaining release gates.
- [Development](../CONTRIBUTING.md): dependencies, build commands and CI responsibilities.
- [Self-contained runtime](self-contained-runtime.md): dependency isolation, supported baselines and acceptance limits.
- [Approved package catalog design](package-catalog-review.md): first-release and deferred components, dependencies, workload/profile defaults, ownership and remaining release inputs.
- [Python (RobotPy) workload](robotpy-workload.md) covers beta 1 offline dependency checks, Linux compatibility, and the plan for installation and Systemcore deployment.
- [Package dependencies](package-dependencies.md): exact versions, ranges, partial upgrades and private Qt execution.
- [Package licenses](package-licenses.md): signed offline review texts and archival compatibility.
- [Package catalog development](package-catalog.md): legacy/Maven imports and producer CI recipes.
- [Real package recipes](../packaging/README.md): pinned Elastic and AdvantageScope releases.
- [Deployment](../deployment/): signing, TUF, Artifactory/R2, registries and offline publication.
- [Manager delivery](../deployment/manager-delivery.md): authenticated application releases, updates and identical endpoint replication.

Acceptance workflows publish reports, logs, hashes and screenshots as CI artifacts. Release approval must refer to the exact client, package set and trust configuration tested.
