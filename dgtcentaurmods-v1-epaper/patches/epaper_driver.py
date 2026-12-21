""" Provides Display Communication Services """

# DGT Centaur display control functions
#
# This file is part of the DGTCentaur Mods open source software
# ( https://github.com/EdNekebno/DGTCentaur )
#
# DGTCentaur Mods is free software: you can redistribute
# it and/or modify it under the terms of the GNU General Public
# License as published by the Free Software Foundation, either
# version 3 of the License, or (at your option) any later version.
#
# DGTCentaur Mods is distributed in the hope that it will
# be useful, but WITHOUT ANY WARRANTY; without even the implied warranty
# of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this file.  If not, see:
#
# https://github.com/EdNekebno/DGTCentaur/blob/master/LICENSE.md
#
# This and any other notices must remain intact and unaltered in any
# distribution, modification, variant, or derivative of this software.
#

import functools
import logging
import os
import threading
import time
from ctypes import *
from PIL import Image
import pathlib

from DGTCentaurMods.display import epd2in9

logger = logging.getLogger(__name__)


def _synchronized(method):
    """Serialize access to the shared SPI/GPIO panel and shadow state.

    epaper.py refreshes the panel from its update thread, while menu/UI code
    also calls driver.clear()/reset()/sleepDisplay() directly from the main
    thread. Without this lock those calls can interleave SPI commands and
    shadow-state updates, leaving the panel blank until a later refresh.
    RLock is required because powerOffDisplay() calls sleepDisplay().
    """
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return wrapper

# ---------------------------------------------------------------------------
# DGTCentaurMods patch: select the e-paper backend.
#
#   waveshare_v1 (default) -> pure-Python Waveshare epd2in9.py
#                             (HINK-E029A01 / SSD1608 / IL3820, 128x296)
#   stock                  -> original prebuilt epaperDriver.so
#
# Override at runtime with the environment variable DGT_EPAPER_DRIVER=stock
# (or edit DEFAULT_DRIVER below) to switch back to the stock driver without
# reverting epd2in9.py / epdconfig.py.
# ---------------------------------------------------------------------------
DEFAULT_DRIVER = "waveshare_v1"


def _env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


# SSD1608/IL3820 partial-LUT refreshes slowly accumulate ghosting a full
# refresh clears. Screen transitions already use the full LUT; for repeated
# tiny updates (selection arrow / status bar) a full refresh every N partials
# is a compromise between ghosting and responsiveness. Set
# DGT_EPAPER_FULL_REFRESH_EVERY=5 for the older, more aggressive setting or 0
# to disable periodic full refreshes.
FULL_REFRESH_EVERY = _env_int("DGT_EPAPER_FULL_REFRESH_EVERY", 10)

# A full-frame DisplayPartial() is treated as a new screen (full-LUT refresh)
# when it changes at least this many packed bytes or spans more than this many
# scanlines. Small updates (e.g. the clock/battery in the status bar) stay on
# the fast partial waveform. Set either threshold to 0 to disable that test.
FULL_REFRESH_CHANGED_BYTES = _env_int("DGT_EPAPER_FULL_REFRESH_CHANGED_BYTES", 96)
FULL_REFRESH_CHANGED_ROWS = _env_int("DGT_EPAPER_FULL_REFRESH_CHANGED_ROWS", 40)


