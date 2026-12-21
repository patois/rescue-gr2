"""Portable, bounded-memory receiving, verification and reassembly."""
import contextlib
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import stat
import subprocess
import sys
import time
import base64
import zlib
import shlex
import getpass

from source import BLOCK, FRAME, Reporter, compressed, exclusive, header, plan, require

PART = 1024**3
RESERVE = 16 * 1024**2


def emit(stage, done, total):
    pass


def check_header(meta):
    size = meta['bytes']
    require(type(size) is int and 0 < size <= 16 * 1024**4 and
            meta['compression'] == 'zstd' and meta['mode'] in ('data', 'image') and meta['format'] == 'rescue-gr2/1',
            'Invalid backup header')
    return size


def filename(mode):
    return 'gr2-sd.img.zst' if mode == 'image' else 'gr2-data.tar.zst'


def part_name(number):
    return f'part-{number:05d}'


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read_parts(folder, meta, progress=emit, output=None):
    check_header(meta)
    total = meta['compressed_bytes']
    require(type(total) is int and total > 0, 'Missing compressed size')
    done = 0
    digest = hashlib.sha256()
    parts = meta['parts']
    require(isinstance(parts, list) and 0 < len(parts) <= 65536, 'Invalid part count')
    for i, record in enumerate(parts):
        path = folder / (filename(meta['mode']) if len(parts) == 1 else part_name(i))
        size = record['bytes']
        require(type(size) is int and 0 < size <= (PART if len(parts)>1 else total) and done+size <= total,
                'Invalid part size')
        part = hashlib.sha256()
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as f:
            s = os.fstat(fd)
            require(stat.S_ISREG(s.st_mode) and s.st_size == size, 'Invalid '+path.name)
            while data := f.read(BLOCK):
                part.update(data)
                digest.update(data)
                done += len(data)
                if output:
                    output.write(data)
                progress('Verify', done, total)
        require(part.hexdigest() == record['sha256'], 'Checksum mismatch in '+path.name)
    require(done == total and digest.hexdigest() == meta['sha256'], 'Incomplete or corrupt backup')


def manifest(folder):
    require(not folder.name.endswith('.partial'), 'Unfinished backup')
    path = folder / 'manifest.json'
    require(not path.is_symlink() and path.is_file() and path.stat().st_size <= 8*1024**2,
            'Invalid or missing manifest')
    meta = json.loads(path.read_text())
    check_header(meta)
    return meta


def join(folder, target, progress=emit):
    meta = manifest(folder)
    require(target.name.endswith('.tar.zst' if meta['mode'] == 'data' else '.img.zst'),
            'Choose .tar.zst for user data or .img.zst for a disk image')
    with target.open('xb') as f:
        try:
            read_parts(folder, meta, progress, f)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            target.unlink(missing_ok=True)
            raise


