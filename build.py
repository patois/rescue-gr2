#!/usr/bin/env python3
"""Build standalone CLI, USB tree and corresponding source with verified launcher inputs."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
UPSTREAM = 'https://github.com/patois/gr2-launcher.git'
CLI = ['rescue.py','source.py','service.py','backup.py','network.py','usb_network.py']
FILES = CLI + ['launch.sh','panel.py','progress.py']
PANEL = ['__init__','graphics','hardware','touch','panel_input']
DOCS = ['README.md', 'NOTICE.md', 'docs/screenshots/menu.png',
        'docs/screenshots/progress.png', 'docs/screenshots/network.png']
SOURCE = FILES + DOCS + ['LAUNCHER-LICENSE.txt','prepare.py','build.py','launcher-lock.json','test_rescue.py','.gitignore']


def sha(data):
    return hashlib.sha256(data).hexdigest()


def release(path, files):
    with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED) as z:
        for name, data in sorted(files.items()):
            info = zipfile.ZipInfo(name)
            info.external_attr = (0o100755 if name.endswith('.sh') else 0o100644) << 16
            z.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(path) as z:
        assert not z.testzip() and all(z.read(n) == d for n, d in files.items())
    path.with_name(path.name+'.sha256').write_text(sha(path.read_bytes())+'  '+path.name+'\n')


def inputs(lock, repo):
    if repo is None and not (HERE/'inputs').exists():
        with tempfile.TemporaryDirectory() as tmp:
            git = ['git', '-C', tmp]
            subprocess.run(git + ['init', '--quiet'], check=True)
            subprocess.run(git + ['fetch', '--quiet', '--depth=1', '--no-tags',
                                  UPSTREAM, lock['commit']], check=True)
            return inputs(lock, Path(tmp))
    result = {}
    for name, expected in lock['files'].items():
        local = HERE/'inputs'/name
        if repo is None:
            data = local.read_bytes()
        else:
            data = subprocess.check_output(['git','-C',str(repo),'show',lock['commit']+':'+name])
        if sha(data) != expected:
            raise ValueError('Launcher input mismatch: '+name)
        result[name] = data
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--launcher', type=Path, help='use a local Git repository containing the pinned revision')
    parser.add_argument('--cli-only', action='store_true')
    args = parser.parse_args()
    base = {name:(HERE/name).read_bytes() for name in CLI}
    for name, data in base.items():
        compile(data, name, 'exec')
    lock = json.loads((HERE/'launcher-lock.json').read_text())
    license_text = (HERE/'LAUNCHER-LICENSE.txt').read_bytes()
    for name, data in [('LICENSE', license_text), ('gr2launcher/usb_network.py', base['usb_network.py'])]:
        if sha(data) != lock['files'][name]:
            raise ValueError('Refresh the pinned launcher copy of '+name)
    base['LAUNCHER-LICENSE.txt'] = license_text
    out = HERE/'dist'
    out.mkdir(exist_ok=True)
    release(out/'rescue-gr2.pyz', {**base, '__main__.py':base['rescue.py']})
    subprocess.run([sys.executable,'-I',str(out/'rescue-gr2.pyz'),'--help'],
                   check=True, stdout=subprocess.DEVNULL)
    if args.cli_only:
        return
    kit = inputs(lock, args.launcher)
    files = {name:(HERE/name).read_bytes() for name in FILES}
    files['LAUNCHER-LICENSE.txt'] = license_text
    for mod in PANEL:
        name = f'gr2launcher/{mod}.py'
        files[name] = kit[name]
    files['launcher-files.json'] = json.dumps(lock['files'], indent=2, sort_keys=True).encode()
    files.update({'clean-launcher/'+n:d for n,d in kit.items()})
    for name, data in files.items():
        if name.endswith('.py'):
            compile(data, name, 'exec')
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)/'gr2-launcher'
        for name, data in files.items():
            dest = folder/name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        subprocess.run(['bash','-n',str(folder/'launch.sh')], check=True)
        subprocess.run([sys.executable, '-B', 'test_rescue.py', str(folder)], cwd=HERE, check=True)
    usb = {'gr2-launcher/'+n:data for n,data in files.items()}
    for name in DOCS:
        usb[name] = (HERE/name).read_bytes()
    usb['rescue-gr2.pyz'] = (out/'rescue-gr2.pyz').read_bytes()
    release(out/'rescue-gr2-usb.zip', usb)
    src = {'rescue-gr2/'+n:(HERE/n).read_bytes() for n in SOURCE}
    src.update({'rescue-gr2/inputs/'+n:data for n,data in kit.items()})
    release(out/'rescue-gr2-source.zip', src)


if __name__ == '__main__':
    main()
