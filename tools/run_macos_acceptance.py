"""Independent native Mac acceptance lanes sharing one exact ARM-built manager."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

from installer_tooling.common import digest
from installer_tooling.offline_acceptance import host_target


def run(lane, target, fixture, reports):
    if sys.platform != 'darwin' or host_target() != target:
        raise ValueError('Lifecycle acceptance requires the actual native target host')
    fixture, reports = fixture.resolve(), reports.resolve()
    reports.mkdir(parents=True, exist_ok=True)
    app = fixture / 'download/WPILib Manager.app/Contents/MacOS/wpilib-manager'
    assets = fixture / 'assets'
    tests = Path('client/tests/bin/Release/net11.0/Tests.dll').resolve()
    baseline, = (fixture / 'baseline').glob('*.zip')
    candidate, = (fixture / 'candidate').glob('*.zip')
    phases = []

    def command(name, arguments):
        started = time.monotonic()
        record = {'name': name, 'status': 'failed'}
        try:
            subprocess.run(list(map(str, arguments)), check=True)
            record['status'] = 'passed'
        finally:
            record['wall_seconds'] = time.monotonic() - started
            phases.append(record)
            (reports / 'lane.json').write_text(json.dumps({
                'target': target, 'host_target': host_target(), 'lane': lane,
                'manager_sha256': digest(app), 'phases': phases,
            }, indent=2) + '\n')

    def check(name, script, *extra, work=None):
        command(name, [sys.executable, 'tools/profile_acceptance.py',
                       '--report', reports / (name + '-timing.json'), 'tools/' + script,
                       '--app', app, '--work', fixture / (work or name),
                       '--report', reports / (name + '-report.json'), *extra])

    if lane == 'online':
        check('manager-update', 'check_manager_update.py', '--fixture', fixture)
        check('online', 'check_client_online.py', '--fixture', fixture, work='native')
    elif lane == 'network':
        check('mirrors', 'check_client_mirrors.py', '--fixture', fixture)
        check('school-tls', 'check_client_school_tls.py', '--fixture', fixture)
    elif lane == 'offline':
        check('offline', 'check_client_offline.py', '--baseline', baseline, '--candidate', candidate)
        check('contrast', 'check_client_palettes.py', '--bundle', baseline)
        for phase in ('offline', 'online'):
            check('sidecar-' + phase, 'check_client_sidecars.py', '--fixture', fixture / 'sidecars', '--phase', phase)
    elif lane == 'integration':
        command('native-crypto', [fixture / 'crypto-probe/CryptoTests', fixture / 'crypto/fixture.json'])
        command('worker-lease', [sys.executable, 'tools/check_worker_lease.py', '--tests', tests,
                                '--assets', assets, '--work', fixture / 'worker-lease',
                                '--report', reports / 'worker-lease-report.json'])
        check('recovery', 'check_operation_recovery.py', '--tests', tests, '--assets', assets,
              '--baseline', baseline, '--candidate', candidate)
        command('build-ax-probe', ['xcrun', 'swiftc', 'tools/check_client_ax.swift', '-o', fixture / 'check-client-ax'])
        command('native-ax', [fixture / 'check-client-ax', '--app', app, '--work', fixture / 'ax',
                              '--report', reports / 'ax-report.json'])
    else:
        raise ValueError('Unknown native acceptance lane')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lane', choices=['offline', 'online', 'network', 'integration'], required=True)
    parser.add_argument('--target', required=True)
    parser.add_argument('--fixture', type=Path, required=True)
    parser.add_argument('--reports', type=Path, required=True)
    args = parser.parse_args()
    run(args.lane, args.target, args.fixture, args.reports)
