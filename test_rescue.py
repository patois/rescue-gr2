import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch, Mock

import backup
import build
import source
import service
import network

KIT = None


def decode(path):
    return subprocess.check_output(['zstd','-qdc',str(path)])


class LauncherInputs(unittest.TestCase):
    def test_export_requires_complete_verified_inputs_without_network(self):
        lock = {'commit': 'a'*40, 'files': {'LICENSE': build.sha(b'expected')}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(build, 'HERE', Path(tmp)), \
                patch.object(subprocess, 'run') as run:
            folder = Path(tmp)/'inputs'
            folder.mkdir()
            with self.assertRaises(FileNotFoundError):
                build.inputs(lock, None)
            (folder/'LICENSE').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'Launcher input mismatch'):
                build.inputs(lock, None)
            (folder/'LICENSE').write_bytes(b'expected')
            self.assertEqual(build.inputs(lock, None), {'LICENSE': b'expected'})
            run.assert_not_called()


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.user = self.root/'internal'
        self.user.mkdir()
        (self.user/'projects').mkdir()
        (self.user/'projects'/'tést.wav').write_bytes(b'abc')
        self.dest = self.root/'out'
        self.dest.mkdir()

    def test_scoped_tar(self):
        for name in ('user/samples/a','apps/test/data/b','apps/test/userdata/home/save',
                     'apps/test/data/work/tmp','apps/test/releases/bin','gr2-launcher/config.json',
                     'grmega_system.json','firmware_dropbox/firmware','other'):
            path = self.user/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(b'fixture')
        (self.user/'user/link').symlink_to('/etc/passwd')
        size, fingerprint = source.inventory(self.user)
        data = b''.join(source.archive(self.user, fingerprint))
        self.assertEqual(len(data), size)
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            self.assertEqual(tar.extractfile('projects/tést.wav').read(), b'abc')
            self.assertTrue(tar.getmember('user/link').issym())
            self.assertEqual({m.name for m in tar if m.isfile()}, {
                'projects/tést.wav','user/samples/a','apps/test/data/b',
                'apps/test/userdata/home/save','gr2-launcher/config.json','grmega_system.json'})

    def test_mutation(self):
        _, old = source.inventory(self.user)
        (self.user/'projects/added').touch()
        with self.assertRaisesRegex(ValueError,'changed'):
            list(source.archive(self.user, old))

    def test_disk_changes_and_truncation(self):
        for data, values in ((b'abc', [0,1]),(b'a',[0,0])):
            with self.assertRaises(ValueError):
                list(source.raw(io.BytesIO(data),3,Mock(side_effect=values)))
        self.assertEqual(b''.join(source.raw(io.BytesIO(b'abcd'),3,lambda:0)),b'abc')

    def test_missing_data_mount(self):
        with patch.object(source,'check_disk',return_value=(512,{})):
            with self.assertRaises(ValueError):
                source.plan('data',None)

    def wire(self, mode):
        result = io.BytesIO()
        if mode == 'data':
            size, fingerprint = source.inventory(self.user)
            stream = source.archive(self.user,fingerprint)
        else:
            size, stream = 1024*1024+10, [os.urandom(1024*1024),b'0123456789']
        with patch.object(source,'exclusive',contextlib.nullcontext), \
             patch.object(source,'plan',return_value=(size,stream)):
            source.send(mode,result)
        return result.getvalue()

    def receive(self, mode, data, status=0):
        proc = Mock(stdout=io.BytesIO(data))
        proc.wait.return_value = status
        return backup.receive(proc,mode,self.dest)

    def test_split_reassemble_and_damage(self):
        with patch.object(backup,'PART',131072):
            folder = self.receive('image',self.wire('image'))
            self.assertGreater(len(backup.manifest(folder)['parts']),1)
            target = self.dest/'out.img.zst'
            backup.join(folder,target)
            self.assertEqual(decode(target)[-10:],b'0123456789')
            with self.assertRaises(FileExistsError):
                backup.join(folder,target)
            (folder/'part-00000').write_bytes(bytes(131072))
            with self.assertRaisesRegex(ValueError,'Checksum'):
                backup.join(folder,self.dest/'bad.img.zst')
            self.assertFalse((self.dest/'bad.img.zst').exists())

    def test_desktop_single_zst_and_sidecar(self):
        proc = Mock(stdout=io.BytesIO(self.wire('image')))
        proc.wait.return_value = 0
        with patch.object(backup,'PART',1024):
            folder = backup.receive(proc,'image',self.dest,split=False)
            meta = backup.manifest(folder)
            self.assertEqual(len(meta['parts']),1)
            backup.read_parts(folder,meta)
            path = folder/'gr2-sd.img.zst'
            self.assertTrue(backup.inspect_zst(path)['sha256_match'])

    def test_failed_compressor_input(self):
        def broken():
            yield b'foo'
            raise ValueError('source changed')
        with self.assertRaisesRegex(ValueError,'source changed'):
            list(source.compressed(broken(),3))

    def test_single_file(self):
        folder = self.receive('data',self.wire('data'))
        path = folder/'gr2-data.tar.zst'
        self.assertEqual(backup.inspect_zst(path)['kind'],'tar')
        self.assertEqual(backup.manifest(folder)['bytes'],len(decode(path)))
        backup.read_parts(folder,backup.manifest(folder))
        path.unlink()
        path.symlink_to('/etc/passwd')
        with self.assertRaises(OSError):
            backup.read_parts(folder,backup.manifest(folder))

    def test_legacy_padding_and_hash(self):
        data = bytearray(4096)
        data[510:512] = b'\x55\xaa'
        data[450] = 12
        struct.pack_into('<II',data,454,1,6)
        path = self.dest/'test.img.zst'
        path.write_bytes(subprocess.check_output(['zstd','-qc'],input=data))
        side = Path(str(path)+'.sha256')
        side.write_text(hashlib.sha256(path.read_bytes()).hexdigest())
        info = backup.inspect_zst(path)
        self.assertTrue(info['sha256_match'])
        self.assertEqual(info['bytes_past_last_partition'],512)
        self.assertFalse(info['nonzero_tail'])
        side.write_text('broken')
        with self.assertRaises(ValueError):
            backup.inspect_zst(path)

    def test_interruption_bad_checksum_and_nonzero_exit(self):
        data = self.wire('data')
        for payload, code in ((data[:-80],0),(data[:-65]+b'0'*64+b'\n',0),(data,1)):
            with self.assertRaises(ValueError):
                self.receive('data',payload,code)
        self.assertTrue(all(x.name.endswith('.partial') for x in self.dest.iterdir()))

    def test_space_and_cancellation(self):
        info = source.header('image',100)
        with patch.object(backup.shutil,'disk_usage',return_value=Mock(free=0)):
            with self.assertRaisesRegex(ValueError,'space'):
                backup.save(self.dest,info,[])
        with self.assertRaises(KeyboardInterrupt):
            backup.save(self.dest,info,[(100,b'x')],Mock(side_effect=KeyboardInterrupt))
        self.assertFalse(any(self.dest.glob('*/manifest.json')))

    def test_usb_selection_guard(self):
        with patch.object(backup,'usb_mounts',return_value=[]):
            with self.assertRaises((ValueError,OSError)):
                with backup.volume((self.dest,0)):
                    self.fail()

    def test_marker(self):
        with patch.object(service,'exclusive',contextlib.nullcontext), \
             patch.object(service,'launcher_path',return_value=self.dest):
            service.marker('disable')
            with self.assertRaises(FileExistsError):
                service.marker('disable')
            service.marker('enable')
            (self.dest/'disabled').touch()
            with self.assertRaises(ValueError):
                service.marker('enable')

    def test_ssh_arguments(self):
        with self.assertRaises(ValueError):
            backup.pull('-oBad','data',self.dest)

    def test_clean_install(self):
        if not KIT:
            self.skipTest('Run build.py for package checks')
        with patch.object(service,'exclusive',contextlib.nullcontext), \
             patch.object(service,'HERE',KIT), patch.object(service,'ROOT',self.user), \
             patch.object(service,'launcher_path',return_value=self.user/'gr2-launcher'):
            service.fresh_launcher()
            self.assertTrue((self.user/'gr2-launcher/launch.sh').is_file())
            with self.assertRaises(ValueError):
                service.fresh_launcher()

    def test_network_off_requires_confirmation(self):
        with patch.object(network,'Interface') as make:
            with self.assertRaisesRegex(ValueError,'disconnect'):
                network.command('off')
            make.return_value.set_enabled.assert_not_called()
            network.command('off',True)
            make.return_value.set_enabled.assert_called_once_with(False)
            network.command('on')
            make.return_value.set_enabled.assert_called_with(True)

    def test_network_during_backup(self):
        with patch.object(source,'exclusive',side_effect=ValueError('busy')), \
             patch.object(network.USBInterface,'set_enabled') as change:
            with self.assertRaisesRegex(ValueError,'busy'):
                network.command('off',True)
            change.assert_not_called()

    def test_rescue_startup_is_opt_in(self):
        control = network.controls(self.dest)
        self.addCleanup(control.close)
        self.assertFalse(control.busy)
        control.request(dict(action='startup',enabled=True))
        self.assertFalse(control.busy)
        second = network.controls(self.dest)
        self.addCleanup(second.close)
        self.assertTrue(second.snapshot()['startup'])
        self.assertTrue(second.queued)
        self.assertFalse((self.user/'usb-network.json').exists())

    def test_network_screen(self):
        if not KIT:
            self.skipTest('Run build.py for package checks')
        sys.path.insert(0,str(KIT))
        import panel
        net = Mock()
        net.snapshot.return_value = dict(busy=False,enabled=True,startup=False)
        with patch.object(panel,'drive_list',return_value=[]):
            ui = panel.Console(Mock(), net)
            ui.select(2)
            ui.activate()
            ui.activate()
            net.request.assert_not_called()
            ui.back()
            self.assertEqual(ui.network_row,0)
            ui.activate()
            ui.activate()
            net.request.assert_called_once_with(dict(action='set',enabled=False))
            ui.move(1)
            ui.activate()
            ui.activate()
            net.request.assert_called_with(dict(action='startup',enabled=True))
            ui.back()
            self.assertIsNone(ui.network_row)

    def test_receiver_feedback(self):
        for payload in (b'VERIFY 4\nVERIFIED\n', b'VERIFY 99\n', b'VERIF', b'invalid\n'):
            reader, writer = os.pipe()
            with os.fdopen(writer,'wb') as out:
                out.write(payload)
            report = Mock()
            with os.fdopen(reader,'rb') as control:
                if payload.endswith(b'VERIFIED\n'):
                    source.verification_feedback(control,5,report)
                    report.assert_called_once_with('Verify',4,5)
                else:
                    with self.assertRaises(ValueError):
                        source.verification_feedback(control,5,report)

    def test_receiver_ack_after_readback(self):
        meta, payload = self.wire('image').split(b'\n',1)
        stream = json.dumps(dict(json.loads(meta),feedback=True)).encode()+b'\n'+payload
        proc = Mock(stdout=io.BytesIO(stream))
        proc.wait.return_value = 0
        with patch.object(backup,'read_parts',side_effect=ValueError('bad readback')):
            with self.assertRaisesRegex(ValueError,'bad readback'):
                backup.receive(proc,'image',self.dest)
        proc.stdin.write.assert_not_called()
        proc.stdout.seek(0)
        path = backup.receive(proc,'image',self.dest)
        self.assertNotIn('feedback',backup.manifest(path))
        calls = [call.args[0] for call in proc.stdin.write.call_args_list]
        self.assertTrue(calls[0].startswith(b'VERIFY '))
        self.assertEqual(calls[-1],b'VERIFIED\n')

    def test_linux_display_protocol(self):
        if not KIT or not sys.platform.startswith('linux') or os.geteuid() != 0:
            self.skipTest('Needs Linux peer credentials and root sender')
        sys.path.insert(0,str(KIT))
        import progress
        address = b'\0rescue-gr2-test-' + os.urandom(8)
        with patch.object(source,'PROGRESS_ADDRESS',address), patch.object(progress,'PROGRESS_ADDRESS',address):
            with contextlib.closing(progress.Listener()) as observer:
                with source.Reporter('image','SSH') as report:
                    report('Copy',1,5)
                    report('Verify',2,3)
                self.assertEqual(list(observer.poll()), [
                    ('image','SSH','Scan',0,0), ('image','SSH','Copy',1,5),
                    ('image','SSH','Verify',2,3), ('image','SSH','Verified',0,0), None])
                with self.assertRaises(ValueError), source.Reporter('data','USB'):
                    raise ValueError('cancel')
                self.assertEqual(list(observer.poll())[-2],('data','USB','Failed',0,0))
            with source.Reporter('data','USB') as report:
                self.assertIsNone(report.sock)

    def test_backup_lock(self):
        if not KIT:
            self.skipTest('Run build.py for package checks')
        sys.path.insert(0,str(KIT))
        import panel
        with patch.object(panel,'drive_list',return_value=[((self.dest,2),5000)]):
            ui = panel.Console(Mock())
            ui.activate()
            ui.contact(('down',3,800,510))
            ui.observe(('image','SSH','Copy',42,100))
            self.assertFalse(ui.fingers)
            self.assertIsNone(ui.pending)
            for phase in ('Copy','Verify'):
                ui.observe(('image','SSH',phase,42,100))
                ui.panel(('button','MAC',True))
                ui.panel(('turn','OP',-1))
                ui.panel(('button','OP_PUSH',True))
                ui.contact(('down',0,80,120))
                ui.contact(('up',0,80,120))
                ui.back()
                self.assertEqual(ui.index,1)
                self.assertIsNone(ui.pending)
                screen = Mock()
                ui.draw(screen)
                self.assertIn('42.0%', [call.args[0] for call in screen.text.call_args_list])
            ui.executor.submit.assert_not_called()
            ui.observe(None)
            self.assertIsNone(ui.external)
            self.assertTrue(ui.locked())
            ui.unlock_at = 0
            self.assertFalse(ui.locked())
            ui.start(Mock(),True)
            ui.job.done.return_value = False
            ui.panel(('button','SETTINGS',True))
            ui.panel(('button','SETTINGS',False))
            ui.tick()
            self.assertFalse(ui.cancel.is_set())
            ui.panel(('button','SETTINGS',True))
            ui.cancel_since -= 3
            ui.tick()
            self.assertTrue(ui.cancel.is_set())
            ui.job.done.return_value = True
            ui.tick()
            self.assertFalse(ui.cancellable)
            self.assertTrue(ui.locked())

    def test_panel_gestures(self):
        if not KIT:
            self.skipTest('Run build.py for package checks')
        sys.path.insert(0,str(KIT))
        import panel
        with patch.object(panel,'drive_list',return_value=[((self.dest,2),5000)]):
            ui = panel.Console(Mock())
            for i in range(5):
                ui.contact(('down',i,80,120))
            ui.contact(('cancel',1,80,120))
            self.assertEqual(len(ui.fingers),4)
            ui.contact(('up',2,80,120))
            ui.contact(('down',0,800,510))
            ui.contact(('up',0,800,510))
            self.assertIsNotNone(ui.pending)
            ui.panel(('button','SETTINGS',True))
            self.assertIsNone(ui.pending)
            ui.panel(('turn','OP',-1))
            self.assertEqual(ui.index,1)
            ui.panel(('button','MAC',True))
            self.assertEqual(ui.index,7)
            ui.panel(('button','OP_PUSH',True))
            self.assertFalse(ui.exit)
            ui.executor.submit.assert_not_called()


if __name__ == '__main__':
    if len(sys.argv)>1 and Path(sys.argv[1]).is_dir():
        KIT = Path(sys.argv.pop(1))
    unittest.main()
