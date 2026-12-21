# Rescue GR-2

Back up a GR-2 to a USB drive or pull the backup to a computer over SSH. Use the independent USB menu to bypass a broken internal launcher, inspect startup files and manage networking. The command-line tool needs no display, launcher installation or panel access.

**Recovery boundary** — the USB menu needs Linux, the existing modified firmware boot hook, working USB mounting and the system Python/SDL libraries. It cannot start a machine whose bootloader or Linux installation has failed. SSH commands need a running system with a reachable SSH server. Nothing here flashes firmware, writes disk images to storage devices or automatically restores files. Do not factory-reset a unit to try this tool.

## Rescue screens

Choose **User data** for projects, samples and settings. The examples below show a USB destination, an SSH transfer and the network settings. The capacity, progress and connection values are illustrative.

[![Rescue menu with User data highlighted and a sample USB destination](docs/screenshots/menu.png)](docs/screenshots/menu.png)

| Track a backup to a computer | Manage USB networking and SSH |
| --- | --- |
| [![User data backup to a computer over SSH at 62.5 percent](docs/screenshots/progress.png)](docs/screenshots/progress.png) | [![USB networking controls for the current session and rescue startup](docs/screenshots/network.png)](docs/screenshots/network.png) |

## Back up to a computer

Use a trusted Linux or macOS computer with Python 3.11+ and OpenSSH. The reader runs in memory on the GR-2 over an ordinary SSH connection. No copying a tool to the GR-2 or enabling an SSH server on the computer is necessary. Use the SSH alias configured on your computer, or replace `gr2` with `gr2@10.55.0.1` if that address appears in the rescue menu. Check the SSH host key before trusting a new device.

From the directory containing `rescue-gr2.pyz` run

```sh
mkdir -p "$HOME/GR2 Backups"
python3 rescue-gr2.pyz probe gr2
python3 rescue-gr2.pyz pull gr2 "$HOME/GR2 Backups"
```

The first prompt requests the device sudo password. SSH may separately ask for login credentials. Sudo input travels through encrypted standard input and is never placed on the command line. Use `--sudo noninteractive` only with an existing noninteractive sudo configuration, or `--sudo none` for an already privileged account. The tool does not change access controls.

**User data is the default.** The output is a dated folder containing `gr2-data.tar.zst`, its SHA-256 sidecar and a manifest. For a full disk image run

```sh
python3 rescue-gr2.pyz probe gr2 --image
python3 rescue-gr2.pyz pull gr2 "$HOME/GR2 Backups" --image
```

The image file is `gr2-sd.img.zst`. Add `--split` to either pull for 1 GiB parts. The probe reports uncompressed bytes. Compressed sizes vary with contents, especially samples, installed software and unused disk sectors. Leave room for the uncompressed size plus overhead when possible. A previous small image does not predict the size of a new one.

**Before starting** save open work and stop recording. Prefer the USB rescue menu with applications closed for both backup types. Keep power connected. Do not start the synth, change networking or modify files during transfer. An active application's autosave or status writer can invalidate a backup even without manual edits.

## What is included

| Mode | Scope |
| --- | --- |
| User data | Paths relative to `/media/internal` in a POSIX pax tar. Includes `projects/`, `user/`, `grmega_system.json`, each app's `data/`, `userdata/` and `gr2-app.json`, plus `gr2-launcher/{config,favourites,usb-network}.json` when present. |
| Full disk | Every byte of `/dev/mmcblk0` from sector zero to the device-reported end, including partition table, boot and OS partitions, internal data and unallocated space. |

The file archive skips app work folders at the top of data and userdata, other runtime installations, factory material, firmware packages, arbitrary files elsewhere on internal storage, and special nodes. Links are stored as links and never followed. Hard links are archived as individual files. It does not preserve filesystem snapshots, extended attributes or ACLs. Inspect links and paths before use. Extract into a fresh private directory as an unprivileged user on a computer. Reinstall apps separately. Never extract an entire backup over the running instrument.

The image may contain keys, passwords and deleted files. Both formats contain private data. Zstandard compression does not encrypt anything. Protect the destination. The source is opened read-only. Rescue checks the GR-2 mount layout and read-only boot and lower root, and compares kernel disk size and block-device size. It checks disk write and discard counters throughout imaging and rescans the file inventory for changes during tar capture. A detected change fails the job. After deleting files, allow a few minutes for delayed storage discards to settle before retrying an image. These are live reads with consistency checks, not atomic snapshots or proof that a damaged filesystem is healthy. Use offline service tools when a guaranteed quiescent image is required.

