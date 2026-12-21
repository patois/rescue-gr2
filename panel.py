"""Rescue console for the optional USB boot path. CLI commands never import SDL."""
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor
import os
import signal
import time
from pathlib import Path
import threading
import shutil
import textwrap

import backup
import service
import source

from gr2launcher.graphics import SDL
from gr2launcher.touch import Touch
from gr2launcher.hardware import Reader
from gr2launcher.panel_input import PanelInput
import network

INK = (14, 23, 33)
PANE = (26, 40, 54)
TEAL = (87, 223, 188)
WHITE = (235, 243, 246)
MUTED = (167, 188, 206)
GOLD = (251, 193, 104)
ACTIONS = (
    ('User data', 'Projects / samples / settings / app data. Saves a TAR.ZST archive.'),
    ('Full image', 'All partitions including free space and secrets. Saves an IMG.ZST file.'),
    ('USB network / SSH', 'Manage live SSH access and rescue startup settings.'),
    ('System check', 'Check storage and firmware hashes'),
    ('Export log', 'Copy recent boot logs to USB'),
    ('Internal launcher', 'Bypass or install a missing launcher'),
    ('USB drive', 'Select a mounted destination'),
    ('Original synth', 'Leave rescue and continue startup'),
)
BUTTONS = ('WIN','FIL','MIX','ENV','MOD','EFX','PEQ','MAC')


def gib(size):
    return f'{size / 1024**3:.2f} GiB'


def drive_list():
    return [(drive, shutil.disk_usage(drive[0]).free) for drive in backup.usb_mounts()]


