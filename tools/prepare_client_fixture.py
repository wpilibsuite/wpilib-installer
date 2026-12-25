"""Prepare signed fixture ZIPs (no Python runtime is shipped to the client)."""
import argparse
import json
from pathlib import Path
from installer_tooling.demo import create, write_spec
from installer_tooling.repository import publish
from installer_tooling.registry_updates import refresh
from installer_tooling.bundle import assemble
from installer_tooling.offline_acceptance import host_target


def prepare(ifw, work, *, target=None):
    target = target or host_target()
    work = Path(work).resolve()
    registry = create(work / 'demo', target, ifw, enable_tuf=True, mac_metadata=True, maven_fixture=True)
    source = json.loads((work / 'demo/registry-source.json').read_text())
    # Exercise release destinations and the guided first-install flow. This is
    # beta 1's actual folder setting; all acceptance operations override the root.
    source['wpilib_year_folder'] = '2027'
    source['robotpy_workload'] = True
    (work / 'demo/registry-source.json').write_text(json.dumps(source, indent=2) + '\n')
    view = refresh(source, work / 'cache')
    # refresh returns a registry envelope plus evidence; preserve the signed pin.
    for name, rev in [('baseline', 1), ('candidate', 2)]:
        if rev == 2:
            spec = write_spec(work / 'demo/specs', 'elastic', target, 2, mac_metadata=True, maven_fixture=True)
            publish(spec, work / 'demo/store', work / 'demo/keys/elastic.pem', registry, ifw)
        assemble(registry, work / name, work / 'demo/keys/bundle.pem', work / 'cache',
                 registry_record=view.record, registry_evidence=view.tuf_evidence)
    return work


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--ifw', type=Path, required=True)
    p.add_argument('--work', type=Path, required=True)
    p.add_argument('--target', help='Fixture target; defaults to the host')
    a = p.parse_args()
    prepare(a.ifw, a.work, target=a.target)
