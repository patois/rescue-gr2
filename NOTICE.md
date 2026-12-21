# Source and scope

Rescue GR-2 is an unofficial recovery utility. It is independent of Tasty Chips Electronics. The firmware, stock applications and operating system are supplied by the owner. None are in this kit.

The standalone network implementation in `usb_network.py` is an exact copy of the GR-2 launcher's standard-library networking module. The USB build uses the same project's display, touch, panel and networking sources and carries a clean launcher for installations where the internal launcher directory is missing. See `launcher-lock.json` for the exact Git revision and SHA-256 of every input. The source export includes these files in `inputs/` with the original notices, including the MIT notices where present. Launcher panel transport credits the local ScummVM GR-2 hardware integration.

The pinned launcher files, including the standalone networking copy, carry the [GR-2 Launcher Careware terms](LAUNCHER-LICENSE.txt) from sdkboi, with the separate MIT exceptions listed there. The CLI archive and USB folder include that notice. When redistributing the kit, supply the matching source archive and follow the source availability and commercial restrictions in the license.

The system provides Python, SDL2, SSH, NetworkManager and Zstandard. No copies of their binaries, vendor updates, system images or personal files are distributed. Use locally. Review rights for the launcher and other sources before redistributing. No new license grant for third-party code is implied.