class Console:
    def __init__(self, executor, net=None):
        self.executor = executor
        self.index = 0
        self.drive = None
        self.free = 0
        self.progress = None
        self.pending = None
        self.job = None
        self.cancel = threading.Event()
        self.cancellable = False
        self.exit = False
        self.fingers = {}
        self.message = [ACTIONS[0][1], 'Select to review before saving.']
        self.net = net
        self.network_row = None
        self.toggle = None
        self.refresh()

    def refresh(self, advance=False):
        drives = drive_list()
        if not drives:
            self.drive, self.free = None, 0
            return
        slots = [item[0] for item in drives]
        if self.drive in slots:
            index = (slots.index(self.drive) + int(advance)) % len(slots)
        else:
            index = 0
        self.drive, self.free = drives[index]

    def progress_update(self, phase, done, total):
        if self.cancel.is_set():
            raise ValueError('Cancelled. Ignore the partial folder.')
        self.progress = (phase, done, total)

    def start(self, action, cancellable=False):
        self.fingers.clear()
        self.cancel.clear()
        self.cancellable = cancellable
        self.message = ['Working. Keep power and USB connected.']
        self.job = self.executor.submit(action)

    def tick(self):
        if self.net:
            self.net.tick(time.monotonic())
        if self.job and self.job.done():
            try:
                result = self.job.result()
                self.message = result if isinstance(result, list) else [str(result)]
            except Exception as exc:
                self.message = ['Action stopped', str(exc)]
            self.job = self.progress = None
            self.cancellable = False
            self.fingers.clear()
            try:
                self.refresh()
            except OSError:
                self.drive = None

    def back(self):
        self.fingers.clear()
        if self.network_row is not None:
            if self.toggle is None:
                self.network_row = None
            self.toggle = None
            return
        if self.job:
            if self.cancellable:
                self.cancel.set()
                self.message = ['Cancelling. Wait for the operation to stop.']
        else:
            self.pending = None
            self.message = ['Select an action.']

    def select(self, index):
        if not self.job:
            self.pending = self.network_row = self.toggle = None
            self.index = index % len(ACTIONS)
            self.fingers.clear()
            self.message = [ACTIONS[self.index][1]]

    def activate(self):
        if self.job:
            return
        self.fingers.clear()
        if self.network_row is not None:
            state = self.net.snapshot()
            if state['busy']:
                return
            if self.toggle is not None:
                self.net.request(self.toggle)
                self.toggle = None
            elif self.network_row == 1:
                self.toggle = dict(action='startup', enabled=not state['startup'])
            elif state['enabled'] is not None:
                self.toggle = dict(action='set', enabled=not state['enabled'])
            return
        if self.pending:
            action, cancellable = self.pending
            self.pending = None
            self.start(action, cancellable)
            return
        idx = self.index
        drive = self.drive
        if idx in (0, 1, 4) and not drive:
            self.message = ['No USB destination. Insert a drive', 'then choose USB drive to scan again.']
            return
        if idx in (0, 1):
            mode = 'image' if idx else 'data'
            self.message = (['Entire disk including unused space.', 'Contains private files and keys.'] if idx
                            else ['Projects / user files / settings /', 'app data and launcher preferences.'])
            self.message.append('Write and verify on '+drive[0].name+'?')
            def save():
                path = backup.local(drive, mode, self.progress_update)
                return ['Backup verified', path.name]
            self.pending = save, True
        elif idx == 2:
            self.network_row = 0
        elif idx == 3:
            def check():
                s = service.status()
                return ['Engine '+s['engine']+' / Hook '+s['hook'],
                        'Startup script '+('matched' if s['patched_runrs_match'] else 'unrecognized'),
                        s.get('storage_error') or 'Internal disk '+gib(s['disk_bytes']),
                        'Data free '+gib(s['data_free']) if 'data_free' in s else 'Data unavailable']
            self.start(check)
        elif idx == 4:
            self.message = ['Save logs to '+drive[0].name+'?', 'Logs may include private filenames.']
            self.pending = lambda: service.logs(drive), False
        elif idx == 5:
            root = source.ROOT/'gr2-launcher'
            if not root.exists():
                self.message = ['Install a clean launcher?', 'Only a missing installation can be created.']
                self.pending = service.fresh_launcher, False
            else:
                op = 'enable' if (root/'disabled').exists() else 'disable'
                self.message = [op+' internal launcher on next boot?', 'No apps or settings will be removed.']
                self.pending = lambda: service.marker(op), False
        elif idx == 6:
            self.refresh(True)
            self.message = ['USB destinations refreshed.', 'Select again to cycle drives.']
        elif idx == 7:
            self.message = ['Continue to the original synth?', 'Wait for any SSH transfers to finish.']
            self.pending = self.leave, False

    def leave(self):
        try:
            with source.exclusive():
                self.exit = True
        except FileNotFoundError:
            self.exit = True
        return 'Returning to stock'

    def panel(self, event):
        kind, name, value = event
        if kind == 'recovery':
            self.back()
            if name == 'stock' and not self.job:
                self.start(self.leave)
            elif not self.job:
                self.select(0)
        elif kind == 'turn' and name == 'OP':
            self.move(-value)
        elif kind == 'button' and value:
            if name == 'OP_PUSH':
                self.activate()
            elif name == 'SETTINGS':
                self.back()
            elif name in BUTTONS:
                self.select(BUTTONS.index(name))

    def move(self, delta):
        if self.network_row is None:
            self.select(self.index + delta)
        else:
            self.network_row = (self.network_row + delta) % 2
            self.toggle = None
            self.fingers.clear()

    def contact(self, event):
        kind, ident, x, y = event
        zone = None
        if self.network_row is not None:
            if 28 <= x < 996 and 114 <= y < 334 and (y-114)%110 < 98:
                zone = (y-114)//110
        elif 28 <= x < 516 and 100 <= y < 548 and (y-100)%56 < 50:
            zone = (y-100)//56
        if 470 <= y < 540:
            if 550 <= x < 741:
                zone = 'back'
            if 755 <= x < 996:
                zone = 'go'
        if kind == 'down':
            self.fingers[ident] = zone
        elif kind == 'up' and self.fingers.pop(ident, None) == zone and zone is not None:
            if zone == 'back':
                self.back()
            elif zone == 'go':
                self.activate()
            else:
                if self.network_row is not None:
                    self.network_row = zone
                    self.toggle = None
                    self.fingers.clear()
                else:
                    self.select(zone)
        elif kind == 'cancel' or self.fingers.get(ident) != zone:
            self.fingers.pop(ident, None)

    def draw_network(self, s):
        state = self.net.snapshot()
        s.text('USB NETWORK / SSH', 30, 34, 4, TEAL)
        s.text('RESCUE SETTINGS', 798, 43, 2, MUTED)
        live = ('BUSY' if state['busy'] else 'UNKNOWN' if state['enabled'] is None
                else 'ON' if state['enabled'] else 'OFF')
        rows = [('USB NETWORK / SSH', 'Connect or disconnect USB networking now.', live),
                ('CHECK AT RESCUE START', 'Ensure USB networking and SSH are on when this stick boots.',
                 'ON' if state['startup'] else 'OFF')]
        for i, (title, hint, label) in enumerate(rows):
            y = 114+i*110
            s.rect(28,y,968,98,PANE)
            if i == self.network_row:
                s.rect(28,y,6,98,TEAL)
            s.text(title,52,y+18,3,TEAL if i == self.network_row else WHITE)
            s.text(hint,52,y+60,2,MUTED)
            s.text(label,840,y+35,3,GOLD if label!='ON' else TEAL)
        ip = ' / '.join(state['addresses']) or 'NO USB IP ADDRESS'
        s.text(ip,32,356,3,WHITE,50)
        detail = state['error'] or 'Use rescue-gr2.pyz pull on your computer to save a backup.'
        if self.toggle:
            if self.toggle['action'] == 'set':
                detail = ('Start SSH on trusted networks only. USB audio may reconnect.'
                          if self.toggle['enabled'] else 'Disconnect USB networking? Active USB SSH sessions will end.')
            else:
                detail = 'Save this startup setting on the rescue stick only?'
        s.text(detail,32,406,2,GOLD if self.toggle or state['error'] else MUTED,78)
        s.rect(550,470,191,70,PANE)
        s.text('CANCEL' if self.toggle else 'BACK',590,494,3,WHITE)
        s.rect(755,470,241,70,GOLD if self.toggle else TEAL)
        s.text('CONFIRM' if self.toggle else 'TOGGLE',811,494,3,INK)
        s.text('OPERATOR  MOVE / PUSH SELECT     MENU  BACK',30,569,2,MUTED)

    def draw(self, s):
        s.clear(INK)
        if self.network_row is not None:
            self.draw_network(s)
            s.present()
            return
        s.text('GR-2', 30, 30, 4, TEAL)
        s.text('RESCUE', 150, 30, 4, WHITE)
        s.text('USB  /  RECOVERY AND BACKUP', 668, 38, 2, MUTED)
        s.rect(28, 79, 968, 2, PANE)
        for i, (name, _) in enumerate(ACTIONS):
            y = 100+i*56
            active = i == self.index
            s.rect(28, y, 488, 50, TEAL if active else PANE)
            s.text(str(i+1), 46, y+18, 2, INK if active else MUTED)
            s.text(name, 86, y+14, 3, INK if active else WHITE)
        s.rect(550, 100, 446, 105, PANE)
        s.text('DESTINATION', 568, 116, 2, TEAL)
        s.text(str(self.drive[0]) if self.drive else 'No writable USB drive', 568, 145, 2, WHITE, 34)
        s.text(gib(self.free)+' free' if self.drive else 'Select USB drive to scan', 568, 173, 2, MUTED)
        s.text(ACTIONS[self.index][0], 550, 240, 3, WHITE)
        lines = [line for text in self.message for line in textwrap.wrap(text, width=36)]
        for i, line in enumerate(lines[:5]):
            s.text(line, 550, 287+i*23, 2, GOLD if self.pending else MUTED, 37)
        if self.progress:
            phase, done, total = self.progress
            s.text(phase+'  '+gib(done)+' / '+gib(total), 550, 401, 2, TEAL)
            s.rect(550, 431, 446, 8, PANE)
            if total:
                s.rect(550, 431, int(446*done/total), 8, TEAL)
        s.rect(550, 470, 191, 70, PANE)
        s.text('CANCEL' if self.pending or self.cancellable else 'WAIT' if self.job else 'BACK', 590, 494, 3, WHITE)
        s.rect(755, 470, 241, 70, GOLD if self.pending else TEAL if not self.job else PANE)
        s.text('CONFIRM' if self.pending else 'WORKING' if self.job else 'SELECT',
               811, 494, 3, MUTED if self.job else INK)
        s.text('OPERATOR  MOVE / PUSH SELECT     MENU  BACK     TOP BUTTONS  SELECT ROW', 30, 569, 2, MUTED)
        s.present()


