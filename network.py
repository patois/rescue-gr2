"""Rescue-owned network controls. No display, launcher or input providers."""
from contextlib import contextmanager, ExitStack
from pathlib import Path
import source
from usb_network import USBInterface, USBNetwork


@contextmanager
def network_change():
    # Allow recovery networking even with no readable internal volume. Serialize
    # changes against the reader while a source is present.
    with ExitStack() as stack:
        try:
            stack.enter_context(source.exclusive())
        except FileNotFoundError:
            pass
        yield


class Interface(USBInterface):
    def set_enabled(self, enabled):
        with network_change():
            return super().set_enabled(enabled)


def command(action, confirmed=False):
    interface = Interface()
    if action == 'status':
        return interface.inspect()
    if action == 'off' and not confirmed:
        raise ValueError('USB SSH will disconnect. Pass --confirm-disconnect only with another way back.')
    source.require(action in ('on','off'), 'Unknown network action')
    return interface.set_enabled(action == 'on')


def controls(root):
    # USBNetwork reads/writes only its own root/usb-network.json preference.
    return USBNetwork(root, Interface())
