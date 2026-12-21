"""Runtime USB networking; persistent preferences stay beside the launcher.

Configfs is a kernel interface. Never execute the stock gadget teardown scripts
or write NetworkManager profiles to the stock filesystem. Existing audio/MIDI
functions and descriptors are preserved when adding a missing network function.
"""
from concurrent.futures import ThreadPoolExecutor
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import uuid

GADGET=Path('/sys/kernel/config/usb_gadget')
ADDRESS='10.55.0.1/24'
NET_TYPES=('ncm','ecm','rndis')
MODES={'AudioOnly':('uac2',),'MidiFiles':('midi',),'AudioMidiFiles':('midi','uac2')}


class USBInterface:
    def __init__(self,gadgets=GADGET,udcs=Path('/sys/class/udc'),settings=Path('/media/internal/grmega_system.json'),run=subprocess.run):
        self.gadgets=Path(gadgets);self.udcs=Path(udcs);self.settings=Path(settings);self.run=run

    def command(self,args,*,check=True):
        result=self.run(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=8,check=False)
        if check and result.returncode:raise OSError(args[0]+' could not complete USB network operation')
        return result

    def topology(self):
        gadgets=list(self.gadgets.iterdir()) if self.gadgets.exists() else []
        if len(gadgets)>1:raise OSError('Multiple USB gadgets; keeping their configuration unchanged')
        if not gadgets:return None,None,None
        gadget=gadgets[0];networks={}
        for config in (gadget/'configs').glob('*'):
            for link in config.iterdir():
                if link.is_symlink() and link.name.split('.')[0] in NET_TYPES:
                    function=link.resolve(strict=True);networks[function]=config
        if len(networks)>1:raise OSError('Multiple USB network functions; configuration unchanged')
        if networks:
            function,config=next(iter(networks.items()))
            interface=(function/'ifname').read_text().strip()
            if not interface or not all(c.isalnum() or c in '_.-' for c in interface):raise OSError('Invalid USB network interface')
            return gadget,function,interface
        return gadget,None,None

    def inspect(self):
        gadget,function,interface=self.topology()
        bound=bool(gadget and (gadget/'UDC').read_text().strip())
        ssh=self.command(['systemctl','is-active','--quiet','ssh.service'],check=False).returncode==0
        addresses=[]
        up=False
        if interface:
            reply=self.command(['ip','-j','-4','address','show','dev',interface],check=False)
            if reply.returncode==0:
                for device in json.loads(reply.stdout):
                    up=up or 'UP' in device.get('flags',[])
                    for address in device.get('addr_info',[]):
                        if address.get('scope')=='global' and address.get('family')=='inet':
                            addresses.append(str(ipaddress.IPv4Address(address['local'])))
        return dict(enabled=bool(bound and up and addresses and ssh),network=bool(bound and up and addresses),ssh=ssh,
                    interface=interface or '',addresses=addresses,bound=bound)

    def bind(self,gadget,controller=''):
        if not controller:
            controllers=list(self.udcs.iterdir())
            if len(controllers)!=1:raise OSError('Cannot identify the USB device controller')
            controller=controllers[0].name
        (gadget/'UDC').write_text(controller)

    def function(self,gadget,kind):
        function=gadget/'functions'/(kind+'.usb0');function.mkdir()
        if kind=='ncm':
            for name,value in (('host_addr','32:70:05:18:ff:7a'),('dev_addr','32:70:05:18:ff:7b')):(function/name).write_text(value)
        elif kind=='midi':(function/'id').write_text('MIDI')
        elif kind=='uac2':
            for name,value in (('c_chmask','255'),('p_chmask','1023'),('c_srate','48000'),('p_srate','48000'),('c_ssize','2'),('p_ssize','2')):
                (function/name).write_text(value)
            for name in ('p_as_alt0_name','p_as_alt1_name','c_as_alt0_name','c_as_alt1_name'):
                if (function/name).exists():(function/name).write_text('GR-2 capture' if name.startswith('p_') else 'GR-2 playback')
        return function

    def create(self):
        # Saved stock USB mode supplies audio/MIDI intent; no guessed mode.
        settings=json.loads(self.settings.read_text());mode=settings.get('usbc_mode') if isinstance(settings,dict) else None
        if type(mode) is not str or mode not in MODES:raise OSError('Saved stock USB mode is unavailable or unsupported')
        self.command(['modprobe','libcomposite'])
        gadget=self.gadgets/'usb-gadgets';gadget.mkdir()
        try:
            for name,value in (('idVendor','0x1d6b'),('idProduct','0x0104'),('bcdDevice','0x0103'),('bcdUSB','0x0200'),('bDeviceClass','0')):(gadget/name).write_text(value)
            strings=gadget/'strings/0x409';strings.mkdir()
            for name,value in (('serialnumber','0123456789abcdef'),('manufacturer','Tasty Chips Electronics'),('product','GR-2')):(strings/name).write_text(value)
            config=gadget/'configs/c.1';config.mkdir();(config/'strings/0x409').mkdir()
            (config/'strings/0x409/configuration').write_text('USB network with saved audio/MIDI mode')
            (config/'MaxPower').write_text('250');(config/'bmAttributes').write_text('0xC0')
            for kind in ('ncm',*MODES[mode]):
                function=self.function(gadget,kind);(config/function.name).symlink_to(function)
            self.bind(gadget)
        except BaseException:
            # Roll back only this newly created gadget; leave any other owner.
            if (gadget/'UDC').read_text().strip():(gadget/'UDC').write_text('\n')
            for link in (gadget/'configs').glob('*/*'):
                if link.is_symlink():link.unlink()
            for function in (gadget/'functions').iterdir():function.rmdir()
            for config in (gadget/'configs').iterdir():
                for language in (config/'strings').iterdir():language.rmdir()
                config.rmdir()
            for language in (gadget/'strings').iterdir():language.rmdir()
            gadget.rmdir()
            raise
        return gadget

    def add_network(self,gadget):
        configs=list((gadget/'configs').iterdir())
        if gadget.name!='usb-gadgets' or len(configs)!=1:
            raise OSError('Unrecognized USB gadget; keeping its functions unchanged')
        if any(function.name.split('.')[0] not in ('midi','uac2') for function in (gadget/'functions').iterdir()):
            raise OSError('Unrecognized USB functions; keeping their configuration unchanged')
        config=configs[0];controller=(gadget/'UDC').read_text().strip();function=gadget/'functions/ncm.usb0';link=config/'ncm.usb0'
        if function.exists():raise OSError('Unlinked USB network function; configuration unchanged')
        if controller:(gadget/'UDC').write_text('\n')
        try:
            self.function(gadget,'ncm');link.symlink_to(function)
        except BaseException:
            if link.is_symlink():link.unlink()
            if function.exists():function.rmdir()
            raise
        finally:
            if controller:self.bind(gadget,controller)
        if not controller:self.bind(gadget)

    def connect(self,interface):
        # Reuse a suitable stock/runtime profile without editing it. Otherwise
        # create an in-memory profile (save no), never an /etc profile.
        identity=None
        for name in ('usb-gadget','gr2-launcher-usb'):
            result=self.command(['nmcli','-g','connection.uuid,connection.interface-name,ipv4.method,ipv4.addresses','connection','show',name],check=False)
            fields=result.stdout.splitlines()
            if result.returncode==0 and len(fields)==4 and fields[1]==interface and fields[2]=='shared' and fields[3]:
                identity=fields[0];break
        if identity is None:
            identity=str(uuid.uuid4())
            self.command(['nmcli','connection','add','save','no','type','ethernet','ifname',interface,'con-name','gr2-launcher-usb',
                          'connection.uuid',identity,'ipv4.method','shared','ipv4.addresses',ADDRESS,'ipv6.method','ignore','connection.autoconnect','yes'])
        self.command(['nmcli','--wait','5','connection','up','uuid',identity,'ifname',interface])

    def set_enabled(self,enabled):
        state=self.inspect()
        if not enabled:
            if state['network']:
                self.command(['nmcli','--wait','5','device','disconnect',state['interface']])
            # SSH on Ethernet/Wi-Fi and every USB audio/MIDI function stay up.
        else:
            if state['enabled']:return state
            # Start the listener even if there is no USB host/carrier yet;
            # NetworkManager can complete connection activation later.
            if not state['ssh']:self.command(['systemctl','start','ssh.service'])
            if not state['network']:
                gadget,function,interface=self.topology()
                if gadget is None:self.create()
                elif function is None:self.add_network(gadget)
                elif not (gadget/'UDC').read_text().strip():self.bind(gadget)
                self.command(['udevadm','settle','--timeout=2'],check=False)
                _,_,interface=self.topology()
                self.connect(interface)
        result=self.inspect()
        if (enabled and not result['enabled']) or (not enabled and result['network']):raise OSError('USB network state did not reach the requested value')
        return result