## Prepare a rescue stick

1. Use a trusted writable drive supported by the GR-2. Keep any existing launcher USB separate. Never overwrite another `gr2-launcher` folder.
2. Extract `rescue-gr2-usb.zip` at the drive root. Check that the exact path is `gr2-launcher/launch.sh`. Alternatively, the source kit provides a checksum-checking installer. With the matching ZIP and .sha256 file together, run `python3 prepare.py dist/rescue-gr2-usb.zip "/Volumes/RESCUE"` or use the mounted Linux path. This writes only the rescue folder. Keep the computer tool on your computer.
3. Eject safely. Connect the drive before powering on. The modified boot hook allows about two seconds for mounted USB discovery. A slow or unmounted drive can be missed. A prepared internal firmware update or a USB `gr2-launcher/disabled` marker bypasses rescue. Remove other launcher drives. Do not unplug the rescue stick while it is running.
4. Choose **USB drive** to refresh and cycle writable USB destinations. Check the displayed mount and space. Select **User data** or **Full image**, review the destination and confirm. The same stick can hold the backup if there is enough free space. Drives are identified from Linux mount IDs and USB block-device ancestry. No drive is formatted.
5. Keep the drive connected through the separate verification pass. Wait for **Backup verified**. Return to the original synth and use the normal safe removal or shutdown procedure before disconnecting storage.

Use touch or the Operator encoder. Turn to move, press to select and press again to confirm a pending action. Menu goes back. The eight top keys select the eight rows from left to right. Selecting a row alone never starts a write. The network page has two rows with independent confirmation. The launcher recovery chord returns to the rescue home screen, and its Shift variant requests stock startup. This utility is silent. The fader, audio controls and other encoders have no backup function.

### During a backup

Rescue shows preparation, copying and verification on the full screen. Copy progress counts uncompressed source bytes. Verification starts at zero and counts compressed bytes read back from the destination. Keep the drive and power connected through both phases.

Touch, navigation and ordinary button presses are ignored while the screen is locked. To cancel a backup started on the instrument, hold Menu for two seconds. A recovery gesture also requests cancellation first. Wait for the result before using the menu again.

For a command-line backup, cancel with Ctrl+C in the terminal that started it. When the current Rescue menu is running on the GR-2, the matching computer tool reports readback progress over the same SSH connection. Check the terminal for the final saved path. A disconnected sender releases the screen with a warning. Without the menu, the command line works independently and cannot lock another application.

**Recovery actions** — System check compares engine, boot hook and startup script contents with the documented local 1.8.4 and 1.9.0 reference builds. Unknown hashes require review and do not establish corruption. Export log writes a storage report and the last 300 lines of this boot's rs.service journal to the selected drive. Logs may contain private paths. Internal launcher creates a reversible bypass marker or removes a marker created by Rescue. An existing user marker is respected. If the launcher directory is entirely missing, it can install the pinned clean launcher after confirmation. It refuses to overwrite a damaged directory. The clean install uses stock launcher defaults without the optional USB audio workaround. Original synth hands control to the stock startup script. Remove the rescue stick after safe shutdown to boot normally.

## USB networking and SSH

Open **USB network / SSH**. The first row shows the current USB network and SSH state and the device IP. Toggle and confirm to connect or disconnect. Turning off disconnects the USB network interface. It leaves the SSH service available on other networks and preserves existing USB audio and MIDI functions. Adding a missing network function can cause a brief USB reconnect. Creating a gadget from scratch requires a recognized saved USB mode. Connect only to trusted networks. Starting SSH may expose the listener on other active interfaces.

**Check at rescue start** is off by default. When enabled it asks Rescue to bring up USB networking and SSH on subsequent rescue starts. This preference lives in `gr2-launcher/usb-network.json` on the rescue stick. It never edits the internal launcher's preference. Disabling the check leaves the current link alone. Runtime changes can remain after leaving Rescue until another owner reconfigures the link or the instrument reboots.

### Standalone commands on the GR-2

From an existing SSH shell, run the .pyz on a mounted drive or in writable application storage. No boot hook or launcher modules need to be installed. Substitute the actual mount from `status`.

