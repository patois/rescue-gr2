"""Read-only inventory and explicit, reversible launcher maintenance."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import json
import secrets

import backup
from source import ROOT, DISK, check_disk, exclusive, require

HERE = Path(__file__).resolve().parent
ENGINE = {
    '0be6f93707e8ce0e18837732a2795dafc8c8df395d169dc5e04623b7eb6297a4': '1.8.4',
    '09ef52000a93ff0d4c1cf570c618846b51ce9d9847d76b38de6da13ebcf82200': '1.9.0',
}
HOOK = {
    'a5a3ab6051a33d7dc642e485aaa236ebcf53e1c9945d4d61bbbde3beb34789bf': 'earlier',
    'd4bf218db45bf1844d1ef734d8243cb7216cabda03e7404def303c4442ed7f34': 'current',
}
RUNRS = 'de9171cb642ac4883b82a74f4d7a2a258e549ad4ce4cf8954a5fc61d80ff1925'
MARK = b'rescue-gr2 bypass v1\n'


def sha(path):
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 64*1024**2:
        return 'missing or not regular'
    return hashlib.sha256(path.read_bytes()).hexdigest()


def status():
    engine = sha(Path('/home/gr2/ursengine'))
    hook = sha(Path('/usr/local/libexec/gr2-boot-hook.py'))
    run = sha(Path('/home/gr2/runrs'))
    result = dict(engine=ENGINE.get(engine, 'unknown'), engine_sha256=engine,
                  hook=HOOK.get(hook, 'unknown'), hook_sha256=hook,
                  patched_runrs_match=run == RUNRS, runrs_sha256=run,
                  usb=[dict(path=str(p), free=shutil.disk_usage(p).free) for p, _ in backup.usb_mounts()])
    try:
        size, mounts = check_disk()
        result['disk_bytes'] = size
        result['data_mounted'] = mounts.get(str(ROOT), [None])[0] == str(DISK)+'p3'
        if result['data_mounted']:
            result['data_free'] = shutil.disk_usage(ROOT).free
            result['launcher_disabled'] = (ROOT/'gr2-launcher/disabled').exists()
    except (OSError, ValueError) as exc:
        result['storage_error'] = str(exc)
    return result


def launcher_path():
    _, mounts = check_disk()
    device, flags, base = mounts.get(str(ROOT), ('', [], ''))
    require(device == str(DISK)+'p3' and base == '/' and 'rw' in flags, 'No writable data partition')
    target = ROOT/'gr2-launcher'
    require(not target.is_symlink(), 'Refusing launcher symlink')
    return target


def marker(operation):
    with exclusive():
        root = launcher_path()
        path = root/'disabled'
        if operation == 'disable':
            with path.open('xb') as f:
                f.write(MARK)
                f.flush()
                os.fsync(f.fileno())
        else:
            require(operation == 'enable' and not path.is_symlink() and path.is_file()
                    and path.stat().st_size == len(MARK) and path.read_bytes() == MARK,
                    'Only rescue-created markers can be removed')
            path.unlink()
        backup.sync_dir(root)
    return 'Internal launcher '+operation+'d for next boot'


def fresh_launcher():
    """Install only into a missing location. Never replace custom code or settings."""
    with exclusive():
        dest = launcher_path()
        require(not dest.exists(), 'Launcher exists. Disable it or repair it manually.')
        kit = HERE/'clean-launcher'
        expected = json.loads((HERE/'launcher-files.json').read_text())
        stage = ROOT/('.rescue-install-'+secrets.token_hex(8))
        stage.mkdir(mode=0o755)
        try:
            for name, digest in expected.items():
                require(not Path(name).is_absolute() and '..' not in Path(name).parts,
                        'Invalid package path')
                src, dst = kit/name, stage/name
                dst.parent.mkdir(parents=True, exist_ok=True)
                require(sha(src) == digest, 'Damaged launcher package')
                with dst.open('xb') as f:
                    f.write(src.read_bytes())
                    f.flush()
                    os.fsync(f.fileno())
                dst.chmod(0o755 if name == 'launch.sh' else 0o644)
                require(sha(dst) == digest, 'Launcher write failed')
            require({'launch.sh','launcher.py','config.json'} <= expected.keys(), 'Incomplete package')
            require(not dest.exists(), 'Launcher appeared during install')
            stage.rename(dest)
            backup.sync_dir(ROOT)
        finally:
            if stage.exists():
                shutil.rmtree(stage)
    return 'Clean launcher installed for next boot'


def logs(selection):
    with backup.volume(selection) as dest, exclusive():
        target = dest/('GR2-log-'+secrets.token_hex(4)+'.txt')
        with target.open('xb') as f:
            f.write((json.dumps(status(), indent=2)+'\n').encode())
            f.flush()
            subprocess.run(['journalctl','-b','-u','rs.service','-n','300','--no-pager'],
                           stdout=f, check=True, timeout=15)
            os.fsync(f.fileno())
        backup.sync_dir(dest)
        return 'Saved '+target.name