def save(destination, info, stream, progress=emit, finish=None, *, split=True, verified=None):
    total = check_header(info)
    require(shutil.disk_usage(destination).free > RESERVE, 'Not enough free space')
    now = datetime.now(timezone.utc)
    name = f"GR2-{info['mode']}-{now:%Y%m%d-%H%M%S}-{secrets.token_hex(4)}"
    final = destination / name
    folder = destination / (name+'.partial')
    folder.mkdir(mode=0o700)
    parts, stored, out = [], 0, None
    next_check = 0
    digest = hashlib.sha256()

    def seal():
        out.flush()
        os.fsync(out.fileno())
        out.close()
        parts.append(dict(bytes=used, sha256=part.hexdigest()))

    try:
        for done, block in stream:
            require(0 <= done <= total, 'Invalid progress from sender')
            if stored >= next_check:
                require(shutil.disk_usage(destination).free >= RESERVE + len(block),
                        'Destination full. Incomplete backup retained as .partial')
                next_check = stored + 4*BLOCK
            data = memoryview(block)
            while data:
                if out is None:
                    out = (folder / part_name(len(parts))).open('xb')
                    part, used = hashlib.sha256(), 0
                piece = data[:PART-used] if split else data
                out.write(piece)
                digest.update(piece)
                part.update(piece)
                used += len(piece)
                stored += len(piece)
                data = data[len(piece):]
                if split and used == PART:
                    seal()
                    out = None
            progress('Copy', done, total)
        if out is not None:
            seal()
            out = None
        require(stored > 0, 'Empty compressed stream')
        if finish:
            finish(digest.hexdigest())
        if len(parts) == 1:
            file = filename(info['mode'])
            (folder/part_name(0)).rename(folder/file)
            with (folder/(file+'.sha256')).open('x') as side:
                side.write(digest.hexdigest()+'  '+file+'\n')
                side.flush()
                os.fsync(side.fileno())
        progress('Copy', total, total)
        meta = dict(info, created_utc=now.isoformat(), sha256=digest.hexdigest(),
                    compressed_bytes=stored, parts=parts)
        read_parts(folder, meta, progress)
        with (folder / 'manifest.json').open('x') as f:
            json.dump(meta, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        sync_dir(folder)
        if verified:
            verified()
        require(not final.exists(), 'Backup destination already exists')
        folder.rename(final)
        sync_dir(destination)
        return final
    finally:
        if out is not None:
            out.close()


def usb_mounts():
    """Only direct, mounted local USB block volumes, never internal or network storage."""
    import re
    result = []
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        left, right = line.split(' - ', 1)
        fields = left.split()
        path = Path(re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), fields[4]))
        if path.parent != Path('/media') or path.name in ('internal','root-ro','root-rw'):
            continue
        if fields[3] != '/' or 'rw' not in fields[5].split(','):
            continue
        device = Path(right.split()[1])
        try:
            st = device.stat()
            if not stat.S_ISBLK(st.st_mode):
                continue
            key = f'{os.major(st.st_rdev)}:{os.minor(st.st_rdev)}'
            block = (Path('/sys/dev/block') / key).resolve(strict=True)
            if any(re.fullmatch(r'usb[0-9]+', p.name) for p in block.parents):
                result.append((path, int(fields[0])))
        except OSError:
            continue
    return sorted(result)


@contextmanager
def volume(selection):
    path, mount_id = selection
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = Path(f'/proc/self/fdinfo/{fd}').read_text().splitlines()
        require(f'mnt_id:\t{mount_id}' in info and selection in usb_mounts(),
                'USB mount changed. Select drive again')
        yield Path(f'/proc/self/fd/{fd}')
    finally:
        os.close(fd)


def local(selection, mode, progress=emit, *, notify=True):
    observer = Reporter(mode, 'USB') if notify else contextlib.nullcontext(emit)
    with volume(selection) as dest, exclusive() as disk, observer as report:
        def update(stage, done, total):
            progress(stage, done, total)
            report(stage, done, total)
        update('Scan', 0, 0)
        size, stream = plan(mode, disk)
        with contextlib.closing(compressed(stream, size)) as blocks:
            path = save(dest, header(mode, size), blocks, update)
        return selection[0] / path.name


def receive(proc, mode, destination, progress=emit, *, split=True):
    incoming = proc.stdout
    info = json.loads(incoming.readline(4096))
    size = check_header(info)
    feedback = info.pop("feedback", False)
    require(info['mode'] == mode, 'Unexpected source mode')

    def chunks():
        while True:
            frame = incoming.read(FRAME.size)
            require(len(frame) == FRAME.size, 'SSH stream interrupted')
            done, length = FRAME.unpack(frame)
            require(length <= BLOCK and done <= size, 'Invalid block')
            if not length:
                require(done == size, 'Source ended early')
                return
            data = incoming.read(length)
            require(len(data) == length, 'Interrupted SSH block')
            yield done, data

    def complete():
        if feedback:
            proc.stdin.write(b'VERIFIED\n')
            proc.stdin.close()
        require(incoming.read(1) == b'' and proc.wait() == 0, 'Remote backup failed')

    def finish(digest):
        require(incoming.readline(66) == digest.encode()+b'\n',
                'Missing or invalid remote checksum')
        if not feedback:
            complete()

    next_update = 0

    def update(stage, done, total):
        nonlocal next_update
        progress(stage, done, total)
        if feedback and stage == 'Verify' and time.monotonic() >= next_update:
            proc.stdin.write(f'VERIFY {done}\n'.encode())
            proc.stdin.flush()
            next_update = time.monotonic()+.5

    if destination is None:
        require(incoming.read(1) == b'' and proc.wait() == 0, 'Remote inspection failed')
        return info
    return save(destination, info, chunks(), update, finish, split=split,
                verified=complete if feedback else None)