class epaperDriver(object):
    """ Class representing epaperDriver Communications """

    instance = None
    driverFunc = None

    def __new__(cls):
        if cls.instance is None:
            cls.instance = super(epaperDriver, cls).__new__(cls)
            cls.instance._lock = threading.RLock()
            cls.instance._epd = None
            cls.instance._initialised = False
            cls.instance._shadow = None
            cls.instance._partial_count = 0
            cls.instance._lut_mode = None
            cls.instance._pending_clear = False
            mode = os.environ.get("DGT_EPAPER_DRIVER", DEFAULT_DRIVER).strip().lower()
            if mode == "stock":
                logger.debug("epaperDriver: using stock epaperDriver.so")
                cls.driverFunc = CDLL(str(pathlib.Path(__file__).parent.resolve()) + "/../display/epaperDriver.so")
                cls.driverFunc.openDisplay()
            else:
                logger.debug("epaperDriver: using Waveshare V1 epd2in9 (SSD1608/IL3820)")
                cls.instance._epd = epd2in9.EPD()
        return cls.instance

    def _using_stock(self):
        return self._epd is None

    def getbuffer(self, image):
        """ Converts a PIL image to a byte buffer """
        if not self._using_stock():
            return self._epd.getbuffer(image)
        buf = [0xFF] * (int(128 / 8) * 296)
        image_monocolor = image.convert('1')
        imwidth, imheight = image_monocolor.size
        pixels = image_monocolor.load()
        if(imwidth == 128 and imheight == 296):
            for y in range(imheight):
                for x in range(imwidth):
                    if pixels[x, y] == 0:
                        buf[int((x + y * 128) / 8)
                            ] &= ~(0x80 >> (x % 8))
        elif(imwidth == 296 and imheight == 128):
            for y in range(imheight):
                for x in range(imwidth):
                    newx = y
                    newy = 296 - x - 1
                    if pixels[x, y] == 0:
                        buf[int((newx + newy * 128) / 8)
                            ] &= ~(0x80 >> (y % 8))
        else:
            for y in range(imheight):
                for x in range(imwidth):
                    if pixels[x, y] == 0:
                        buf[int((x + y * 128) / 8)
                        ] &= ~(0x80 >> (x % 8))
        return bytes(buf)

    def _prepare(self, mode):
        """Hardware-reset the panel and reload registers + the full/partial LUT.

        The SSD1608/IL3820 V1 panel does not reliably run a display update
        from a cached LUT state: in the field a Clear() or full refresh only
        reached the panel when it was preceded by the complete EPD.init()
        sequence (reset pulse, register setup and 0x32 LUT write). Reusing
        the LUT loaded by an earlier init left the follow-up refresh without
        any visible update, so the screen stayed blank white until a later
        key press triggered a refresh that happened to call init() again.
        Re-running init before every refresh costs ~0.4 s (the reset pulse)
        but makes every Clear()/display() actually reach the panel.
        """
        epd = self._epd
        lut = epd.lut_full_update if mode == "full" else epd.lut_partial_update
        epd.init(lut)
        self._lut_mode = mode

    @_synchronized
    def init(self):
        """ Initialise the epaper display """
        if self._using_stock():
            self.driverFunc.init()
            return
        epd = self._epd
        # Startup: full-update LUT, then wipe any frozen factory image to white.
        epd.init(epd.lut_full_update)
        self._lut_mode = "full"
        epd.Clear(0xFF)
        self._shadow = Image.new('1', (epd.width, epd.height), 255)
        self._partial_count = 0
        self._pending_clear = False
        self._initialised = True
        logger.debug("epaperDriver.init: full init + Clear(0xFF)")

    @_synchronized
    def reset(self):
        """ Reset the epaper display """
        if self._using_stock():
            self.driverFunc.reset()
            return
        if not self._initialised:
            # epaper.initEpaper() calls reset() before init(); init() performs
            # module_init()+hardware reset, so do not touch GPIO yet.
            logger.debug("epaperDriver.reset: deferred until init()")
            return
        self._epd.reset()
        self._lut_mode = None

    @_synchronized
    def clear(self):
        """ Queue a white screen; performed as a full refresh on the next draw.

        epaper.py always calls clear() right before drawing a new screen
        (quickClear() after the welcome screen, clearScreen() inside doMenu()).
        Doing the white full-LUT refresh immediately and then a full-LUT
        refresh of the new menu produced two slow flashes in a row. Instead
        the blanking is remembered and the next refresh is promoted to a
        full-LUT refresh, which wipes the previous screen just as well.
        """
        if self._using_stock():
            self.driverFunc.clear()
            return
        epd = self._epd
        self._shadow = Image.new('1', (epd.width, epd.height), 255)
        self._pending_clear = True
        self._initialised = True
        self._partial_count = 0
        logger.debug("epaperDriver.clear: queued full clear")

    @_synchronized
    def display(self, bitmap):
        """ Display the passed black and white bitmap image (full refresh) """
        if self._using_stock():
            self.driverFunc.display(self.getbuffer(bitmap))
            return
        image = bitmap.convert('1')
        self._shadow = image.copy()
        self._full_refresh(image, "display()")

    @_synchronized
    def DisplayPartial(self, bitmap):
        """ Display the passed black and white bitmap image in Partial mode """
        if self._using_stock():
            self.driverFunc.displayPartial(self.getbuffer(bitmap))
            return
        epd = self._epd
        image = bitmap.convert('1')
        stats = self._change_stats(self._shadow, image, (epd.width + 7) // 8)
        pending = self._pending_clear
        self._shadow = image.copy()
        if pending:
            # The panel still shows the screen from before clear(); a full
            # refresh of this frame both clears and draws it.
            self._full_refresh(image, "full frame (after clear)")
            return
        if stats is None:
            self._full_refresh(image, "full frame (new frame)")
            return
        if stats == (0, 0):
            logger.debug("epaperDriver: DisplayPartial skipped (no change)")
            return
        changed, rows = stats
        desc = "full frame (changed=%d bytes, rows=%d)" % (changed, rows)
        if (
            (FULL_REFRESH_CHANGED_BYTES > 0 and changed >= FULL_REFRESH_CHANGED_BYTES)
            or (FULL_REFRESH_CHANGED_ROWS > 0 and rows > FULL_REFRESH_CHANGED_ROWS)
        ):
            # New screen / large redraw: full LUT removes any ghosting.
            self._full_refresh(image, desc)
        else:
            # Small change to the current screen: fast partial waveform.
            self._partial_refresh(image, desc)

    @_synchronized
    def DisplayRegion(self, y0, y1, bitmap):
        """ Display the passed black and white part bitmap image in Partial mode """
        if self._using_stock():
            self.driverFunc.displayRegion(y0, y1, self.getbuffer(bitmap))
            return
        epd = self._epd
        region = bitmap.convert('1')
        if self._shadow is None:
            self._shadow = Image.new('1', (epd.width, epd.height), 255)
        # y0 is the first row in the 128x296 display-orientation frame (same
        # convention epaper.py uses when calling the stock displayRegion()).
        top = int(y0)
        if not 0 <= top < epd.height:
            logger.error("epaperDriver.DisplayRegion: y0=%s outside 0..%d", y0, epd.height - 1)
            return
        old = self._shadow.copy()
        self._shadow.paste(region, (0, top))
        reason = "region y0=%s y1=%s" % (y0, y1)
        if self._pending_clear:
            # The rest of the panel still shows the pre-clear screen, so the
            # updated white frame (shadow) has to go out as a full refresh.
            self._full_refresh(self._shadow, reason + " (after clear)")
            return
        # epaper.py uses DisplayRegion whenever a key press happened
        # (epapermode == 1), even if the buffer change is a whole new screen
        # (e.g. returning to a menu, WPS/About text screens). A partial-LUT
        # refresh of a large change leaves strong ghosting, so promote large
        # region updates to a full refresh just like DisplayPartial().
        stats = self._change_stats(old, self._shadow, (epd.width + 7) // 8)
        if stats is not None and stats != (0, 0):
            changed, rows = stats
            if (
                (FULL_REFRESH_CHANGED_BYTES > 0 and changed >= FULL_REFRESH_CHANGED_BYTES)
                or (FULL_REFRESH_CHANGED_ROWS > 0 and rows > FULL_REFRESH_CHANGED_ROWS)
            ):
                self._full_refresh(
                    self._shadow,
                    reason + " (large region: changed=%d bytes, rows=%d)" % (changed, rows),
                )
                return
        # Small change (selection arrow / clock): fast partial-LUT refresh of
        # the maintained full frame (promoted periodically by _partial_refresh).
        self._partial_refresh(self._shadow, reason)

    @staticmethod
    def _change_stats(old, new, row_bytes):
        """Return (changed_bytes, changed_row_span) between two same-size images."""
        if old is None or old.size != new.size:
            return None
        a = old.tobytes()
        b = new.tobytes()
        changed = 0
        first = None
        last = None
        for i in range(len(a)):
            if a[i] != b[i]:
                changed += 1
                row = i // row_bytes
                if first is None:
                    first = row
                last = row
        if first is None:
            return (0, 0)
        return (changed, last - first + 1)

    def _full_refresh(self, image, reason):
        epd = self._epd
        start = time.time()
        self._prepare("full")
        epd.display(epd.getbuffer(image))
        self._partial_count = 0
        self._initialised = True
        self._pending_clear = False
        logger.debug("epaperDriver: full refresh (%.3fs, %s)",
                     time.time() - start, reason)

    def _partial_refresh(self, image, reason):
        epd = self._epd
        if not self._initialised:
            # After deep sleep the controller RAM/LUT state is gone; rebuild
            # the complete frame with the full waveform instead of partially
            # updating from an unknown state.
            self._full_refresh(image, reason + " (wake from sleep)")
            return
        if self._pending_clear:
            self._full_refresh(image, reason + " (after clear)")
            return
        self._partial_count += 1
        if FULL_REFRESH_EVERY > 0 and self._partial_count >= FULL_REFRESH_EVERY:
            # Ghosting guard: promote this update to a full-LUT refresh.
            self._full_refresh(
                image,
                reason + " (periodic full refresh after %d partials)" % self._partial_count,
            )
            return
        start = time.time()
        self._prepare("partial")
        epd.display(epd.getbuffer(image))
        self._initialised = True
        if FULL_REFRESH_EVERY > 0:
            logger.debug("epaperDriver: partial refresh %d/%d (%.3fs, %s)",
                         self._partial_count, FULL_REFRESH_EVERY,
                         time.time() - start, reason)
        else:
            logger.debug("epaperDriver: partial refresh (%.3fs, %s)",
                         time.time() - start, reason)

    @_synchronized
    def sleepDisplay(self):
        """ Puts the epaper display in sleep mode """
        if self._using_stock():
            self.driverFunc.sleepDisplay()
            return
        self._epd.sleep()
        self._initialised = False
        self._lut_mode = None
        logger.debug("epaperDriver.sleepDisplay: panel in deep sleep")

    @_synchronized
    def powerOffDisplay(self):
        """ Powers down the epaper display """
        if self._using_stock():
            self.driverFunc.powerOffDisplay()
            return
        self.sleepDisplay()
