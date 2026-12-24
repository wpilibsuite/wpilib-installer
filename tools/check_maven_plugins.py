"""Exercise a vendor library/plugin and the installed SDK from fresh offline Gradle homes."""
import json
import os
from pathlib import Path
import zipfile


def check(sdk, work, run):
    sdk, work = Path(sdk).resolve(), Path(work).resolve()
    work.mkdir(parents=True)
    repository = work / 'maven'
    source = work / 'sources/fixture'
    source.mkdir(parents=True)
    classes = work / 'classes'
    classes.mkdir()
    java = sdk / ('jdk/25/bin/java.exe' if os.name == 'nt' else 'jdk/25/bin/java')
    distribution, = (sdk / 'gradle/distributions').glob('*/lib/gradle-gradle-cli-main-*.jar')
    agent, = distribution.parent.glob('agents/gradle-instrumentation-agent-*.jar')
    gson, = (sdk / 'maven/com/google/code/gson/gson').glob('*/*.jar')
    sdk_version = sorted((sdk / 'maven/org/wpilib/GradleRIO').glob('*/GradleRIO-*.pom'))[-1].parent.name
    gson_version = gson.parent.name

    def execute(command, values, name):
        result = run(command, values, timeout=180)
        (work / (name + '.log')).write_text(result.stdout + '\n' + result.stderr)
        if result.returncode:
            raise ValueError('Offline vendor/plugin check failed: ' + str(work / (name + '.log')))

    (source / 'Vendor.java').write_text('''package fixture;
public final class Vendor {
    public static String message() { return new com.google.gson.Gson().toJson("vendor-offline"); }
}
''')
    (source / 'VendorPlugin.java').write_text('''package fixture;
public final class VendorPlugin implements org.gradle.api.Plugin<org.gradle.api.Project> {
    public void apply(org.gradle.api.Project project) {
        project.getTasks().register("vendorPluginProbe", task -> task.doLast(t -> {
            if (!Vendor.message().equals("\\\"vendor-offline\\\"")) throw new RuntimeException("Missing plugin dependency");
            System.out.println("VENDOR_PLUGIN_OFFLINE_OK");
        }));
    }
}
''')
    classpath = os.pathsep.join(map(str, [gson, *distribution.parent.glob('*.jar')]))
    execute([str(java), '-m', 'jdk.compiler/com.sun.tools.javac.Main', '--release', '17',
             '-classpath', classpath, '-d', str(classes), *map(str, source.glob('*.java'))], {}, 'compile-fixtures')

    def dependency(group, artifact, version):
        return f'<dependency><groupId>{group}</groupId><artifactId>{artifact}</artifactId><version>{version}</version></dependency>'

    def module(group, artifact, version, dependencies, files=None):
        folder = repository / group.replace('.', '/') / artifact / version
        folder.mkdir(parents=True)
        (folder / (artifact + '-' + version + '.pom')).write_text(
            '<project><modelVersion>4.0.0</modelVersion><groupId>' + group + '</groupId><artifactId>'
            + artifact + '</artifactId><version>' + version + '</version><packaging>'
            + ('jar' if files else 'pom') + '</packaging><dependencies>'
            + dependencies + '</dependencies></project>')
        if files:
            with zipfile.ZipFile(folder / (artifact + '-' + version + '.jar'), 'w') as jar:
                # GradleRIO inspects the manifest of non-modular dependencies.
                jar.writestr('META-INF/MANIFEST.MF', 'Manifest-Version: 1.0\r\n\r\n')
                for name, value in files.items(): jar.writestr(name, value)

    module('org.example', 'vendor-library', '1.0', dependency('com.google.code.gson', 'gson', gson_version),
           {'fixture/Vendor.class': (classes / 'fixture/Vendor.class').read_bytes()})
    module('org.example', 'vendor-plugin', '1.0', dependency('org.example', 'vendor-library', '1.0'),
           {'fixture/VendorPlugin.class': (classes / 'fixture/VendorPlugin.class').read_bytes(),
            'META-INF/gradle-plugins/org.example.vendor.properties': 'implementation-class=fixture.VendorPlugin\n'})
    module('org.example.vendor', 'org.example.vendor.gradle.plugin', '1.0',
           dependency('org.example', 'vendor-plugin', '1.0'))
    project = work / 'project'
    project.mkdir()
    (project / 'settings.gradle').write_text('''pluginManagement {
    repositories {
        maven { url = uri(System.getenv('SDK_ROOT') + '/maven') }
        maven { url = uri(System.getenv('VENDOR_REPOSITORY')) }
    }
}
rootProject.name = 'sdk-vendor-offline'
''')
    (project / 'build.gradle').write_text('''import groovy.json.JsonOutput
plugins {
    id 'java'
    id 'application'
    id 'org.wpilib.GradleRIO' version '%SDK%'
    id 'org.example.vendor' version '1.0'
}
repositories.clear()
repositories {
    maven { url = uri(System.getenv('SDK_ROOT') + '/maven') }
    maven { url = uri(System.getenv('VENDOR_REPOSITORY')) }
}
dependencies {
    implementation 'org.example:vendor-library:1.0'
    implementation wpi.java.deps.wpilib()
}
application { mainClass = 'fixture.Main' }
tasks.register('pluginClosure') {
    doLast {
        def plugins = buildscript.configurations.classpath.resolvedConfiguration.resolvedArtifacts
        def gson = plugins.findAll { it.moduleVersion.id.group == 'com.google.code.gson' && it.name == 'gson' }
        assert gson.size() == 1
        assert gson[0].moduleVersion.id.version == '%GSON%'
        assert plugins.any { it.name == 'vendor-plugin' }
        assert plugins.any { it.name == 'vendor-library' }
        assert plugins.any { it.name == 'GradleRIO' }
        file('plugin-closure.json').text = JsonOutput.toJson(plugins.collect { it.moduleVersion.id.toString() }.sort())
    }
}
'''.replace('%SDK%', sdk_version).replace('%GSON%', gson_version))
    main = project / 'src/main/java/fixture/Main.java'
    main.parent.mkdir(parents=True)
    main.write_text('''package fixture;
public class Main {
    public static void main(String[] args) {
        if (!Vendor.message().equals("\\\"vendor-offline\\\"")) throw new RuntimeException("Missing project dependency");
        org.wpilib.math.geometry.Translation2d point = new org.wpilib.math.geometry.Translation2d(3, 4);
        if (point.getNorm() != 5) throw new RuntimeException("SDK dependency unavailable");
        System.out.println("SDK_VENDOR_OFFLINE_OK");
    }
}
''')
    # Both pluginManagement and project repositories contain only local trees.
    execute([str(java), '-Djava.net.preferIPv4Stack=true', '-javaagent:' + str(agent), '-jar', str(distribution),
             '-p', str(project), '--offline', '--no-daemon', 'run', 'vendorPluginProbe', 'pluginClosure'],
            {'GRADLE_USER_HOME': str(work / 'fresh-gradle-home'), 'JAVA_HOME': str(sdk / 'jdk/25'),
             'SDK_ROOT': str(sdk), 'VENDOR_REPOSITORY': str(repository)}, 'offline-build')
    log = (work / 'offline-build.log').read_text()
    assert 'VENDOR_PLUGIN_OFFLINE_OK' in log and 'SDK_VENDOR_OFFLINE_OK' in log
    result = {'status': 'passed', 'sdk': sdk_version, 'shared_gson': gson_version,
              'plugin_closure': json.loads((project / 'plugin-closure.json').read_text())}
    (work / 'report.json').write_text(json.dumps(result, indent=2) + '\n')
    print('PASS offline SDK, vendor library, plugin marker and plugin transitive dependencies', flush=True)
    return result