def pull(host, mode, destination, progress=emit, auth='password', *, split=False):
    # Send the fixed reader in memory. No remote installation, PTY or staging file.
    require(host and not host.startswith('-') and not any(c.isspace() for c in host),
            'Use an SSH host name or alias')
    if hasattr(__loader__, 'get_data'):
        code = __loader__.get_data(str(Path(__file__).with_name('source.py')))
    else:
        code = Path(__file__).with_name('source.py').read_bytes()
    code += f'\nsend({mode!r},sys.stdout.buffer,{destination is None!r},sys.stdin.buffer.raw)\n'.encode()
    encoded = base64.b64encode(zlib.compress(code)).decode()
    script = f"import base64,zlib;exec(zlib.decompress(base64.b64decode('{encoded}')))"
    command = ['/usr/bin/python3', '-I', '-B', '-c', script]
    secret = b''
    if auth == 'password':
        require(sys.stdin.isatty(), 'Run in a terminal for sudo, or use --sudo noninteractive')
        secret = (getpass.getpass('GR-2 sudo password (SSH may prompt separately): ')+'\n').encode()
        command = ['sudo', '-k', '-S', '-p', '', '--'] + command
    elif auth == 'noninteractive':
        command = ['sudo', '-n', '--'] + command
    args = ['ssh', '-T', '-o', 'ClearAllForwardings=yes', '-o', 'ServerAliveInterval=15',
            '-o', 'ServerAliveCountMax=3', '--', host, shlex.join(command)]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            proc.stdin.write(secret)
            proc.stdin.flush()
            if destination is None:
                proc.stdin.close()
            return receive(proc, mode, destination, progress, split=split)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    proc.kill()


def inspect_zst(path):
    """Check a standalone legacy or joined backup without extracting files."""
    import struct
    require(path.is_file(), 'Select a regular file')
    result = {}
    sidecar = Path(str(path)+'.sha256')
    if sidecar.exists():
        require(sidecar.is_file() and sidecar.stat().st_size < 4096, 'Invalid checksum file')
        expected = sidecar.read_text().split()
        with path.open('rb') as f:
            require(expected and hashlib.file_digest(f, 'sha256').hexdigest() == expected[0],
                    'Sidecar checksum mismatch')
        result['sha256_match'] = True
    with subprocess.Popen(['zstd','-qdc','--',str(path)], stdout=subprocess.PIPE) as proc:
        first = proc.stdout.read(512)
        end = None
        if first[257:262] == b'ustar':
            result['kind'] = 'tar'
        elif first[510:] == b'\x55\xaa':
            result['kind'] = 'MBR candidate'
            entries = []
            for slot in range(446, 510, 16):
                kind = first[slot+4]
                start, sectors = struct.unpack_from('<II', first, slot+8)
                if kind and sectors:
                    entries.append(dict(type=kind, first_sector=start, sectors=sectors))
            result['partitions'] = entries
            if entries:
                end = max(p['first_sector']+p['sectors'] for p in entries)*512
        else:
            result['kind'] = 'unknown'
        count = len(first)
        nonzero = False
        while data := proc.stdout.read(4*BLOCK):
            if end and count+len(data)>end:
                extra = data[max(0,end-count):]
                nonzero |= extra.count(0) != len(extra)
            count += len(data)
        require(proc.wait() == 0, 'Invalid or truncated Zstandard file')
        result.update(decoded_bytes=count, compressed_bytes=path.stat().st_size)
        if end:
            require(count >= end, 'Image ends before last MBR partition')
            result.update(bytes_past_last_partition=count-end, nonzero_tail=nonzero)
    return result
