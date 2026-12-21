"""Read-only GR-2 sources. This file also runs in memory on the SSH server."""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import socket
import time
import select
import subprocess
import struct
import threading
import sys
import tarfile

ROOT = Path('/media/internal')
DISK = Path('/dev/mmcblk0')
SYS = Path('/sys/block/mmcblk0')
BLOCK = 1024 * 1024
PREFS = ('config.json', 'favourites.json', 'usb-network.json')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_disk():
    info = DISK.stat()
    require(stat.S_ISBLK(info.st_mode) and
            (SYS / 'dev').read_text().strip() == f'{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}',
            'Unexpected internal block device')
    with DISK.open('rb', buffering=0) as f:
        actual = struct.unpack('=Q', fcntl.ioctl(f, 0x80081272, bytes(8)))[0]
    size = int((SYS / 'size').read_text()) * 512
    require(size > 0 and size == actual, 'Inconsistent internal disk size')
    lines = Path('/proc/self/mountinfo').read_text().splitlines()
    mounts = {}
    for line in lines:
        left, right = line.split(' - ', 1)
        fields = left.split()
        name = fields[4]
        if name.startswith('/media/internal/'):
            raise ValueError('Unmount nested data volumes first')
        mounts[name] = (right.split()[1], fields[5].split(','), fields[3])
    for name, part in (('/boot/firmware', 1), ('/media/root-ro', 2)):
        dev, flags, _ = mounts.get(name, ('', [], ''))
        require(dev == str(DISK)+'p'+str(part) and 'ro' in flags,
                'Expected read-only GR-2 mount at '+name)
    return size, mounts


