"""Install a verified rescue folder on an already mounted removable drive."""
import argparse
import hashlib
from pathlib import Path
import os
import stat
import tempfile
import zipfile


def install(archive, drive):
    target = drive/'gr2-launcher'
    if not drive.is_dir() or target.exists() or target.is_symlink():
        raise ValueError('Choose an existing mount without a gr2-launcher folder')
    side = archive.with_name(archive.name+'.sha256')
    expected = side.read_text().split()[0]
    with archive.open('rb') as f, tempfile.TemporaryDirectory(dir=drive, prefix='.rescue-') as name:
        if hashlib.file_digest(f, 'sha256').hexdigest() != expected:
            raise ValueError('Rescue ZIP checksum mismatch')
        stage = Path(name)
        seen = set()
        with zipfile.ZipFile(f) as z:
            for info in z.infolist():
                path = Path(info.filename)
                if (path.is_absolute() or '..' in path.parts or '\\' in info.filename or
                        stat.S_ISLNK(info.external_attr>>16) or path in seen):
                    raise ValueError('Unsafe archive entry')
                if not path.parts or path.parts[0] != 'gr2-launcher':
                    continue
                seen.add(path)
                out = stage/path
                out.parent.mkdir(parents=True,exist_ok=True)
                payload = z.read(info)
                with out.open('xb') as dest:
                    dest.write(payload)
                    dest.flush()
                    os.fsync(dest.fileno())
                if out.read_bytes() != payload:
                    raise ValueError('Read-back failed for '+info.filename)
        root = stage/'gr2-launcher'
        if not (root/'launch.sh').is_file() or not (root/'panel.py').is_file() or (root/'disabled').exists():
            raise ValueError('Incomplete rescue package')
        if target.exists() or target.is_symlink():
            raise ValueError('Target appeared during installation')
        root.rename(target)
    return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('drive', type=Path)
    args = parser.parse_args()
    print(install(args.archive,args.drive))
