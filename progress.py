"""Receive backup progress locally on Linux without writing to internal storage."""
import json
import socket
import time

from source import PROGRESS_ADDRESS, peer_uid


class Listener:
    def __init__(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        try:
            self.sock.setblocking(False)
            self.sock.bind(PROGRESS_ADDRESS)
            self.sock.listen(4)
        except OSError:
            self.sock.close()
            raise
        self.peer = None

    def poll(self):
        for _ in range(16):
            try:
                if self.peer is None:
                    conn, _ = self.sock.accept()
                    conn.setblocking(False)
                    if peer_uid(conn) != 0:
                        conn.close()
                        continue
                    self.peer = conn
                packet = self.peer.recv(512)
                if not packet:
                    self.peer.close()
                    self.peer = None
                    yield None
                    continue
                mode, route, phase, done, total = json.loads(packet)
                if (mode in ('data','image') and route in ('USB','SSH') and
                        phase in ('Scan','Copy','Verify','Verified','Failed') and
                        type(done) is int and type(total) is int and 0 <= done <= total):
                    yield mode,route,phase,done,total
            except BlockingIOError:
                return
            except (OSError,ValueError,TypeError):
                if self.peer is not None:
                    self.peer.close()
                    self.peer = None
                    yield None
                return

    def close(self):
        if self.peer is not None:
            self.peer.close()
        self.sock.close()


def elapsed(seconds):
    h, remain = divmod(int(seconds), 3600)
    m, s = divmod(remain,60)
    return f'{h:02}:{m:02}:{s:02}'


def amount(n):
    return f'{n/1024**3:.2f} GiB' if n >= 1024**3 else f'{n/1024**2:.1f} MiB'


def draw(s, mode, route, progress, started, hint):
    phase, done, total = progress
    white, muted = (235,243,246), (167,188,206)
    accent = (87,223,188) if phase != 'Verify' else (129,193,255)
    now = time.monotonic()
    title = 'FULL DISK IMAGE' if mode == 'image' else 'USER DATA'
    s.text('GR-2  /  BACKUP',44,38,3,accent)
    s.text('ELAPSED  '+elapsed(now-started),672,38,3,muted)
    s.rect(44,91,936,2,(42,61,79))
    s.text(title,44,138,4,white)
    s.text(route,44,194,3,muted,50)
    label = dict(Scan='PREPARING',Copy='COPYING',Verify='VERIFYING')
    s.text(label[phase],44,287,4,accent)
    if total:
        percentage = f'{min(100,done*1000//total/10):.1f}%'
        s.text(percentage,980-len(percentage)*42,262,7,white)
    s.rect(44,343,936,26,(38,57,76))
    if total:
        s.rect(44,343,936*done//total,26,accent)
        s.text(amount(done)+'  /  '+amount(total),44,395,3,white)
        s.text('ARCHIVE BYTES' if phase=='Verify' else 'SOURCE BYTES',786,400,2,muted)
    else:
        s.rect(44+int(abs((now*330)%1600-800)),343,136,26,accent)
        s.text('CHECKING SOURCE FILES',44,395,3,white)
    s.rect(44,471,936,2,(42,61,79))
    s.text('CONTROLS LOCKED  /  KEEP POWER AND USB CONNECTED',44,506,3,(251,193,104))
    s.text(hint,44,555,2,muted,77)
