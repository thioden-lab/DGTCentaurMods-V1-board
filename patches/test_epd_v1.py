#!/usr/bin/env python3
"""Standalone smoke test for the V1 2.9\" e-paper panel (HINK-E029A01).

Panel:    HINK-E029A01 / E029A01-FPC-A1 / GDEH029A1 (296x128, 24-pin FPC)
Driver:   Waveshare V1 epd2in9.py (SSD1608 / IL3820)
Usage:    PYTHONPATH=/opt python3 test_epd_v1.py     (run on the Pi only)
"""

import logging
import os
import sys
import time

# Allow running from /opt/DGTCentaurMods without PYTHONPATH set: the parent
# directory (/opt) must be importable for the DGTCentaurMods package.
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_HERE))

from PIL import Image, ImageDraw, ImageFont

from DGTCentaurMods.display import epd2in9, epdconfig

TAG = "test_epd_v1"


def log(message):
    print("[%s %s] %s" % (TAG, time.strftime("%H:%M:%S"), message), flush=True)


def log_busy(tag):
    """Print the current BUSY pin level (0 = idle/LOW, 1 = busy/HIGH)."""
    try:
        level = epdconfig.digital_read(epdconfig.BUSY_PIN)
        log("BUSY GPIO%d=%d (%s) [%s]" % (
            epdconfig.BUSY_PIN, level,
            "busy/HIGH" if level == 1 else "idle/LOW", tag))
    except Exception as exc:
        log("BUSY read failed [%s]: %r" % (tag, exc))


def load_font(size):
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ):
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    return ImageFont.load_default()


def centered_text(draw, y, text, font, width, fill=0):
    try:
        bbox = draw.textbbox((0, 0), text, font=font)
        tw = bbox[2] - bbox[0]
    except AttributeError:  # very old Pillow
        tw = draw.textsize(text, font=font)[0]
    draw.text((max(0, (width - tw) // 2), y), text, font=font, fill=fill)


def build_base_image(width, height):
    """Bordered orientation test card with corner labels."""
    image = Image.new("1", (width, height), 255)
    draw = ImageDraw.Draw(image)
    font = load_font(14)
    small = load_font(11)

    # Outer frame (2 px) and inner border
    draw.rectangle([(0, 0), (width - 1, height - 1)], outline=0, width=2)
    draw.rectangle([(4, 4), (width - 5, height - 5)], outline=0, width=1)

    # Corner labels
    draw.text((8, 8), "TL", font=font, fill=0)
    draw.text((width - 34, 8), "TR", font=font, fill=0)
    draw.text((8, height - 24), "BL", font=font, fill=0)
    draw.text((width - 34, height - 24), "BR", font=font, fill=0)

    # Up arrow at the top edge so rotation is unambiguous
    draw.polygon([(width // 2, 14), (width // 2 - 10, 30), (width // 2 + 10, 30)], fill=0)
    draw.rectangle([(width // 2 - 3, 30), (width // 2 + 3, 46)], fill=0)
    draw.text((width // 2 + 14, 18), "TOP", font=small, fill=0)

    # Centre orientation text
    centered_text(draw, 88, "DGT Centaur", font, width)
    centered_text(draw, 110, "V1 e-paper 128x296", small, width)
    centered_text(draw, 128, "HINK-E029A01", small, width)
    centered_text(draw, 146, "SSD1608 / IL3820", small, width)
    centered_text(draw, 164, "epd2in9.py (V1)", small, width)
    return image


def build_partial_image(base, width, height, counter):
    """Copy of the base image with a counter/timestamp for a partial update."""
    image = base.copy()
    draw = ImageDraw.Draw(image)
    font = load_font(13)
    small = load_font(11)
    # Clear the lower centre box and write the partial-update marker
    draw.rectangle([(10, 196), (width - 11, 256)], fill=255, outline=0)
    centered_text(draw, 202, "PARTIAL UPDATE #%d" % counter, font, width)
    centered_text(draw, 222, time.strftime("%Y-%m-%d %H:%M:%S"), small, width)
    centered_text(draw, 238, "partial LUT + display()", small, width)
    return image


def main():
    logging.basicConfig(
        level=logging.DEBUG,
        stream=sys.stdout,
        format="[%(asctime)s %(name)s %(levelname)s] %(message)s",
    )
    log("starting V1 e-paper smoke test")
    log("driver module: %s (epd2in9.epdconfig is project epdconfig: %s)" % (
        epd2in9.__file__, getattr(epd2in9, "epdconfig", None) is epdconfig))

    epd = epd2in9.EPD()
    width, height = epd.width, epd.height
    log("panel resolution %dx%d, pins RST=%s DC=%s CS=%s BUSY=%s" % (
        width, height, epdconfig.RST_PIN, epdconfig.DC_PIN,
        epdconfig.CS_PIN, epdconfig.BUSY_PIN))

    # 1. Full init LUT
    log("STEP 1: epd.init(lut_full_update)")
    epd.init(epd.lut_full_update)
    log_busy("after full init")

    # 2. Wipe any frozen factory image to white
    log("STEP 2: epd.Clear(0xFF)")
    epd.Clear(0xFF)
    log_busy("after Clear(0xFF)")
    time.sleep(0.5)

    # 3. Draw the bordered orientation test image (full-frame update)
    log("STEP 3: drawing bordered orientation test image + full display()")
    base = build_base_image(width, height)
    epd.display(epd.getbuffer(base))
    log_busy("after full test image display()")

    # 4. Wait 2 seconds as required
    log("STEP 4: waiting 2s")
    time.sleep(2)

    # 5. One partial-refresh update (counter + timestamp)
    log("STEP 5: one partial refresh (counter + timestamp)")
    partial = build_partial_image(base, width, height, 1)
    epd.init(epd.lut_partial_update)
    epd.display(epd.getbuffer(partial))
    log_busy("after partial refresh")

    # 6. Deep sleep / release SPI + GPIO
    log("STEP 6: epd.sleep()")
    epd.sleep()
    log("done (panel is in deep sleep; BUSY pin is no longer driven/read)")


if __name__ == "__main__":
    main()
