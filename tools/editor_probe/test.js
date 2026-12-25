// Runs inside the real pinned editor extension host with external networking denied.
const vscode = require('vscode');
const fs = require('fs');
const path = require('path');
const bounded = (promise, message) => Promise.race([
  promise, new Promise((_, reject) => setTimeout(() => reject(new Error(message)), 150000))
]);
exports.run = async () => {
  // Distinguish an editor that never started the probe from an interrupted test.
  fs.writeFileSync(process.env.WPILIB_PROBE_REPORT, JSON.stringify({status: 'running'}));
  const report = {};
  try {
    const phase = process.env.WPILIB_PROBE_PHASE;
    if (phase === 'python-create' || phase === 'python' || phase === 'python-mixed') {
      const root = process.env.WPILIB_EXPECTED_SDK;
      const extension = vscode.extensions.getExtension('wpilibsuite.vscode-wpilib');
      const api = await bounded(extension.activate(), 'WPILib activation timed out');
      if (path.resolve(api.getUtilitiesAPI().getWPILibHomeDir()) !== path.resolve(root))
        throw new Error('Unexpected RobotPy SDK root');
      const commands = await vscode.commands.getCommands(true);
      const prefix = 'wpilibcore.robotpy.';
      for (const action of ['new', 'setup', 'interpreter', 'test', 'sim', 'debug', 'deploy']) {
        if (!commands.includes(prefix + action)) throw new Error('Missing RobotPy action: ' + action);
      }
      const packages = JSON.parse(fs.readFileSync(path.join(root, '.wpilib-manager.json'), 'utf8')).packages;
      for (const tool of ['glass', 'outlineviewer', 'sysid', 'datalogtool', 'wpical', 'elastic', 'advantagescope']) {
        if (commands.includes('wpilibInstaller.launch.' + tool) !== !!packages['org.wpilib.' + tool])
          throw new Error('Tool command does not match installation: ' + tool);
      }
      const project = path.join(process.env.WPILIB_PROBE_PROJECTS, 'Python Robot');
      if (phase === 'python-create') {
        if (packages['org.wpilib.jdk'] || packages['org.wpilib.gradle'])
          throw new Error('Python-only installation includes Java');
        report.created = await bounded(vscode.commands.executeCommand(prefix + 'new', vscode.Uri.file(project)),
          'RobotPy project creation timed out');
        if (!fs.existsSync(path.join(project, 'robot.py'))) throw new Error('Missing RobotPy starter');
      } else {
        for (const id of ['ms-python.python', 'detachhead.basedpyright', 'ms-python.debugpy']) {
          const support = vscode.extensions.getExtension(id);
          if (!support) throw new Error('Missing RobotPy extension: ' + id);
          await bounded(support.activate(), 'RobotPy extension activation timed out: ' + id);
        }
        if (!await bounded(vscode.commands.executeCommand(prefix + 'test'), 'RobotPy tests timed out'))
          throw new Error('RobotPy tests failed');
        const uri = vscode.Uri.file(path.join(project, 'robot.py'));
        const document = await vscode.workspace.openTextDocument(uri);
        await vscode.window.showTextDocument(document);
        const lines = document.getText().split('\n');
        const line = lines.findIndex(value => value.includes('wpilib.TimedRobot'));
        const position = new vscode.Position(line, lines[line].indexOf('TimedRobot') + 2);
        const fromProject = file => {
          const relative = path.relative(path.join(project, '.venv'), file);
          return !path.isAbsolute(relative) && !relative.startsWith('..') &&
            relative.split(path.sep).includes('site-packages') && relative.includes('wpilib');
        };
        const deadline = Date.now() + 90000;
        do {
          const defs = await vscode.commands.executeCommand('vscode.executeDefinitionProvider', uri, position);
          report.definitions = (defs || []).map(d => (d.uri || d.targetUri).fsPath);
          if (report.definitions.some(fromProject)) break;
          await new Promise(resolve => setTimeout(resolve, 1000));
        } while (Date.now() < deadline);
        if (!report.definitions.some(fromProject))
          throw new Error('TimedRobot did not resolve in the installed RobotPy environment');
        const stop = lines.findIndex(value => value.includes('self.ticks += 1'));
        const breakpoint = new vscode.SourceBreakpoint(new vscode.Location(uri, new vscode.Position(stop, 0)));
        vscode.debug.addBreakpoints([breakpoint]);
        let tracker;
        const hit = new Promise((resolve, reject) => {
          tracker = vscode.debug.registerDebugAdapterTrackerFactory('debugpy', {
            createDebugAdapterTracker(session) {
              return {onDidSendMessage(message) {
                if (message.event === 'stopped' && message.body.reason === 'breakpoint') resolve(session);
                if (message.event === 'terminated') reject(new Error('Simulation quit before the breakpoint'));
              }};
            }
          });
        });
        try {
          if (!await vscode.commands.executeCommand(prefix + 'debug')) throw new Error('Simulation did not launch');
          const session = await bounded(hit, 'Simulation breakpoint timed out');
          report.breakpoint = stop + 1;
          await vscode.debug.stopDebugging(session);
        } finally {
          tracker.dispose();
          vscode.debug.removeBreakpoints([breakpoint]);
        }
      }
    } else if (phase === 'create') {
      report.activated = [];
      for (const id of ['wpilibsuite.vscode-wpilib', 'ms-vscode.cpptools', 'redhat.java',
                        'vscjava.vscode-java-debug', 'vscjava.vscode-java-dependency']) {
        const extension = vscode.extensions.getExtension(id);
        if (!extension) throw new Error('Missing extension: ' + id);
        const api = await bounded(extension.activate(), 'Extension activation timed out: ' + id);
        if (!extension.isActive) throw new Error('Extension did not activate: ' + id);
        report.activated.push(id);
        if (id === 'wpilibsuite.vscode-wpilib') {
          report.sdk = api.getUtilitiesAPI().getWPILibHomeDir();
          if (path.resolve(report.sdk) !== path.resolve(process.env.WPILIB_EXPECTED_SDK))
            throw new Error('Incorrect fixed SDK root: ' + report.sdk);
          const commands = await vscode.commands.getCommands(true);
          if (!commands.includes('wpilibcore.startTool')) throw new Error('Missing WPILib tool picker');
          const prefix = 'wpilibInstaller.launch.';
          report.tools = commands.filter(id => id.startsWith(prefix)).map(id => id.slice(prefix.length)).sort();
          const expectedTools = ['glass', 'outlineviewer', 'sysid', 'datalogtool', 'wpical', 'elastic', 'advantagescope'].sort();
          if (JSON.stringify(report.tools) !== JSON.stringify(expectedTools))
            throw new Error('The editor did not discover every installed tool: ' + JSON.stringify(report.tools));
          const templates = api.getExampleTemplateAPI();
          report.projects = [];
          for (const language of ['java', 'cpp']) {
            const selected = templates.getBases(true, language).find(item => /Timed Robot/.test(item.label));
            if (!selected) throw new Error('Missing Timed Robot template: ' + language);
            const folder = path.join(process.env.WPILIB_PROBE_PROJECTS, language);
            if (!await templates.createProject(true, language, selected.label, folder, false, language, 1234))
              throw new Error('Project creation failed: ' + language);
            report.projects.push(language);
          }
        }
      }
    } else if (phase === 'profile-removed' || phase === 'profile-restored') {
      const restored = phase === 'profile-restored';
      report.managed = {};
      for (const id of ['ms-vscode.cpptools', 'redhat.java',
                        'vscjava.vscode-java-debug', 'vscjava.vscode-java-dependency']) {
        const extension = vscode.extensions.getExtension(id);
        report.managed[id] = !!extension;
        if (!!extension !== restored) throw new Error('Incorrect refreshed extension availability: ' + id);
      }
      if (!vscode.extensions.getExtension('wpilibsuite.vscode-wpilib'))
        throw new Error('Refresh removed unchanged WPILib integration');
      const user = vscode.extensions.getExtension('wpilib-installer-tests.user-preservation');
      if (!user) throw new Error('Refresh removed the user extension');
      const api = await bounded(user.activate(), 'User extension activation timed out');
      if (!user.isActive || api.preserved !== 'user-owned extension')
        throw new Error('Refresh damaged the user extension');
      report.userExtension = user.id;
      report.fontSize = vscode.workspace.getConfiguration('editor').get('fontSize');
      if (report.fontSize !== 17) throw new Error('User JSONC settings were not preserved');
    } else if (phase === 'java') {
      const api = await vscode.extensions.getExtension('redhat.java').activate();
      await bounded(api.serverReady(), 'Java language server did not become ready');
      report.serverReady = true;
      const folder = vscode.workspace.workspaceFolders[0].uri.fsPath;
      const uri = vscode.Uri.file(path.join(folder, 'src/main/java/first/robot/Robot.java'));
      const document = await vscode.workspace.openTextDocument(uri);
      await vscode.window.showTextDocument(document);
      report.classpaths = await bounded(api.getClasspaths(uri.toString(), {scope:'runtime'}), 'Java classpath timed out');
      if (!JSON.stringify(report.classpaths).includes('wpilibj'))
        throw new Error('Installed WPILib absent from Java language server classpath');
      const line = document.getText().split('\n').findIndex(value => value.includes('extends TimedRobot'));
      const character = document.lineAt(line).text.indexOf('TimedRobot') + 2;
      report.definitions = await bounded(vscode.commands.executeCommand('vscode.executeDefinitionProvider',
        uri, new vscode.Position(line, character)), 'Java definition lookup timed out');
      if (!report.definitions || !report.definitions.length) throw new Error('No TimedRobot definition');
    } else if (phase === 'cpp') {
      await vscode.extensions.getExtension('wpilibsuite.vscode-wpilib').activate();
      await vscode.extensions.getExtension('ms-vscode.cpptools').activate();
      const folder = vscode.workspace.workspaceFolders[0].uri.fsPath;
      // GradleRIO writes this file for WPILib's custom cpptools provider.
      report.configuration = JSON.parse(fs.readFileSync(path.join(folder, 'build/vscodeconfig.json'), 'utf8'));
      const uri = vscode.Uri.file(path.join(folder, 'src/main/include/Robot.hpp'));
      const document = await vscode.workspace.openTextDocument(uri);
      await vscode.window.showTextDocument(document);
      const line = document.getText().split('\n').findIndex(value => value.includes('public wpi::TimedRobot'));
      if (line < 0) throw new Error('C++ TimedRobot declaration is absent');
      const character = document.lineAt(line).text.indexOf('TimedRobot') + 2;
      const deadline = Date.now() + 150000;
      do {
        report.definitions = await bounded(vscode.commands.executeCommand('vscode.executeDefinitionProvider',
          uri, new vscode.Position(line, character)), 'C++ definition lookup timed out');
        if (report.definitions && report.definitions.length) break;
        await new Promise(resolve => setTimeout(resolve, 1000));
      } while (Date.now() < deadline);
      if (!report.definitions || !report.definitions.length) throw new Error('No C++ TimedRobot definition');
      if (!report.definitions.some(item => path.basename((item.uri || item.targetUri).fsPath) === 'TimedRobot.hpp'))
        throw new Error('C++ definition did not resolve to the WPILib header');
    } else {
      throw new Error('Unsupported acceptance phase');
    }
    report.status = 'passed';
  } catch (error) {
    report.status = 'failed'; report.error = String(error.stack || error); throw error;
  } finally {
    try {
      // The test runner exits its extension host without waiting for ordinary
      // editor shutdown. Stop the pinned Java extension's two owned language
      // clients explicitly so they cannot outlive this disposable editor probe.
      const java = vscode.extensions.getExtension('redhat.java');
      if (java && java.isActive) {
        await bounded(java.exports.serverReady(), 'Java startup did not settle before shutdown');
        const implementation = require(path.join(java.extensionPath, java.packageJSON.main));
        if (typeof implementation.deactivate !== 'function') throw new Error('Missing pinned Java shutdown hook');
        await bounded(implementation.deactivate(), 'Java language-server shutdown timed out');
        report.javaStopped = true;
      }
    } catch (error) {
      report.status = 'failed'; report.error = String(error.stack || error); throw error;
    } finally {
      fs.writeFileSync(process.env.WPILIB_PROBE_REPORT, JSON.stringify(report, null, 2));
    }
  }
};