def run():
    fd = int(os.environ['GR2_BOOT_STATUS_FD'])
    os.set_inheritable(fd, False)
    stopping = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stopping.set())
    with ExitStack() as stack:
        def own(item):
            stack.callback(item.close)
            return item
        reader = own(Reader('hardware'))
        keys = own(PanelInput(reader))
        touch = own(Touch())
        screen = own(SDL())
        net = own(network.controls(Path(__file__).resolve().parent))
        console = Console(stack.enter_context(ThreadPoolExecutor(max_workers=1)), net)
        ping = 0
        while not console.exit and not stopping.is_set():
            console.tick()
            for event, _ in keys.poll():
                console.panel(event)
            touch.poll()
            for event in touch.poll_contacts():
                console.contact(event)
            for event in screen.events():
                if event[0] == 'quit':
                    console.back()
                    if not console.job:
                        console.start(console.leave)
                if event[0] == 'key' and event[2]:
                    key = event[1]
                    if key == 13:
                        console.activate()
                    elif key == 27:
                        console.back()
                    elif key in (1073741905,1073741906):
                        console.move(1 if key == 1073741905 else -1)
            console.draw(screen)
            now = time.monotonic()
            if not ping or now-ping >= 1:
                os.write(fd, b'PING\n' if ping else b'READY\n')
                ping = now
            time.sleep(.025)
        console.cancel.set()