```sh
sudo python3 -I -B rescue-gr2.pyz status
sudo python3 -I -B rescue-gr2.pyz network status
sudo python3 -I -B rescue-gr2.pyz network on
sudo python3 -I -B rescue-gr2.pyz usb "/media/RESCUE"
sudo python3 -I -B rescue-gr2.pyz usb "/media/RESCUE" --image
```

Run only the backup command you want. To disconnect use `sudo python3 -I -B rescue-gr2.pyz network off --confirm-disconnect` only with another way back. This will cut a USB SSH session. Network changes are blocked while a backup reader holds the rescue lock. The network tool cannot reconnect an unreachable device remotely. Use the physical menu to enable it. `launcher disable` and `launcher enable` manage only the internal bypass marker. The console never takes over the panel in an ordinary SSH shell.

## Verify and read a backup

New USB backups split at 1 GiB for FAT32. Smaller backups and default computer pulls are single Zstandard files. All new backups use a unique folder, flush data, read back every part and compare SHA-256 before publication. SSH also checks the sender's digest, length and exit status. An interrupted or failed write can leave a `.partial` directory. Do not treat it as a complete backup. Delete only identified incomplete output after checking the failure and retry from the beginning. There is no resume support.

For a completed folder, replace `BACKUP` with its path. Join only when you need one ordinary file from parts. Use a destination filesystem with room for it. Existing files are refused.

```sh
python3 rescue-gr2.pyz verify BACKUP
python3 rescue-gr2.pyz join BACKUP user-files.tar.zst
python3 rescue-gr2.pyz inspect user-files.tar.zst
zstd -dc user-files.tar.zst | tar -tf -
```

For a split disk image choose an output ending in `.img.zst`. For an older standalone image run `python3 rescue-gr2.pyz inspect gr2-sd.img.zst`. This checks a matching `.sha256` sidecar if present, streams the entire file through the system zstd decoder and reports tar or candidate MBR layout, decoded size and any trailing bytes. It does not mount, modify or restore the image. Hashes detect corruption, not authenticity. A readable image is not evidence that writing it to a particular disk is safe.

## Build and validation

Use Linux or macOS with Python 3.11+, Bash and zstd on PATH. The instrument supplies Python 3.11, /usr/bin/zstd, SDL2, NetworkManager and systemd. No package installation on the instrument.

- Run `python3 build.py --cli-only` for the standalone tool offline.
- Run `python3 build.py` from a fresh clone to test and create all three artifacts under `dist/`. Git fetches only the pinned revision from [GR-2 Launcher](https://github.com/patois/gr2-launcher) into a temporary repository. The build verifies each selected file against `launcher-lock.json`. No sibling checkout is needed.
- For an offline full build, unpack `dist/rescue-gr2-source.zip` and run `python3 build.py` inside the extracted `rescue-gr2/`. The included `inputs/` must be complete. Alternatively use `python3 build.py --launcher /path/to/gr2-launcher` with a Git repository containing the pinned commit. This reads committed files regardless of the checked-out branch.

To update the pin, review interface changes, build the chosen launcher commit and copy the bundle's `SHA256SUMS.json` mapping into the lock's `files` field. Set `commit` to the full Git revision. Refresh `usb_network.py` and `LAUNCHER-LICENSE.txt` from that revision, remove stale exported inputs and repeat the tests. See [NOTICE.md](NOTICE.md) for source and license details.

On a physical GR-2 running firmware 1.9.0, both sizing probes and the standalone status command worked over SSH. Synthetic data archives and six-part synthetic images were received, verified, decoded and compared byte for byte over SSH and on a FAT32 USB drive using a reduced part size. USB networking was switched off and back on with the capture PCM owner and trigger time unchanged and the receive counter advancing.

On the same instrument, the owner used touch to open System check and confirmed the firmware and disk readouts. After shutdown and power-on, the boot hook selected Rescue on FAT32 USB and SSH returned with the startup check enabled. A full live SSH image test decoded all 62,568,529,920 bytes in 2,032 seconds. Source and decoded SHA-256 matched. The compressed stream measured 26,493,805,946 bytes. The test discarded the stream without keeping a personal image.

Those checks preceded the progress screen update. The updated menu was restarted from USB and connected to synthetic 16 MiB SSH and 4 MiB USB backups. Both decoded byte for byte. Cancelling SSH during readback released the lock and left no published backup. The instrument also ran the automated input and rendering checks. Physical button and touch suppression during a transfer still need manual confirmation. A complete personal file archive, full-size destination readback and restoration remain untested. No disk restoration feature is included.
