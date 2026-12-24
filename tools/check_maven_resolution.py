"""Resolve dynamic versions/ranges from generated file-repository indexes with fresh offline Gradle homes."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile


def check(manager, tests, sdk, work, report, runner=None):
    sdk, work, report = sdk.resolve(), work.resolve(), report.resolve()
    if work.exists():
        raise ValueError('Use a new disposable Maven acceptance directory')
    root = work / 'installation with spaces'
    module = root / 'maven/org/example/dynamic-demo'
    project = work / 'project'
    project.mkdir(parents=True)
    java = sdk / ('jdk/25/bin/java.exe' if os.name == 'nt' else 'jdk/25/bin/java')
    launcher, = sdk.glob('gradle/distributions/*/lib/gradle-gradle-cli-main-*.jar')
    agent, = sdk.glob('gradle/distributions/*/lib/agents/gradle-instrumentation-agent-*.jar')
    env = {k: v for k, v in os.environ.items() if k not in
           ('JAVA_TOOL_OPTIONS', 'JDK_JAVA_OPTIONS', '_JAVA_OPTIONS', 'GRADLE_OPTS', 'JAVA_OPTS', 'CLASSPATH')}
    env['JAVA_HOME'] = str(sdk / 'jdk/25')
    (project / 'settings.gradle').write_text("rootProject.name = 'dynamic-offline-probe'\n")
    (project / 'build.gradle').write_text('''import groovy.json.JsonOutput
repositories { maven { url = uri(System.getenv('MAVEN_REPOSITORY')) } }
configurations { prefix; range; release; integration }
dependencies {
    prefix 'org.example:dynamic-demo:1.+'
    range 'org.example:dynamic-demo:[1.0,2.0)'
    release 'org.example:dynamic-demo:latest.release'
    integration 'org.example:dynamic-demo:latest.integration'
}
tasks.register('resolveOffline') {
    doLast {
        def actual = [:]
        configurations.each { c ->
            actual[c.name] = c.resolvedConfiguration.resolvedArtifacts.collect { it.moduleVersion.id.version }.unique()
        }
        file('resolved.json').text = JsonOutput.toJson(actual)
    }
}
''')
    def add(version, timestamped=False):
        folder = module / version
        folder.mkdir(parents=True)
        resolved = version.replace('SNAPSHOT', '20261204.120000-1') if timestamped else version
        name = 'dynamic-demo-' + resolved
        if timestamped:
            (folder / 'maven-metadata.xml').write_text(
                '<metadata><groupId>org.example</groupId><artifactId>dynamic-demo</artifactId>'
                '<version>' + version + '</version><versioning><snapshot>'
                '<timestamp>20261204.120000</timestamp><buildNumber>1</buildNumber></snapshot>'
                '<snapshotVersions>' + ''.join('<snapshotVersion><extension>' + ext
                    + '</extension><value>' + resolved + '</value><updated>20261204120000</updated>'
                    '</snapshotVersion>' for ext in ('pom', 'jar'))
                + '</snapshotVersions></versioning></metadata>')
        (folder / (name + '.pom')).write_text('<project><modelVersion>4.0.0</modelVersion>'
            '<groupId>org.example</groupId><artifactId>dynamic-demo</artifactId><version>'
            + version + '</version></project>')
        with zipfile.ZipFile(folder / (name + '.jar'), 'w') as archive:
            archive.writestr('fixture.txt', 'Synthetic dependency ' + version)

    def run(command, values, *, manager=False, timeout):
        if sys.platform == 'darwin' and not manager:
            # Gradle forks a single-use daemon even with --no-daemon. Carry the
            # loopback setting into that JVM, as the other sandboxed SDK probes do.
            values = {**values, 'JAVA_TOOL_OPTIONS': '-Djava.net.preferIPv4Stack=true'}
        if runner:
            return runner(command, values, manager=manager, timeout=timeout)
        return subprocess.run(command, text=True, capture_output=True, timeout=timeout, env=env | values)

    def refresh(replace=False, ok=True):
        command = ([str(manager.resolve()), '--command', 'refresh-maven-metadata', '--root', str(root)]
                   if manager else ['dotnet', str(tests.resolve()), '--maven-metadata-probe', str(root)])
        if replace:
            command += ['--replace-maven-metadata' if manager else '--replace']
        result = run(command, {}, manager=True, timeout=60)
        if bool(result.returncode) == ok:
            raise ValueError("Metadata refresh failed: " + result.stdout + result.stderr)
        if not ok:
            return None
        response = json.loads(result.stdout)
        assert response['status'] == 'ok', response
        return response

    checks = []
    def resolve(name, prefix, release, integration):
        metadata = refresh()
        command = [str(java), '-Djava.net.preferIPv4Stack=true', '-javaagent:' + str(agent), '-jar', str(launcher),
                   '-p', str(project), '--offline', '--no-daemon', 'resolveOffline']
        result = run(command, {'JAVA_HOME': str(sdk / 'jdk/25'),
            'GRADLE_USER_HOME': str(work / (name + '-gradle-home')),
            'MAVEN_REPOSITORY': str(root / 'maven')}, timeout=180)
        (work / (name + '.log')).write_text(result.stdout + '\n' + result.stderr)
        if result.returncode:
            raise ValueError('Offline resolution failed; see ' + str(work / (name + '.log')))
        actual = json.loads((project / 'resolved.json').read_text())
        expected = {'prefix': [prefix], 'range': [prefix], 'release': [release], 'integration': [integration]}
        assert actual == expected, (actual, expected)
        checks.append({'phase': name, 'resolved': actual, 'metadata': metadata})
        print('PASS offline Maven ' + name, flush=True)

    for version in ('1.9', '1.10', '2.0'): add(version)
    resolve('initial', '1.10', '2.0', '2.0')
    index = module / 'maven-metadata.xml'
    generated = index.read_bytes()
    index.write_text('external edited index')
    refresh(ok=False)
    assert index.read_text() == 'external edited index'
    replacement = refresh(replace=True)
    assert index.read_bytes() == generated
    backup = Path(replacement['backup']) / index.relative_to(root)
    assert backup.read_text() == 'external edited index'

    add('2.1'); add('3.0-SNAPSHOT', timestamped=True)
    resolve('external-additions', '1.10', '2.1', '3.0-SNAPSHOT')
    for version in ('1.10', '2.1', '3.0-SNAPSHOT'): shutil.rmtree(module / version)
    resolve('external-removals', '1.9', '2.0', '2.0')
    for version in ('1.9', '2.0'): shutil.rmtree(module / version)
    empty = refresh()
    assert empty['artifacts'] == 0 and not (root / 'maven').exists()
    if __package__:
        from .check_maven_plugins import check as check_plugins
    else:
        from check_maven_plugins import check as check_plugins
    plugins = check_plugins(sdk, work / 'vendor-plugin', run)
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps({'status': 'passed', 'fresh_gradle_homes': True, 'offline': True,
                                 'checks': checks, 'empty_repository': empty, 'vendor_plugins': plugins}, indent=2) + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--manager', type=Path)
    mode.add_argument('--tests', type=Path)
    for name in ('sdk', 'work', 'report'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    check(args.manager, args.tests, args.sdk, args.work, args.report)
