#!/usr/bin/env python3
"""GR-2 rescue commands. No SDL, launcher or panel imports on the CLI."""
import argparse
import json
import os
from pathlib import Path
import sys
import subprocess
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import backup
import source
import service


def mode_option(parser):
    parser.add_argument('--image', action='store_true',
                        help='Read entire internal disk including free space and secrets')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    for name in ('pull', 'probe'):
        p = sub.add_parser(name, help='Computer: '+('receive a backup' if name == 'pull' else 'inspect size only'))
        p.add_argument('host', help='SSH alias or gr2@address')
        if name == 'pull':
            p.add_argument('destination', type=Path, help='Existing computer directory')
            p.add_argument('--split', action='store_true', help='Split output into 1 GiB parts')
        p.add_argument('--sudo', choices=('password','noninteractive','none'), default='password')
        mode_option(p)
    p = sub.add_parser('usb', help='Instrument: save to a mounted USB volume')
    p.add_argument('mount', type=Path)
    mode_option(p)
    p = sub.add_parser('inspect', help='Check a standalone .zst file without extracting')
    p.add_argument('file', type=Path)
    for name in ('verify','join'):
        p = sub.add_parser(name, help='Verify parts'+(' and assemble a new .tar.zst or .img.zst' if name == 'join' else ''))
        p.add_argument('folder', type=Path)
        if name == 'join':
            p.add_argument('target', type=Path)
    sub.add_parser('status', help='Instrument: check storage, firmware and USB destinations')
    p = sub.add_parser('launcher', help='Instrument: manage the internal launcher bypass')
    p.add_argument('operation', choices=('disable','enable'))
    p = sub.add_parser('network', help='Instrument: inspect or change USB networking')
    p.add_argument('operation', choices=('status','on','off'))
    p.add_argument('--confirm-disconnect', action='store_true', help='Allow disconnecting USB SSH')
    sub.add_parser('panel', help='Boot hook only: interactive rescue')
    args = parser.parse_args()
    mode = 'image' if getattr(args, 'image', False) else 'data'
    last = 0

    def report(stage, n, size):
        nonlocal last
        if time.monotonic() - last >= 1:
            print(f'{stage} {n:,} / {size:,} bytes', file=sys.stderr)
            last = time.monotonic()

    if args.action == 'panel':
        source.require(os.environ.get('GR2_BOOT_PROTOCOL') == '1' and
                       os.environ.get('GR2_LAUNCHER_DIR') == str(HERE),
                       'Panel mode requires exclusive boot hook ownership. Use status or usb over SSH.')
        import panel
        return panel.run()
    if args.action in ('pull','probe'):
        dest = getattr(args, 'destination', None)
        if dest is not None:
            source.require(dest.is_dir(), 'Choose an existing destination directory')
        result = backup.pull(args.host, mode, dest, report, args.sudo, split=getattr(args,'split',False))
        print(result if dest else json.dumps(result, indent=2))
    elif args.action == 'usb':
        mount = next((x for x in backup.usb_mounts() if x[0] == args.mount), None)
        source.require(mount, 'Select a mounted USB drive listed by status')
        print(backup.local(mount, mode, report))
    elif args.action == 'inspect':
        print(json.dumps(backup.inspect_zst(args.file), indent=2))
    elif args.action == 'verify':
        meta = backup.manifest(args.folder)
        backup.read_parts(args.folder, meta, report)
        print('Verified', meta['mode'], meta['sha256'])
    elif args.action == 'join':
        backup.join(args.folder, args.target, report)
        print('Verified and assembled', args.target)
    elif args.action == 'status':
        print(json.dumps(service.status(), indent=2))
    elif args.action == 'network':
        import network
        print(json.dumps(network.command(args.operation, args.confirm_disconnect), indent=2))
    elif args.action == 'launcher':
        print(service.marker(args.operation))


if __name__ == '__main__':
    os.umask(0o077)
    try:
        main()
    except KeyboardInterrupt:
        sys.exit('Cancelled. Discard unfinished .partial folders.')
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(f'Rescue stopped: {error}')
