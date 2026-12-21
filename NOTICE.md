# Source and scope

Rescue GR-2 is an unofficial recovery utility. It is independent of Tasty Chips Electronics. The firmware, stock applications and operating system are supplied by the owner. None are in this kit.

The standalone network implementation in `usb_network.py` is an exact copy of the GR-2 launcher's standard-library networking module. The USB build uses the same project's display, touch, panel and networking sources and carries a clean launcher for installations where the internal launcher directory is missing. See `launcher-lock.json` for the exact Git revision and SHA-256 of every input. The source export includes these files in `inputs/` with the original notices, including the MIT notices where present. Launcher panel transport credits the local ScummVM GR-2 hardware integration.

The system provides Python, SDL2, SSH, NetworkManager and Zstandard. No copies of their binaries, vendor updates, system images or personal files are distributed. Use locally. Review rights for the launcher and other sources before redistributing. No new license grant for third-party code is implied.
