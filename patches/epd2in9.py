# *****************************************************************************
# * | File        :	  epd2in9.py
# * | Author      :   Waveshare team
# * | Function    :   Electronic paper driver
# * | Info        :
# *----------------
# * | This version:   V4.0
# * | Date        :   2019-06-20
# # | Info        :   python demo
# -----------------------------------------------------------------------------
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documnetation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to  whom the Software is
# furished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in
# all copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS OR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
# THE SOFTWARE.
#

import logging
import time
# DGTCentaurMods patch: use the project's existing epdconfig (DGT carrier
# board pin mapping / SPI bus) instead of Waveshare's package-relative one.
from DGTCentaurMods.display import epdconfig

# Display resolution
EPD_WIDTH       = 128
EPD_HEIGHT      = 296

logger = logging.getLogger(__name__)

class EPD:
    def __init__(self):
        self.reset_pin = epdconfig.RST_PIN
        self.dc_pin = epdconfig.DC_PIN
        self.busy_pin = epdconfig.BUSY_PIN
        self.cs_pin = epdconfig.CS_PIN
        self.width = EPD_WIDTH
        self.height = EPD_HEIGHT
        # DGTCentaurMods patch: epdconfig.module_init() calls SPI.open() every
        # time; track whether bus/GPIO are already up so repeated init() calls
        # for partial updates do not reopen/leak /dev/spidev1.0.
        self._hw_ready = False
        # DGTCentaurMods patch: the LUT currently loaded in the controller,
        # used to estimate the waveform duration (see WaitUntilDisplayDone).
        self._active_lut = None

    lut_full_update = [
        0x50, 0xAA, 0x55, 0xAA, 0x11, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0xFF, 0xFF, 0x1F, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00
    ]

    lut_partial_update  = [
        0x10, 0x18, 0x18, 0x08, 0x18, 0x18,
        0x08, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x13, 0x14, 0x44, 0x12,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00
    ]
        
    # Hardware reset
    def reset(self):
        epdconfig.digital_write(self.reset_pin, 1)
        epdconfig.delay_ms(200) 
        epdconfig.digital_write(self.reset_pin, 0)
        epdconfig.delay_ms(5)
        epdconfig.digital_write(self.reset_pin, 1)
        epdconfig.delay_ms(200)   

    def send_command(self, command):
        epdconfig.digital_write(self.dc_pin, 0)
        epdconfig.digital_write(self.cs_pin, 0)
        epdconfig.spi_writebyte([command])
        epdconfig.digital_write(self.cs_pin, 1)

    def send_data(self, data):
        epdconfig.digital_write(self.dc_pin, 1)
        epdconfig.digital_write(self.cs_pin, 0)
        epdconfig.spi_writebyte([data])
        epdconfig.digital_write(self.cs_pin, 1)

    # DGTCentaurMods patch: stream data in 1024-byte chunks so the full
    # 4736-byte frame needs only a handful of SPI transfers and DC/CS toggles.
    # Chunks stay below spidev's default 4096-byte transfer buffer limit.
    SPI_CHUNK_BYTES = 1024

    def send_data_bulk(self, data):
        epdconfig.digital_write(self.dc_pin, 1)
        epdconfig.digital_write(self.cs_pin, 0)
        for start in range(0, len(data), self.SPI_CHUNK_BYTES):
            epdconfig.spi_writebyte(list(data[start:start + self.SPI_CHUNK_BYTES]))
        epdconfig.digital_write(self.cs_pin, 1)
        
    # DGTCentaurMods patch: fail loudly instead of hanging forever when BUSY
    # never releases (wrong polarity, loose FPC cable, unpowered panel, ...).
    BUSY_TIMEOUT_S = 10.0

    def ReadBusy(self):
        start = time.time()
        last_level = None
        waited = False
        while True:
            level = epdconfig.digital_read(self.busy_pin)
            if level != last_level:
                if level == 1:
                    logger.debug("e-Paper BUSY pin (GPIO%d) HIGH (busy)", self.busy_pin)
                elif waited:
                    logger.debug("e-Paper BUSY pin (GPIO%d) LOW (idle) after %.2fs",
                                 self.busy_pin, time.time() - start)
                last_level = level
            if level == 0:      #  0: idle, 1: busy (active-HIGH BUSY)
                return
            waited = True
            elapsed = time.time() - start
            if elapsed > self.BUSY_TIMEOUT_S:
                msg = ("e-Paper BUSY timeout after %.1fs: GPIO%d stayed HIGH; "
                       "check BUSY polarity (must be active-HIGH on SSD1608/IL3820), "
                       "the 24-pin FPC cable and panel power" % (elapsed, self.busy_pin))
                logger.error(msg)
                raise RuntimeError(msg)
            epdconfig.delay_ms(20)

    # DGTCentaurMods patch: the SSD1608 runs the waveform asynchronously
    # after 0x20 MASTER_ACTIVATION. The BUSY line on this carrier board did
    # not report the update (it read idle immediately), so the driver used to
    # return while the panel was still being driven and the next refresh
    # (hardware reset + init, or RAM writes) aborted the waveform mid-way.
    # That left ghost arrows and half-updated bands on screen.
    # Wait at least the waveform duration derived from the LUT timing table
    # (TP nibbles in bytes 20..29) and the panel gate/dummy-line timing
    # (~22 ms per frame: full LUT 76 frames, partial LUT 20 frames), and
    # follow BUSY as well if it is ever seen asserting.
    FRAME_SECONDS = 0.022
    WAVEFORM_MARGIN = 1.08
    WAVEFORM_EXTRA_S = 0.03
    BUSY_SAMPLE_S = 0.05

    def _waveform_seconds(self):
        lut = self._active_lut or self.lut_full_update
        frames = 0
        for b in lut[20:30]:
            frames += (b & 0x0F) + ((b >> 4) & 0x0F)
        return frames, frames * self.FRAME_SECONDS

    def WaitUntilDisplayDone(self):
        frames, expected = self._waveform_seconds()
        start = time.time()
        deadline = start + expected * self.WAVEFORM_MARGIN + self.WAVEFORM_EXTRA_S
        levels = []
        sample_end = start + self.BUSY_SAMPLE_S
        while time.time() < sample_end:
            levels.append(epdconfig.digital_read(self.busy_pin))
            epdconfig.delay_ms(5)
        rose = any(
            levels[i] == 0 and levels[i + 1] == 1
            for i in range(len(levels) - 1)
        )
        logger.debug("e-Paper update started (lut frames=%d, expected %.2fs, BUSY samples=%s)",
                     frames, expected, "".join(str(x) for x in levels))
        if rose:
            # Active-HIGH BUSY was observed rising: also wait for it to fall.
            busy_deadline = start + self.BUSY_TIMEOUT_S
            while epdconfig.digital_read(self.busy_pin) == 1:
                if time.time() > busy_deadline:
                    logger.error(
                        "e-Paper BUSY still HIGH after %.1fs; continuing after fixed wait",
                        self.BUSY_TIMEOUT_S,
                    )
                    break
                epdconfig.delay_ms(10)
        remaining = deadline - time.time()
        if remaining > 0:
            time.sleep(remaining)
        logger.debug("e-Paper update wait done after %.2fs", time.time() - start)

    def TurnOnDisplay(self):
        self.send_command(0x22) # DISPLAY_UPDATE_CONTROL_2
        self.send_data(0xC4)
        self.send_command(0x20) # MASTER_ACTIVATION
        self.send_command(0xFF) # TERMINATE_FRAME_READ_WRITE
        self.WaitUntilDisplayDone()

    def SetWindow(self, x_start, y_start, x_end, y_end):
        self.send_command(0x44) # SET_RAM_X_ADDRESS_START_END_POSITION
        # x point must be the multiple of 8 or the last 3 bits will be ignored
        self.send_data((x_start >> 3) & 0xFF)
        self.send_data((x_end >> 3) & 0xFF)
        self.send_command(0x45) # SET_RAM_Y_ADDRESS_START_END_POSITION
        self.send_data(y_start & 0xFF)
        self.send_data((y_start >> 8) & 0xFF)
        self.send_data(y_end & 0xFF)
        self.send_data((y_end >> 8) & 0xFF)

    def SetCursor(self, x, y):
        self.send_command(0x4E) # SET_RAM_X_ADDRESS_COUNTER
        # x point must be the multiple of 8 or the last 3 bits will be ignored
        self.send_data((x >> 3) & 0xFF)
        self.send_command(0x4F) # SET_RAM_Y_ADDRESS_COUNTER
        self.send_data(y & 0xFF)
        self.send_data((y >> 8) & 0xFF)
        self.ReadBusy()
        
    def init(self, lut):
        if not self._hw_ready:
            if (epdconfig.module_init() != 0):
                return -1
            self._hw_ready = True
        # EPD hardware init start
        self.reset()
        
        self.send_command(0x01) # DRIVER_OUTPUT_CONTROL
        self.send_data((EPD_HEIGHT - 1) & 0xFF)
        self.send_data(((EPD_HEIGHT - 1) >> 8) & 0xFF)
        self.send_data(0x00) # GD = 0 SM = 0 TB = 0
        
        self.send_command(0x0C) # BOOSTER_SOFT_START_CONTROL 
        self.send_data(0xD7)
        self.send_data(0xD6)
        self.send_data(0x9D)
        
        self.send_command(0x2C) # WRITE_VCOM_REGISTER
        self.send_data(0xA8) # VCOM 7C
        
        self.send_command(0x3A) # SET_DUMMY_LINE_PERIOD
        self.send_data(0x1A) # 4 dummy lines per gate
        
        self.send_command(0x3B) # SET_GATE_TIME
        self.send_data(0x08) # 2us per line
        
        self.send_command(0x11) # DATA_ENTRY_MODE_SETTING
        self.send_data(0x03) # X increment Y increment
        
        self.send_command(0x32) # WRITE_LUT_REGISTER
        for i in range(0, len(lut)):
            self.send_data(lut[i])
        self._active_lut = list(lut)
        # EPD hardware init end
        return 0

    def getbuffer(self, image):
        # logger.debug("bufsiz = ",int(self.width/8) * self.height)
        image_monocolor = image.convert('1')
        imwidth, imheight = image_monocolor.size
        # logger.debug("imwidth = %d, imheight = %d",imwidth,imheight)
        if(imwidth == self.width and imheight == self.height):
            logger.debug("Vertical")
            # DGTCentaurMods patch: PIL's 1-bit packing is already the
            # SSD1608 RAM layout here (128 px/row = 16 bytes, no row padding,
            # black=0/white=1). Avoid the 37888-pixel Python loop per refresh.
            return list(image_monocolor.tobytes())
        buf = [0xFF] * (int(self.width/8) * self.height)
        pixels = image_monocolor.load()
        if(imwidth == self.height and imheight == self.width):
            logger.debug("Horizontal")
            for y in range(imheight):
                for x in range(imwidth):
                    newx = y
                    newy = self.height - x - 1
                    if pixels[x, y] == 0:
                        buf[int((newx + newy*self.width) / 8)] &= ~(0x80 >> (y % 8))
        else:
            for y in range(imheight):
                for x in range(imwidth):
                    if pixels[x, y] == 0:
                        buf[int((x + y*self.width) / 8)] &= ~(0x80 >> (x % 8))
        return buf

    def display(self, image):
        if (image == None):
            return
        # DGTCentaurMods patch: DATA_ENTRY_MODE 0x03 auto-increments X and wraps
        # to the next Y row, so one cursor at (0, 0) and one WRITE_RAM command
        # are enough for the whole frame (far fewer GPIO/SPI calls than per-row
        # SetCursor + 0x24).
        self.SetWindow(0, 0, self.width - 1, self.height - 1)
        self.SetCursor(0, 0)
        self.send_command(0x24) # WRITE_RAM
        self.send_data_bulk(image)
        self.TurnOnDisplay()
        
    def Clear(self, color=0xFF):
        self.SetWindow(0, 0, self.width - 1, self.height - 1)
        self.SetCursor(0, 0)
        self.send_command(0x24) # WRITE_RAM
        frame_bytes = int(self.width / 8) * self.height
        self.send_data_bulk([color] * frame_bytes)
        self.TurnOnDisplay()

    def sleep(self):
        self.send_command(0x10) # DEEP_SLEEP_MODE
        self.send_data(0x01)
        
        epdconfig.delay_ms(2000)
        epdconfig.module_exit()
        self._hw_ready = False
### END OF FILE ###