@contextlib.contextmanager
def exclusive():
    # Advisory, shared by rescue actions and remote senders. No lock file on the disk.
    with DISK.open('rb', buffering=0) as disk:
        try:
            fcntl.flock(disk, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('Another rescue operation is running') from None
        yield disk


def writes():
    # Compare completed writes and discards plus sector totals. Ignore reads.
    s = list(map(int, (SYS / 'stat').read_text().split()))
    require(len(s) >= 15, 'Missing write counters')
    return s[4], s[6], s[11], s[13]


def raw(disk, size, counters=writes):
    before = counters()
    left = size
    while left:
        data = disk.read(min(BLOCK, left))
        require(data, 'Short disk read')
        left -= len(data)
        yield data
        if (size-left) % (64*BLOCK) == 0:
            require(before == counters(), 'Disk changed during imaging. Stop all writers and retry.')
    require(before == counters(), 'Disk changed during imaging. Stop all writers and retry.')


def wanted(path):
    parts = path.split('/')
    if parts[0] in ('projects', 'user'):
        return True
    if parts[0] == 'grmega_system.json':
        return len(parts) == 1
    if parts[0] == 'gr2-launcher':
        return len(parts) == 1 or (len(parts) == 2 and parts[1] in PREFS)
    if parts[0] != 'apps':
        return False
    if len(parts) <= 2:
        return True
    if parts[2] == 'gr2-app.json':
        return len(parts) == 3
    return parts[2] in ('data', 'userdata') and parts[3:4] != ['work']


def entries(root):
    """Descend by directory fd. Do not dereference links or cross filesystems."""
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    with contextlib.ExitStack() as stack:
        top = os.open(root, flags)
        stack.callback(os.close, top)
        dev = os.fstat(top).st_dev

        def walk(fd, prefix):
            for name in sorted(os.listdir(fd)):
                path = prefix + name
                if not wanted(path):
                    continue
                st = os.stat(name, dir_fd=fd, follow_symlinks=False)
                require(st.st_dev == dev, 'Unexpected filesystem at '+path)
                info = tarfile.TarInfo(path)
                info.uid, info.gid = st.st_uid, st.st_gid
                info.mode, info.mtime = stat.S_IMODE(st.st_mode), int(st.st_mtime)
                if stat.S_ISDIR(st.st_mode):
                    info.type = tarfile.DIRTYPE
                elif stat.S_ISREG(st.st_mode):
                    info.size = st.st_size
                elif stat.S_ISLNK(st.st_mode):
                    info.type = tarfile.SYMTYPE
                    info.linkname = os.readlink(name, dir_fd=fd)
                else:
                    # No data in sockets, device nodes or named pipes.
                    continue
                yield fd, name, st, info
                if info.isdir():
                    sub = os.open(name, flags, dir_fd=fd)
                    try:
                        require(os.path.samestat(st, os.fstat(sub)), 'Directory changed')
                        yield from walk(sub, path+'/')
                    finally:
                        os.close(sub)
        yield from walk(top, '')


def fingerprint(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def walk_tar(root, digest, content):
    files = 0
    for fd, name, st, info in entries(root):
        header = info.tobuf(format=tarfile.PAX_FORMAT)
        digest.update(header)
        digest.update(repr(fingerprint(st)).encode())
        if not content:
            yield len(header) + ((info.size + 511) // 512) * 512
        else:
            yield header
        if not info.isfile():
            continue
        files += 1
        if content:
            with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                   dir_fd=fd), 'rb') as f:
                require(fingerprint(os.fstat(f.fileno())) == fingerprint(st), 'Changed '+info.name)
                left = info.size
                while left:
                    data = f.read(min(left, BLOCK))
                    require(data, 'Truncated '+info.name)
                    left -= len(data)
                    yield data
                require(fingerprint(os.fstat(f.fileno())) == fingerprint(st), 'Changed '+info.name)
            if info.size % 512:
                yield bytes(-info.size % 512)
    require(files, 'No user files found')
    yield bytes(1024) if content else 1024


def inventory(root):
    digest = hashlib.sha256()
    size = sum(walk_tar(root, digest, False))
    return size, digest.digest()


def archive(root, expected):
    digest = hashlib.sha256()
    yield from walk_tar(root, digest, True)
    require(digest.digest() == expected and inventory(root)[1] == expected,
            'User files changed. Close active applications and retry.')


def plan(mode, disk, inspect_only=False):
    size, mounts = check_disk()
    if mode == 'image':
        if not inspect_only:
            os.sync()
        return size, raw(disk, size)
    require(mode == 'data', 'Unknown mode')
    dev, _, base = mounts.get(str(ROOT), ('', [], ''))
    require(dev == str(DISK)+'p3' and base == '/', 'Internal data volume unavailable')
    size, expected = inventory(ROOT)
    return size, archive(ROOT, expected)


def header(mode, size):
    return dict(format='rescue-gr2/1', mode=mode, bytes=size, compression='zstd')


def compressed(stream, size):
    """Pipe the source through a single checksummed frame with bounded memory."""
    argv = ['/usr/bin/zstd' if sys.platform == 'linux' else 'zstd', '-q', '-1', '-T1', '--check', '--stream-size='+str(size), '-c']
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        count = 0
        errors = []

        def write():
            nonlocal count
            try:
                with proc.stdin:
                    for data in stream:
                        proc.stdin.write(data)
                        count += len(data)
                require(count == size, 'Source length changed')
            except BaseException as exc:
                errors.append(exc)

        writer = threading.Thread(target=write, daemon=True)
        writer.start()
        try:
            while data := proc.stdout.read1(BLOCK):
                yield count, data
            writer.join()
            if errors:
                raise errors[0]
            require(proc.wait() == 0, 'Zstandard compression failed')
        finally:
            if proc.poll() is None:
                proc.terminate()
            writer.join()


FRAME = struct.Struct('!QI')


# An abstract Linux socket leaves the imaged disk untouched. Backup remains
# fully standalone if the rescue display isn't running.
PROGRESS_ADDRESS = b'\0rescue-gr2-progress-v1'


class Reporter:
    def __init__(self, mode, route):
        self.mode, self.route = mode, route
        self.sock = None
        self.last = None
        self.next_update = 0

    def __enter__(self):
        if sys.platform.startswith('linux') and os.geteuid() == 0:
            try:
                self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
                self.sock.setblocking(False)
                self.sock.connect(PROGRESS_ADDRESS)
                if peer_uid(self.sock) != 0:
                    self.close()
            except OSError:
                self.close()
        self('Scan', 0, 0)
        return self

    def __call__(self, stage, done, total):
        if self.sock is None:
            return
        now = time.monotonic()
        if self.last == stage and now < self.next_update:
            return
        self.last = stage
        self.next_update = now + .25
        try:
            self.sock.send(json.dumps([self.mode,self.route,stage,done,total]).encode())
        except BlockingIOError:
            pass
        except OSError:
            self.close()

    def close(self):
        if self.sock is not None:
            self.sock.close()
            self.sock = None

    def __exit__(self, exc, *_):
        self('Failed' if exc else 'Verified', 0, 0)
        self.close()


def peer_uid(sock):
    return struct.unpack('3i',sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]


def verification_feedback(control, stored, report):
    # No paths or commands are accepted from the receiver.
    pending = b''
    while True:
        require(select.select([control], [], [], 180)[0], 'Receiver verification timed out')
        chunk = os.read(control.fileno(), 128)
        require(chunk, 'Receiver disconnected')
        pending += chunk
        while b'\n' in pending:
            line, pending = pending.split(b'\n', 1)
            if line == b'VERIFIED':
                return
            require(line.startswith(b'VERIFY ') and line[7:].isdigit(), 'Invalid verification response')
            count = int(line[7:])
            require(0 <= count <= stored, 'Invalid verification count')
            report('Verify', count, stored)
        require(len(pending) < 64, 'Invalid verification response')


def send(mode, out, inspect_only=False, control=None):
    with exclusive() as disk, (contextlib.nullcontext() if inspect_only
                               else Reporter(mode,'SSH')) as report:
        size, stream = plan(mode, disk, inspect_only)
        meta = header(mode, size)
        if not inspect_only and control is not None and report.sock is not None:
            meta['feedback'] = True
        out.write(json.dumps(meta).encode()+b'\n')
        out.flush()
        if inspect_only:
            return
        digest = hashlib.sha256()
        stored = 0
        report('Copy', 0, size)
        for done, block in compressed(stream, size):
            digest.update(block)
            out.write(FRAME.pack(done, len(block)))
            out.write(block)
            stored += len(block)
            report('Copy', done, size)
        out.write(FRAME.pack(size, 0))
        out.write(digest.hexdigest().encode()+b'\n')
        out.flush()
        if meta.get('feedback'):
            report('Verify', 0, stored)
            verification_feedback(control, stored, report)
