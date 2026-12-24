// Adapter for the pinned beta 1 extension and the retained WPILib manager.
// Package-owned files remain immutable; tool settings belong to the manager's
// per-user profiles. Use execFile so spaces and shell metacharacters stay data.
'use strict';
const upstream = require('./out/extension.js');
const vscode = require('vscode');
const fs = require('fs').promises;
const path = require('path');
const childProcess = require('child_process');
const tools = [
  ['glass', 'Glass'], ['outlineviewer', 'OutlineViewer'], ['sysid', 'SysId'],
  ['datalogtool', 'Data Log Tool'], ['wpical', 'WPIcal'],
  ['elastic', 'Elastic'], ['advantagescope', 'AdvantageScope']
];
exports.activate = async context => {
  const api = await upstream.activate(context);
  const root = api.getUtilitiesAPI().getWPILibHomeDir();
  // Beta 1 removed the upstream tool API. Keep the manager's picker available
  // through the command palette, even when the tools workload isn't installed.
  const choices = [];
  context.subscriptions.push(vscode.commands.registerCommand('wpilibcore.startTool', async () => {
    if (!choices.length) {
      vscode.window.showInformationMessage('Open WPILib Manager to install or verify your tools.');
      return;
    }
    const selected = await vscode.window.showQuickPick(choices, {placeHolder: 'Select a WPILib tool'});
    if (selected && !await vscode.commands.executeCommand(selected.command))
      vscode.window.showErrorMessage('WPILib Manager could not start ' + selected.label + '.');
  }));
  const statePath = path.join(root, '.wpilib-manager.json');
  let packages;
  try {
    const info = await fs.stat(statePath);
    if (!info.isFile() || info.size > 64 * 1024 * 1024) throw new Error('Invalid manager inventory');
    packages = JSON.parse(await fs.readFile(statePath, 'utf8')).packages;
    if (!packages || typeof packages !== 'object' || Array.isArray(packages))
      throw new Error('Invalid manager inventory');
  } catch (error) {
    // This adapter can also be inspected outside a managed installation. Never
    // turn an unreadable inventory into guessed executables or shell commands.
    console.warn('WPILib managed tool discovery is unavailable. Open the manager to verify the installation.');
    return api;
  }
  const manager = path.join(root, process.platform === 'win32' ? 'WPILibManager.exe'
    : process.platform === 'darwin' ? 'WPILib Manager.app/Contents/MacOS/wpilib-manager' : 'wpilib-manager');
  for (const [name, title] of tools) {
    if (!Object.prototype.hasOwnProperty.call(packages, 'org.wpilib.' + name)) continue;
    const command = 'wpilibInstaller.launch.' + name;
    choices.push({label: title, command});
    context.subscriptions.push(vscode.commands.registerCommand(command, () => new Promise(resolve => {
      childProcess.execFile(manager, ['--command', 'launch-' + name, '--root', root],
        {timeout: 120000, maxBuffer: 1024 * 1024, windowsHide: true}, (error, stdout) => {
          if (error) return resolve(false);
          try { resolve(JSON.parse(stdout).status === 'ok'); }
          catch { resolve(false); }
        });
    })));
  }
  return api;
};
exports.deactivate = () => upstream.deactivate?.();
