# DGTCentaurMods 1.3.3 — V1 e-paper patch (`v1epd8.1`)

Community repack of the official **DGTCentaurMods 1.3.3 armhf** package with
fixes for the original **V1 2.9" e-paper panel** (HINK-E029A01, SSD1608/IL3820,
128×296, 24-pin FPC) as found in the DGT Centaur with a Raspberry Pi Zero 2 W.

Target setup:

- Raspberry Pi OS **Bullseye Legacy 32-bit Lite** (not Bookworm/Trixie), user `pi`
- DGT Centaur with the **V1** e-paper panel (not the V2/UC8151D panel)
- Original `/home/pi/centaur` extracted from *your own* original SD card
  (the proprietary DGT Centaur software is **not** included here)

Not affiliated with DGT or the DGTCentaurMods authors. DGTCentaurMods is
GPLv3 software: <https://github.com/EdNekebno/DGTCentaur>.

## What this fixes

1. **Blank white screen after the welcome screen / after selecting Settings**
   The Waveshare V1 `epd2in9` driver only loaded the LUT when switching
   between full and partial mode. On this panel a `Clear()` / full refresh
   that reused the cached LUT state was silently not executed, so the new
   menu only appeared after another button press triggered a refresh that
   happened to re-run the panel init. The patched wrapper
   (`patches/epaper_driver.py`) now runs the full `EPD.init()` sequence
   (reset, registers, LUT write) before every refresh.
2. **Ghost arrows / half-updated bands during fast navigation**
   The SSD1608 runs the waveform asynchronously after `0x20`
   MASTER_ACTIVATION, and the BUSY line reads idle immediately on this board.
   The driver returned while the panel was still refreshing, and the next
   refresh (reset + init) aborted the waveform mid-way. `patches/epd2in9.py`
   now waits the waveform duration derived from the active LUT timing table
   (full LUT 76 frames ≈ 1.84 s wait, partial LUT 20 frames ≈ 0.51 s wait,
   with margin). Large region updates (`DisplayRegion`) are also promoted to
   a full refresh to avoid partial-LUT ghosting on whole-screen changes.
3. **Button / menu robustness**
   - `keyPressed` no longer crashes when no menu is active (`curmenu is None`).
   - `doMenu()` draws the complete menu while the e-paper thread is paused,
     so the first refresh after `clearScreen()` already contains the arrow.
   - `clear()` is queued and promoted to a full refresh on the next draw, so
     welcome→menu and menu→Settings need one full flash instead of two.
   - Panel access is serialized with an `RLock`.
4. **Original Centaur Stockfish fix**
   The upstream package bundles a 47 MB **aarch64** `engines/stockfish_pi`
   that cannot run on 32-bit Raspberry Pi OS, and its `postinst` copied it
   over the original 32-bit ARM `/home/pi/centaur/engines/stockfish_pi`,
   making the original Centaur hang on its Loading screen. The slim package
   here **omits the broken aarch64 binary** (6.8 MB instead of 28 MB), and
   the patched `postinst` keeps an existing 32-bit ARM engine or restores it
   from `/home/pi/centaur/engines/stockfish` (or `stockfish_pi.bak`).

Performance with the wait enabled: a full refresh takes about 2.25 s and a
partial refresh (selection arrow) about 0.92 s including the 0.4 s reset.

## Files

- `release/dgtcentaurmods_1.3.3+v1epd8.1_armhf.deb` — ready-to-install package
  (official 1.3.3 payload + the patched files below, the incompatible bundled
  aarch64 `engines/stockfish_pi` removed, control `Version` set to
  `1.3.3+v1epd8.1`).
- `patches/` — the exact patched files placed into the deb:
  `epaper_driver.py`, `epd2in9.py`, `epaper.py`, `menu.py`, `board.py`,
  `postinst`, `test_epd_v1.py`.
- `tools/repack-patched-deb.py` — reproducible rebuild from the official deb.
- `INSTALL.md` — detailed install, upgrade, verification and rollback notes.
- `SHA256SUMS` — checksums.
- `upstream/` — place the official
  `dgtcentaurmods_1.3.3_armhf.deb` here if you want to rebuild.
- `LICENSE.md` — upstream DGTCentaurMods license (GPLv3).

## Install (fresh or upgrade)

Extract your own original Centaur archive to `/home/pi/centaur` first if it is
not already there, then:

```bash
sudo systemctl stop DGTCentaurMods.service centaurmods-web.service
sudo DEBIAN_FRONTEND=noninteractive apt install -y \
  /tmp/dgtcentaurmods_1.3.3+v1epd8.1_armhf.deb
sudo reboot
```

See `INSTALL.md` for the full fresh-install order, the optional panel smoke
test, and how to check the installed version:

```bash
dpkg -l | grep dgtcentaurmods
```

## Rebuild from source (optional)

Download the official 1.3.3 armhf package from the DGTCentaurMods GitHub
releases page and place it in `upstream/` (its sha256 is listed in
`SHA256SUMS`), then:

```bash
python3 tools/repack-patched-deb.py
```

The build script validates every archive entry, preserves upstream file
ownership/permissions, and rewrites
`release/dgtcentaurmods_1.3.3+v1epd8.1_armhf.deb`. Because the archive stores
build timestamps, rebuilding produces a new sha256; the shipped release deb's
checksum is the one listed in `SHA256SUMS`.

## What is NOT in this folder (do not redistribute)

- The proprietary original DGT Centaur software (`/home/pi/centaur`,
  `centaur-original.tar.gz`) — each user must use the copy from their own
  SD card.
- Original SD card images or boot partitions (`dgt centaur og.dmg`,
  `original sd/`) — they may also contain personal settings (`settings/*.dat`).
- Any Wi-Fi config (`wpa_supplicant.conf`), Lichess/API tokens, SSH keys,
  logs or debug output.

This package was scanned and contains only upstream DGTCentaurMods 1.3.3
files plus the GPL patches listed above; no credentials, tokens or personal
data.
