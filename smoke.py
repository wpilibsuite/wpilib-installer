import json, subprocess, shutil, sys, tempfile, hashlib
from pathlib import Path
from relink_manager import digest
kit = Path(tempfile.mkdtemp())
assets = Path('results/first-release-client/assets')
app = Path('app/manager-application.zip')
mapping = json.loads(Path('pins.json').read_bytes())[sys.argv[1]]
assert digest(app) == mapping['application_sha256']
for name,record in mapping['files'].items():
    out = kit/name
    out.parent.mkdir(exist_ok=True)
    if name.startswith('dependencies/'):
        subprocess.run(['curl','-fsSL','--retry','3',record['url'],'-o',out],check=True)
    elif name == 'relink_manager.py':
        shutil.copyfile(name,out)
    else:
        shutil.copyfile(assets/('manager-source.tar' if name=='manager/source.tar' else out.name),out)
    assert digest(out)==record['sha256'],name
(kit/'manifest.json').write_text(json.dumps(mapping))
work = kit/'w'
cmd = [sys.executable,kit/'relink_manager.py']
subprocess.run([*cmd,'unpack',app,work],check=True)
src = work/'source/client/app/Program.cs'
src.write_text(src.read_text().replace('Installation.Resource = name =>','if (args is ["kit-probe"]) { Console.WriteLine("relinked"); return 0; } Installation.Resource = name =>'))
subprocess.run([*cmd,'build',work,'--rebuild-client'],check=True)
exe = work/'local'/('WPILibManager.exe' if sys.platform=='win32' else 'WPILib Manager.app/Contents/MacOS/wpilib-manager')
assert subprocess.check_output([exe,'kit-probe'],text=True).strip() == 'relinked'
print('Executed local modification in rebuilt public application',digest(exe))
