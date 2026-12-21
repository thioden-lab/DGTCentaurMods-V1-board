# Fresh-install bundle for DGT Centaur V1 panel (Pi Zero 2 W)

Target OS: **Raspberry Pi OS Bullseye Legacy 32-bit Lite** (not Bookworm/Trixie),
default username `pi`. Panel: V1 HINK-E029A01, 128x296, SSD1608/IL3820.

## Files

- `dgtcentaurmods_1.3.3+v1epd8.1_armhf.deb` — **current** redistributable
  official DGTCentaurMods 1.3.3 armhf package repacked with the V1 display
  and input fixes. Same code as v1epd8, but:
  - drops the bundled `opt/DGTCentaurMods/engines/stockfish_pi` (a 47 MB
    aarch64 binary that cannot run on 32-bit Raspberry Pi OS and used to
    overwrite the original Centaur's 32-bit ARM engine). The deb is ~6.8 MB
    instead of ~28 MB, small enough for chat/forum uploads.
  - `DEBIAN/postinst` always runs the Stockfish check, even when the package
    does not ship the bundled binary: it keeps an existing 32-bit ARM
    `/home/pi/centaur/engines/stockfish_pi`, or restores it from
    `/home/pi/centaur/engines/stockfish` (or `stockfish_pi.bak`).
  - Includes all v1epd8 fixes: full `EPD.init()` before every refresh,
    queued/deferred `clear()` promoted to a full refresh, waveform-completion
    wait derived from the active LUT timing table (full ≈ 1.84 s, partial
    ≈ 0.51 s), large `DisplayRegion` updates promoted to a full refresh,
    RLock panel serialization, complete menu drawn before refresh, 30 ms
    display poll, 10 ms board poll, keycallback/curmenu guards, panel smoke
    test `test_epd_v1.py`.
  - All other 172 payload entries, `preinst`/`prerm`/`postrm`,
    `epdconfig.py`, `epd2in9d.py`, remaining engines in `/opt`, web UI etc.
    are unchanged from the official package. All archive entries are
    root:root.
- `dgtcentaurmods_1.3.3+v1epd8_armhf.deb` — previous build (same code as
  v1epd8.1, but the full 28 MB payload including the incompatible bundled
  aarch64 `engines/stockfish_pi`). Kept for reference; v1epd8.1 is preferred
  for distribution.
- `dgtcentaurmods_1.3.3+v1epd7_armhf.deb` — previous build (fixed the blank
  white screen after welcome/Settings by re-initialising before every
  refresh, but did not wait for the panel waveform to finish, causing
  partial-refresh glitches on fast navigation).
- `dgtcentaurmods_1.3.3+v1epd6_armhf.deb` — previous build (added the
  panel-access RLock, but still reused the cached LUT/waveform state so the
  blank-white screen after welcome/Settings could still occur).
- `dgtcentaurmods_1.3.3+v1epd5_armhf.deb` — previous build (fixed the original
  Centaur Stockfish engine install, before the panel-access lock in v1epd6).
- `dgtcentaurmods_1.3.3+v1epd4_armhf.deb` — earlier V1 patch (faster panel
  refresh/input, but its upstream `postinst` left the incompatible aarch64
  `stockfish_pi`, which freezes original Centaur on its Loading screen).
- `dgtcentaurmods_1.3.3+v1epd3_armhf.deb` — earlier V1 patch (fixed the
  missing `ui_components` startup crash, before the v1epd4 speedups).
- `dgtcentaurmods_1.3.3+v1epd2_armhf.deb` — older V1 patch; it replaced
  `menu.py`, `board.py`, and `epaper.py` with newer source-tree versions that
  import the missing `display.ui_components` module, so the service fails
  before the display starts. Do not install this one; install v1epd8.1 over it.
- `dgtcentaurmods_1.3.3+v1epd1_armhf.deb` — first V1 patch (old; has the
  partial-LUT ghosting / button-thread fixes missing).
- `centaur-original.tar.gz` — original `/home/pi/centaur` extracted from the
  supplied original-SD image. The original `settings -> /mnt` symlink is
  replaced by a real `centaur/settings/` directory containing the five
  `.dat` files from the card's small ext4 settings partition:
  `settings_1_2.dat`, `playscreendata_1_2.dat`, `clockdata_1_2.dat`,
  `chesstime_1_2.dat`, `chessgame_1_2.dat`.
  (`running.info`, `factory.info`, `epaper_vcom.info` referenced by the
  official card tool were not present on this card.) Archive members are
  owned `pi:pi` (uid/gid 1000) and preserve original modes.
- `upstream/dgtcentaurmods_1.3.3_armhf.deb` — pristine official package kept
  for rollback/comparison.
- `SHA256SUMS` — checksums for the archives.
- `repack-patched-deb.py` — reproducible .deb repack + validation script.

## Fresh install (order matters)

Extract the original Centaur archive **before** installing the patched deb.
The patched `postinst` then keeps/restores the original 32-bit ARM
`/home/pi/centaur/engines/stockfish_pi` instead of installing the package's
incompatible 64-bit aarch64 engine.

```bash
sudo apt update && sudo apt full-upgrade -y && sudo reboot
# reconnect after reboot, then:
sudo tar -C /home/pi -xpzf /tmp/centaur-original.tar.gz
sudo chown -R pi:pi /home/pi/centaur

sudo DEBIAN_FRONTEND=noninteractive apt install -y \
  /tmp/dgtcentaurmods_1.3.3+v1epd8.1_armhf.deb
sudo reboot
```

## Upgrade any existing V1 install (v1epd1–v1epd8) to v1epd8.1

```bash
sudo systemctl stop DGTCentaurMods.service centaurmods-web.service
sudo DEBIAN_FRONTEND=noninteractive apt install -y \
  /tmp/dgtcentaurmods_1.3.3+v1epd8.1_armhf.deb
sudo reboot
```

## Optional panel smoke test

After reboot, stop the services once and test the panel as user `pi`:

```bash
sudo systemctl stop DGTCentaurMods.service centaurmods-web.service
cd /opt/DGTCentaurMods
PYTHONPATH=/opt python3 test_epd_v1.py 2>&1 | tee /tmp/test_epd_v1.log
sudo systemctl start DGTCentaurMods.service centaurmods-web.service
```

## Notes

- Default config leaves OTA updates disabled. Do not rely on an OTA/apt
  upgrade retaining the V1 patch; keep this bundle to reapply if needed.
- Stock driver toggle without uninstalling: set
  `DGT_EPAPER_DRIVER=stock` in the service environment.
- Every refresh pays a ~0.4 s hardware-reset init and then waits for the
  panel waveform to finish: a full refresh takes about 2.25 s and a partial
  refresh (arrow move) about 0.92 s. This is intentional: the SSD1608/IL3820
  does not report BUSY reliably on this board, and starting the next command
  before the waveform ends aborts it and causes ghosting.
- The driver logs `e-Paper update started (... BUSY samples=...)` and
  `e-Paper update wait done after ...s` for every refresh in
  `/home/pi/debug.log`.
- Refresh tuning via service environment if needed:
  `DGT_EPAPER_FULL_REFRESH_EVERY=10` (set 5 for more aggressive anti-ghosting,
  or 0 to disable periodic full refreshes),
  `DGT_EPAPER_FULL_REFRESH_CHANGED_BYTES=96`,
  `DGT_EPAPER_FULL_REFRESH_CHANGED_ROWS=40`.
- Roll back to official 1.3.3 with:
  `sudo apt install --allow-downgrades -y /tmp/dgtcentaurmods_1.3.3_armhf.deb`
  (then reboot; the two added files are owned by the patched package and
  should be removed automatically).
