// Loaded only by revision 4 of the managed WPILib extension.
'use strict';
const vscode = require('vscode');
const path = require('path');
const fs = require('fs');
const {spawn} = require('child_process');

module.exports = (context, root, packages) => {
  const output = vscode.window.createOutputChannel('WPILib RobotPy');
  context.subscriptions.push(output);
  const sdk = path.join(root, 'robotpy');
  const windows = process.platform === 'win32';
  const python = path.join(sdk, 'python', windows ? 'python.exe' : 'bin/python3');
  const helper = path.join(sdk, 'sdk', 'robotpy_project.py');
  const run = (cwd, ...args) => new Promise((resolve, reject) => {
    output.show(true);
    const child = spawn(python, ['-I', '-B', helper, ...args], {cwd, stdio: ['ignore', 'pipe', 'pipe']});
    for (const stream of [child.stdout, child.stderr])
      stream.on('data', chunk => output.append(chunk.toString()));
    child.on('error', reject);
    child.on('close', code => code === 0 ? resolve(true) :
      reject(new Error('RobotPy command failed. See WPILib RobotPy output.')));
  });

  for (const action of ['new', 'setup', 'interpreter', 'test', 'sim', 'debug', 'deploy']) {
    const command = 'wpilibcore.robotpy.' + action;
    context.subscriptions.push(vscode.commands.registerCommand(command, async destination => {
      if (!vscode.workspace.isTrusted) throw new Error('Trust the project before running RobotPy.');
      if (!packages['org.robotpy.sdk'] || !packages['org.wpilib.vscode.python'])
        throw new Error('Select Python (RobotPy) in WPILib Manager to install the SDK and editor support.');
      if (action === 'new') {
        const location = destination || await vscode.window.showSaveDialog({saveLabel: 'Create RobotPy project'});
        if (!location || location.scheme !== 'file') return false;
        await run(path.dirname(location.fsPath), 'new', location.fsPath);
        if (!destination) await vscode.commands.executeCommand('vscode.openFolder', location);
        return location.fsPath;
      }
      const folders = vscode.workspace.workspaceFolders || [];
      const folder = folders.length === 1 ? folders[0] : await vscode.window.showWorkspaceFolderPick();
      if (!folder || folder.uri.scheme !== 'file') throw new Error('Open a local RobotPy project first.');
      const cwd = folder.uri.fsPath;
      if (action === 'interpreter')
        return vscode.commands.executeCommand('python.setInterpreter');
      if (action === 'deploy') {
        if (!packages['org.robotpy.deploy'])
          throw new Error('Install RobotPy Systemcore deployment in WPILib Manager.');
        const team = await vscode.window.showInputBox({prompt: 'Deploy to team number',
          validateInput: text => /^[1-9][0-9]{0,4}$/.test(text) ? null : 'Enter a team number.'});
        return team ? run(cwd, 'deploy', '--team', team) : false;
      }
      if (action !== 'debug') return run(cwd, action);
      await run(cwd, 'setup');
      const interpreter = path.join(cwd, '.venv', windows ? 'Scripts/python.exe' : 'bin/python');
      if (!fs.existsSync(interpreter)) throw new Error('Run WPILib RobotPy setup first.');
      // Scope the simulator interpreter to this launch. Never replace workspace preferences.
      return vscode.debug.startDebugging(folder, {
        name: 'WPILib RobotPy Simulation', type: 'debugpy', request: 'launch',
        python: interpreter, module: 'robotpy', args: ['sim'], cwd,
        console: 'internalConsole', justMyCode: true, env: {PYTHONDONTWRITEBYTECODE: '1'}
      });
    }));
  }
};