class USBNetwork:
    """One worker serializes inspections and changes; the UI receives readback."""
    def __init__(self,root,interface=None):
        self.path=Path(root)/'usb-network.json';self.interface=interface or USBInterface()
        self.startup=False;self.error='';self.operation_error=False;self.target=None
        self.state=dict(enabled=None,network=False,ssh=None,addresses=[],interface='',bound=False)
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='usb-network');self.future=None;self.action=None;self.queued=None;self.next_check=0.
        try:
            if self.path.stat().st_size>4096:raise ValueError('USB preferences too large')
            data=json.loads(self.path.read_text())
            if not isinstance(data,dict) or set(data)!={'check_on_start'} or type(data['check_on_start']) is not bool:raise ValueError('Invalid USB preferences')
            self.startup=data['check_on_start']
        except FileNotFoundError:pass
        except (OSError,ValueError):self.error='Could not read USB network preferences'
        if self.startup:self.queued=True;self.target=True

    @property
    def busy(self):return self.queued is not None or self.action is not None

    def snapshot(self):return dict(type='usb-network',**self.state,startup=self.startup,busy=self.busy,error=self.error)

    def request(self,message):
        action=message.get('action');value=message.get('enabled')
        if action not in ('set','startup') or type(value) is not bool:raise ValueError('Invalid USB network request')
        if action=='set':
            if self.busy:raise ValueError('USB network operation already running')
            self.error='';self.operation_error=False;self.target=value;self.queued=value
        else:
            temporary=None
            try:
                with tempfile.NamedTemporaryFile(mode='w',dir=self.path.parent,prefix='.usb-network-',delete=False) as stream:
                    temporary=Path(stream.name);stream.write(json.dumps(dict(check_on_start=value))+'\n');stream.flush();os.fsync(stream.fileno())
                temporary.replace(self.path)
            except OSError:
                self.error='Could not save USB startup setting';self.operation_error=False;return
            finally:
                if temporary is not None:temporary.unlink(missing_ok=True)
            self.startup=value;self.error='';self.operation_error=False

    def tick(self,now):
        if self.future is not None and self.future.done():
            try:
                self.state=self.future.result()
                reached=self.target is None or (self.state['enabled'] if self.target else not self.state['network'])
                if self.operation_error and reached:self.error='';self.operation_error=False
            except (OSError,ValueError,subprocess.SubprocessError) as error:
                self.error=str(error);self.operation_error=True;self.state=dict(self.state,enabled=None)
            self.future=None;self.action=None;self.next_check=now+2.
        if self.future is None and (self.queued is not None or now>=self.next_check):
            desired=self.queued;self.queued=None
            self.action=desired
            self.future=self.executor.submit(self.interface.inspect if desired is None else self.interface.set_enabled,*(() if desired is None else (desired,)))

    def close(self):self.executor.shutdown(wait=True,cancel_futures=True)
