#!/usr/bin/env python3
"""
Nada N12 Thermal Label Printer CLI Utility (ESC/POS Raster over RFCOMM)
Configured for 14x40mm labels (96x312 printable dots at 203 DPI) by default.
Supports presets, multi-line/two-zone text, component symbols, QR codes,
copies, rich CSV templates, and printed-row tracking.
"""

import argparse
import csv
import datetime
import math
import os
import sys
import time
from dataclasses import dataclass
from PIL import Image, ImageDraw, ImageFont

try:
    import qrcode
    HAS_QRCODE = True
except ImportError:
    HAS_QRCODE = False

DEFAULT_PORT = "/dev/rfcomm0"
DEFAULT_LABEL = "14x40"
DEFAULT_WIDTH_PX = 96       # 96 px = 12mm printhead width across 14mm tape
DEFAULT_LENGTH_PX = 312     # 312 px = 39mm printable length across 40mm label
DEFAULT_FONT_SIZE = 36
DEFAULT_SPEC_FONT_SIZE = 18
DEFAULT_DELAY = 3.5         # Seconds between labels in batch mode

# Label presets (width_px, length_px) at 203 DPI (~8 px/mm; printhead max is 96 px / 12 mm)
LABEL_PRESETS: dict[str, tuple[int, int]] = {
    "12x40": (96, 312),
    "14x30": (96, 232),
    "14x40": (96, 312),
    "14x50": (96, 392),
    "14x75": (96, 592),
}

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
]

RICH_CSV_COLUMNS = {
    "text", "label", "type", "value", "spec", "footprint",
    "symbol", "qr", "copies", "printed",
}

SYMBOL_ALIASES: dict[str, str] = {
    "resistor": "resistor",
    "res": "resistor",
    "r": "resistor",
    "capacitor": "capacitor",
    "cap": "capacitor",
    "c": "capacitor",
    "polarized_cap": "polarized_cap",
    "electrolytic": "polarized_cap",
    "ecap": "polarized_cap",
    "cap_pol": "polarized_cap",
    "cp": "polarized_cap",
    "inductor": "inductor",
    "ind": "inductor",
    "coil": "inductor",
    "l": "inductor",
    "diode": "diode",
    "d": "diode",
    "zener": "zener",
    "zener_diode": "zener",
    "zd": "zener",
    "led": "led",
    "transistor": "transistor",
    "bjt": "transistor",
    "npn": "transistor",
    "pnp": "transistor",
    "q": "transistor",
    "mosfet": "mosfet",
    "mostfet": "mosfet",
    "fet": "fet",
    "jfet": "fet",
    "rf_transistor": "rf_transistor",
    "rf": "rf_transistor",
    "rf_bjt": "rf_transistor",
    "rft": "rf_transistor",
    "ic": "ic",
    "chip": "ic",
    "mcu": "ic",
    "opamp": "ic",
    "u": "ic",
    "fuse": "fuse",
    "f": "fuse",
    "switch": "switch",
    "sw": "switch",
    "button": "switch",
    "btn": "switch",
    "connector": "connector",
    "conn": "connector",
    "header": "connector",
    "pin": "connector",
    "j": "connector",
    "device": "device",
    "misc": "device",
    "other": "device",
    "module": "device",
    "wire": "wire",
    "cable": "wire",
    "jumper": "wire",
    "lead": "wire",
    "mechanical": "mechanical",
    "mech": "mechanical",
    "screw": "mechanical",
    "bolt": "mechanical",
    "nut": "mechanical",
    "washer": "mechanical",
    "hardware": "mechanical",
}

CANONICAL_SYMBOLS = sorted(set(SYMBOL_ALIASES.values()))


@dataclass
class LabelJob:
    text: str = ""
    subtext: str = ""
    symbol: str | None = None
    qr_data: str | None = None
    copies: int = 1
    csv_row_index: int | None = None


def resolve_symbol_name(name: str | None) -> str | None:
    if not name:
        return None
    key = name.strip().lower().replace("-", "_").replace(" ", "_")
    return SYMBOL_ALIASES.get(key)


def find_font(custom_font: str | None, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if custom_font and os.path.exists(custom_font):
        return ImageFont.truetype(custom_font, size)
    for candidate in FONT_CANDIDATES:
        if os.path.exists(candidate):
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def image_to_escpos_raster(img: Image.Image) -> bytes:
    """Convert a 1-bit PIL Image (0=black, 1=white) into GS v 0 raster command bytes."""
    rotated = img.rotate(90, expand=True)
    w, h = rotated.size
    if w % 8 != 0:
        raise ValueError(f"Printhead width ({w} px) must be divisible by 8.")

    pixels = rotated.load()
    raw = bytearray()
    for row in range(h):
        for byte_idx in range(w // 8):
            byte = 0
            for bit in range(8):
                if pixels[byte_idx * 8 + bit, row] == 0:
                    byte |= 1 << (7 - bit)
            raw.append(byte)

    header = (
        b"\x1b\x40"
        + b"\x1d\x76\x30\x00"
        + (w // 8).to_bytes(2, "little")
        + h.to_bytes(2, "little")
    )
    return header + bytes(raw)


def generate_qr_image(data: str, target_size: int) -> Image.Image:
    """Generate a crisp 1-bit QR code with uniform module sizing when possible."""
    if not HAS_QRCODE:
        raise RuntimeError(
            "QR support requires the 'qrcode' package. Install with: pip install qrcode (or sudo apt install python3-qrcode)"
        )
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=1,
        border=1,
    )
    qr.add_data(data)
    qr.make(fit=True)
    modules = qr.modules_count + (qr.border * 2)
    box_size = target_size // modules

    if box_size >= 1:
        qr.box_size = box_size
        qr_img = qr.make_image(fill_color="black", back_color="white").convert("1")
        canvas = Image.new("1", (target_size, target_size), 1)
        offset = (target_size - qr_img.size[0]) // 2
        canvas.paste(qr_img, (offset, offset))
        return canvas

    resampling = getattr(Image, "Resampling", Image).NEAREST
    qr_img = qr.make_image(fill_color="black", back_color="white").convert("1")
    return qr_img.resize((target_size, target_size), resampling)


def render_symbol(symbol_name: str, size: int) -> Image.Image:
    """Draw a crisp 1-bit monochrome electronic/hardware component symbol."""
    name = resolve_symbol_name(symbol_name)
    if not name:
        raise ValueError(f"Unknown symbol '{symbol_name}'. Available: {', '.join(CANONICAL_SYMBOLS)}")

    # Draw at 2x resolution then downsample to 1-bit with nearest/threshold for clean stroke alignment
    scale = 1
    s = size * scale
    img = Image.new("1", (s, s), 1)
    d = ImageDraw.Draw(img)
    w = max(2, s // 18)  # Primary stroke width
    thin = max(1, w - 1)
    cy = s // 2
    cx = s // 2
    pad = max(3, s // 12)

    if name == "resistor":
        d.line([(pad, cy), (int(s * 0.2), cy)], fill=0, width=w)
        d.line([(int(s * 0.8), cy), (s - pad, cy)], fill=0, width=w)
        pts = [
            (int(s * 0.20), cy),
            (int(s * 0.27), int(s * 0.30)),
            (int(s * 0.36), int(s * 0.70)),
            (int(s * 0.45), int(s * 0.30)),
            (int(s * 0.55), int(s * 0.70)),
            (int(s * 0.64), int(s * 0.30)),
            (int(s * 0.73), int(s * 0.70)),
            (int(s * 0.80), cy),
        ]
        d.line(pts, fill=0, width=w, joint="curve")

    elif name == "capacitor":
        lx = int(s * 0.42)
        rx = int(s * 0.58)
        d.line([(pad, cy), (lx, cy)], fill=0, width=w)
        d.line([(rx, cy), (s - pad, cy)], fill=0, width=w)
        d.line([(lx, int(s * 0.2)), (lx, int(s * 0.8))], fill=0, width=w)
        d.line([(rx, int(s * 0.2)), (rx, int(s * 0.8))], fill=0, width=w)

    elif name == "polarized_cap":
        lx = int(s * 0.40)
        rx = int(s * 0.56)
        d.line([(pad, cy), (lx, cy)], fill=0, width=w)
        d.line([(rx, cy), (s - pad, cy)], fill=0, width=w)
        d.line([(lx, int(s * 0.2)), (lx, int(s * 0.8))], fill=0, width=w)
        d.arc([rx, int(s * 0.18), int(s * 0.90), int(s * 0.82)], start=125, end=235, fill=0, width=w)
        # '+' sign on the left
        px = int(s * 0.24)
        py = int(s * 0.28)
        pr = max(4, s // 11)
        d.line([(px - pr, py), (px + pr, py)], fill=0, width=thin)
        d.line([(px, py - pr), (px, py + pr)], fill=0, width=thin)

    elif name == "inductor":
        d.line([(pad, cy), (int(s * 0.18), cy)], fill=0, width=w)
        d.line([(int(s * 0.82), cy), (s - pad, cy)], fill=0, width=w)
        x0 = int(s * 0.18)
        x1 = int(s * 0.82)
        bumps = 4
        bw = (x1 - x0) / bumps
        for i in range(bumps):
            bx0 = int(x0 + i * bw)
            bx1 = int(x0 + (i + 1) * bw)
            d.arc([bx0, int(s * 0.30), bx1, int(s * 0.70)], start=180, end=360, fill=0, width=w)

    elif name in ("diode", "zener", "led"):
        tx0 = int(s * 0.32)
        tx1 = int(s * 0.66)
        top = int(s * 0.24)
        bot = int(s * 0.76)
        d.line([(pad, cy), (tx0, cy)], fill=0, width=w)
        d.line([(tx1, cy), (s - pad, cy)], fill=0, width=w)
        d.polygon([(tx0, top), (tx0, bot), (tx1, cy)], fill=0)
        d.line([(tx1, top), (tx1, bot)], fill=0, width=w)
        if name == "zener":
            tick = max(5, s // 10)
            d.line([(tx1 - tick, top), (tx1, top)], fill=0, width=w)
            d.line([(tx1, bot), (tx1 + tick, bot)], fill=0, width=w)
        elif name == "led":
            # Two small light-emission arrows pointing up-right
            for ox, oy in ((0.50, 0.26), (0.64, 0.34)):
                ax0, ay0 = int(s * ox), int(s * oy)
                ax1, ay1 = ax0 + int(s * 0.14), ay0 - int(s * 0.14)
                d.line([(ax0, ay0), (ax1, ay1)], fill=0, width=thin)
                d.line([(ax1, ay1), (ax1 - max(4, s // 12), ay1)], fill=0, width=thin)
                d.line([(ax1, ay1), (ax1, ay1 + max(4, s // 12))], fill=0, width=thin)

    elif name in ("transistor", "rf_transistor"):
        # Circle body for BJT
        c_pad = int(s * 0.14)
        if name == "rf_transistor":
            c_top = int(s * 0.24)
            c_bot = int(s * 0.90)
            c_left = int(s * 0.16)
            c_right = int(s * 0.82)
            cy_b = (c_top + c_bot) // 2
            bx = int(s * 0.40)
            d.ellipse([c_left, c_top, c_right, c_bot], outline=0, width=thin)
            d.line([(pad, cy_b), (bx, cy_b)], fill=0, width=w)
            d.line([(bx, c_top + int(s * 0.13)), (bx, c_bot - int(s * 0.13))], fill=0, width=w)
            d.line([(bx, cy_b - int(s * 0.08)), (int(s * 0.66), c_top + int(s * 0.10))], fill=0, width=w)
            d.line([(int(s * 0.66), c_top + int(s * 0.10)), (int(s * 0.66), c_top - int(s * 0.02))], fill=0, width=w)
            d.line([(bx, cy_b + int(s * 0.08)), (int(s * 0.66), c_bot - int(s * 0.10))], fill=0, width=w)
            d.line([(int(s * 0.66), c_bot - int(s * 0.10)), (int(s * 0.66), s - pad)], fill=0, width=w)
            # RF wave arcs at top
            for r in (int(s * 0.10), int(s * 0.18)):
                d.arc([cx - r, pad, cx + r, pad + r * 2], start=210, end=330, fill=0, width=thin)
        else:
            d.ellipse([c_pad, c_pad, s - c_pad, s - c_pad], outline=0, width=thin)
            bx = int(s * 0.38)
            d.line([(pad, cy), (bx, cy)], fill=0, width=w)
            d.line([(bx, int(s * 0.28)), (bx, int(s * 0.72))], fill=0, width=w)
            # Collector
            d.line([(bx, int(s * 0.40)), (int(s * 0.66), int(s * 0.22))], fill=0, width=w)
            d.line([(int(s * 0.66), int(s * 0.22)), (int(s * 0.66), pad)], fill=0, width=w)
            # Emitter with small arrow tip
            ex, ey = int(s * 0.66), int(s * 0.78)
            d.line([(bx, int(s * 0.60)), (ex, ey)], fill=0, width=w)
            d.line([(ex, ey), (ex, s - pad)], fill=0, width=w)
            d.polygon([(ex, ey), (int(s * 0.50), int(s * 0.74)), (int(s * 0.58), int(s * 0.64))], fill=0)

    elif name == "mosfet":
        # Gate vertical bar + broken channel (3 segments) + Drain/Source
        gx = int(s * 0.34)
        chx = int(s * 0.46)
        d.line([(pad, int(s * 0.70)), (gx, int(s * 0.70))], fill=0, width=w)
        d.line([(gx, int(s * 0.24)), (gx, int(s * 0.74))], fill=0, width=w)
        # 3 insulated channel segments
        d.line([(chx, int(s * 0.22)), (chx, int(s * 0.36))], fill=0, width=w)
        d.line([(chx, int(s * 0.43)), (chx, int(s * 0.57))], fill=0, width=w)
        d.line([(chx, int(s * 0.64)), (chx, int(s * 0.78))], fill=0, width=w)
        # Drain & Source leads
        dx = int(s * 0.72)
        d.line([(chx, int(s * 0.29)), (dx, int(s * 0.29))], fill=0, width=w)
        d.line([(dx, int(s * 0.29)), (dx, pad)], fill=0, width=w)
        d.line([(chx, int(s * 0.71)), (dx, int(s * 0.71))], fill=0, width=w)
        d.line([(dx, int(s * 0.71)), (dx, s - pad)], fill=0, width=w)
        # Bulk line to source
        d.line([(chx, cy), (dx, cy)], fill=0, width=thin)
        d.line([(dx, cy), (dx, int(s * 0.71))], fill=0, width=thin)

    elif name == "fet":
        # JFET: continuous channel bar, gate arrow pointing in, Drain/Source
        chx = int(s * 0.46)
        gx_end = chx - max(2, w // 2)
        dx = int(s * 0.72)
        d.line([(chx, int(s * 0.22)), (chx, int(s * 0.78))], fill=0, width=w)
        d.line([(pad, cy), (gx_end, cy)], fill=0, width=w)
        d.polygon(
            [(gx_end, cy), (gx_end - int(s * 0.14), cy - int(s * 0.10)), (gx_end - int(s * 0.14), cy + int(s * 0.10))],
            fill=0,
        )
        d.line([(chx, int(s * 0.26)), (dx, int(s * 0.26))], fill=0, width=w)
        d.line([(dx, int(s * 0.26)), (dx, pad)], fill=0, width=w)
        d.line([(chx, int(s * 0.74)), (dx, int(s * 0.74))], fill=0, width=w)
        d.line([(dx, int(s * 0.74)), (dx, s - pad)], fill=0, width=w)

    elif name == "ic":
        bx0, by0 = int(s * 0.26), int(s * 0.16)
        bx1, by1 = int(s * 0.74), int(s * 0.84)
        d.rectangle([bx0, by0, bx1, by1], outline=0, width=w)
        # Pin 1 notch
        nr = max(3, s // 14)
        d.arc([cx - nr, by0 - nr, cx + nr, by0 + nr], start=0, end=180, fill=0, width=thin)
        # 4 pins on each side
        for i in range(4):
            py = int(by0 + (by1 - by0) * (i + 0.5) / 4)
            d.line([(pad, py), (bx0, py)], fill=0, width=w)
            d.line([(bx1, py), (s - pad, py)], fill=0, width=w)

    elif name == "fuse":
        bx0, by0 = int(s * 0.22), int(s * 0.30)
        bx1, by1 = int(s * 0.78), int(s * 0.70)
        d.rectangle([bx0, by0, bx1, by1], outline=0, width=w)
        d.line([(pad, cy), (s - pad, cy)], fill=0, width=w)

    elif name == "switch":
        lx, rx = int(s * 0.28), int(s * 0.72)
        cr = max(4, s // 14)
        d.line([(pad, cy), (lx - cr, cy)], fill=0, width=w)
        d.line([(rx + cr, cy), (s - pad, cy)], fill=0, width=w)
        d.ellipse([lx - cr, cy - cr, lx + cr, cy + cr], outline=0, width=w)
        d.ellipse([rx - cr, cy - cr, rx + cr, cy + cr], outline=0, width=w)
        d.line([(lx + cr - 1, cy - cr + 1), (rx - 2, int(s * 0.24))], fill=0, width=w)

    elif name == "connector":
        bx0, by0 = int(s * 0.16), int(s * 0.28)
        bx1, by1 = int(s * 0.84), int(s * 0.72)
        d.rectangle([bx0, by0, bx1, by1], outline=0, width=w)
        pr = max(3, s // 14)
        for i in range(3):
            px = int(bx0 + (bx1 - bx0) * (i + 0.5) / 3)
            d.ellipse([px - pr, cy - pr, px + pr, cy + pr], fill=0)

    elif name == "device":
        # Rounded module box with inner chip/gear dot
        bx0, by0 = int(s * 0.16), int(s * 0.16)
        bx1, by1 = int(s * 0.84), int(s * 0.84)
        d.rounded_rectangle([bx0, by0, bx1, by1], radius=max(5, s // 8), outline=0, width=w)
        ir = max(5, s // 6)
        d.rectangle([cx - ir, cy - ir, cx + ir, cy + ir], outline=0, width=w)
        dr = max(2, s // 16)
        d.ellipse([cx - dr, cy - dr, cx + dr, cy + dr], fill=0)

    elif name == "wire":
        # Curved insulated wire with stripped conductor ends
        d.line([(pad, int(s * 0.62)), (int(s * 0.22), int(s * 0.62))], fill=0, width=thin)
        d.line([(int(s * 0.78), int(s * 0.38)), (s - pad, int(s * 0.38))], fill=0, width=thin)
        pts = []
        steps = 16
        for i in range(steps + 1):
            t = i / steps
            x = int(s * (0.22 + 0.56 * t))
            y = int(cy + s * 0.14 * math.cos(t * math.pi))
            pts.append((x, y))
        d.line(pts, fill=0, width=max(w + 1, s // 10), joint="curve")

    elif name == "mechanical":
        # Hex bolt/nut head with inner threaded hole
        r_outer = int(s * 0.40)
        hex_pts = [
            (
                cx + int(r_outer * math.cos(math.radians(60 * i))),
                cy + int(r_outer * math.sin(math.radians(60 * i))),
            )
            for i in range(6)
        ]
        d.polygon(hex_pts, outline=0, width=w)
        r_inner = int(s * 0.16)
        d.ellipse([cx - r_inner, cy - r_inner, cx + r_inner, cy + r_inner], outline=0, width=w)

    return img


def wrap_lines(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> list[str]:
    """Split explicit newlines and wrap any line that exceeds max_width."""
    raw_lines = text.replace("\\n", "\n").splitlines()
    final_lines: list[str] = []
    for raw in raw_lines:
        if not raw.strip():
            final_lines.append("")
            continue
        words = raw.split(" ")
        current = words[0]
        for word in words[1:]:
            test = f"{current} {word}"
            bbox = draw.textbbox((0, 0), test, font=font)
            if (bbox[2] - bbox[0]) <= max_width:
                current = test
            else:
                final_lines.append(current)
                current = word
        final_lines.append(current)
    return final_lines or [""]


def measure_block(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.ImageFont,
    max_width: int,
    line_spacing: int,
) -> tuple[list[tuple[str, int, int, int]], int, int]:
    lines = wrap_lines(draw, text, font, max_width)
    metrics: list[tuple[str, int, int, int]] = []
    max_w = 0
    total_h = 0
    for idx, line in enumerate(lines):
        bbox = draw.textbbox((0, 0), line or "Ag", font=font)
        lw = bbox[2] - bbox[0] if line else 0
        lh = bbox[3] - bbox[1]
        metrics.append((line, lw, lh, bbox[1]))
        max_w = max(max_w, lw)
        total_h += lh + (line_spacing if idx > 0 else 0)
    return metrics, max_w, total_h


def render_label(
    text: str = "",
    subtext: str = "",
    symbol: str | None = None,
    qr_data: str | None = None,
    width_px: int = DEFAULT_WIDTH_PX,
    length_px: int = DEFAULT_LENGTH_PX,
    font_path: str | None = None,
    font_size: int = DEFAULT_FONT_SIZE,
    spec_font_size: int = DEFAULT_SPEC_FONT_SIZE,
    auto_fit: bool = True,
    line_spacing: int = 4,
) -> Image.Image:
    """Render a 1-bit label with optional QR code, component symbol, and single/two-zone text."""
    img = Image.new("1", (length_px, width_px), 1)
    draw = ImageDraw.Draw(img)

    margin_x = 6
    margin_y = 4
    cursor_x = margin_x
    has_text = bool(text.strip() or subtext.strip())

    if qr_data:
        qr_size = width_px - (margin_y * 2)  # 88x88 px on 96px tape
        qr_img = generate_qr_image(qr_data, qr_size)
        if has_text or symbol:
            img.paste(qr_img, (cursor_x, margin_y))
            cursor_x += qr_size + 6
        else:
            qr_x = (length_px - qr_size) // 2
            img.paste(qr_img, (qr_x, margin_y))
            return img

    if symbol:
        sym_size = min(width_px - (margin_y * 2), 48 if qr_data else 60)
        sym_img = render_symbol(symbol, sym_size)
        sym_y = (width_px - sym_size) // 2
        if has_text:
            img.paste(sym_img, (cursor_x, sym_y))
            cursor_x += sym_size + 6
        else:
            sym_x = cursor_x + max(0, (length_px - cursor_x - margin_x - sym_size) // 2)
            img.paste(sym_img, (sym_x, sym_y))
            return img

    if not has_text:
        return img

    avail_w = max(16, length_px - cursor_x - margin_x)
    avail_h = max(16, width_px - (margin_y * 2))

    # Single-zone mode (classic text only)
    if not subtext.strip():
        size = font_size
        min_size = 12
        while True:
            font = find_font(font_path, size)
            metrics, max_w, total_h = measure_block(draw, text, font, avail_w, line_spacing)
            if not auto_fit or (max_w <= avail_w and total_h <= avail_h) or size <= min_size:
                break
            size -= 2

        cur_y = margin_y + max(0, (avail_h - total_h) // 2)
        for line, lw, lh, top_offset in metrics:
            if line:
                cur_x = cursor_x + max(0, (avail_w - lw) // 2)
                draw.text((cur_x, cur_y - top_offset), line, font=font, fill=0)
            cur_y += lh + line_spacing
        return img

    # Two-zone mode: bold primary value + smaller secondary spec/footprint
    gap = 6
    main_size = font_size
    sub_size = spec_font_size
    min_main = 14
    min_sub = 11

    while True:
        main_font = find_font(font_path, main_size)
        sub_font = find_font(font_path, sub_size)
        main_metrics, main_max_w, main_h = measure_block(draw, text, main_font, avail_w, line_spacing) if text.strip() else ([], 0, 0)
        sub_metrics, sub_max_w, sub_h = measure_block(draw, subtext, sub_font, avail_w, max(2, line_spacing - 1))
        total_h = main_h + (gap if main_h else 0) + sub_h
        fits = max(main_max_w, sub_max_w) <= avail_w and total_h <= avail_h
        if not auto_fit or fits or (main_size <= min_main and sub_size <= min_sub):
            break
        if main_size > min_main:
            main_size -= 2
        if total_h > avail_h and sub_size > min_sub:
            sub_size -= 1

    cur_y = margin_y + max(0, (avail_h - total_h) // 2)
    if main_metrics:
        for line, lw, lh, top_offset in main_metrics:
            if line:
                cur_x = cursor_x + max(0, (avail_w - lw) // 2)
                draw.text((cur_x, cur_y - top_offset), line, font=main_font, fill=0)
            cur_y += lh + line_spacing
        cur_y += gap - line_spacing

    for line, lw, lh, top_offset in sub_metrics:
        if line:
            cur_x = cursor_x + max(0, (avail_w - lw) // 2)
            draw.text((cur_x, cur_y - top_offset), line, font=sub_font, fill=0)
        cur_y += lh + max(2, line_spacing - 1)

    return img


def render_calibration_label(width_px: int, length_px: int) -> Image.Image:
    img = Image.new("1", (length_px, width_px), 1)
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, length_px - 1, width_px - 1], outline=0, width=2)
    draw.line([0, 0, length_px - 1, width_px - 1], fill=0, width=1)
    draw.line([0, width_px - 1, length_px - 1, 0], fill=0, width=1)
    return img


def send_to_printer_stream(stream, payload: bytes, feed_after: bool = False) -> None:
    stream.write(payload)
    if feed_after:
        stream.write(b"\x0a")
    stream.flush()
    time.sleep(0.4)


def send_to_printer(payload: bytes, port: str, feed_after: bool = False) -> None:
    with open(port, "wb") as p:
        send_to_printer_stream(p, payload, feed_after=feed_after)


def parse_positive_int(raw: str | None, default: int = 1) -> int:
    if raw is None or not str(raw).strip():
        return default
    val = int(str(raw).strip())
    if val < 1:
        raise ValueError(f"Copies must be >= 1, got {val}")
    return val


def load_batch_jobs(
    batch_path: str,
    only_new: bool = False,
    default_copies: int = 1,
) -> tuple[list[LabelJob], dict | None]:
    """
    Load batch jobs from CSV or plain text.
    - Rich CSV (headered): optional columns type, value, spec, footprint, text, symbol, qr, copies, printed
    - Simple CSV (no header): 1-2 positional columns (text, optional qr)
    - TXT format: one label per line; use 'text || qr_data' to include a QR code, and '\\n' for line breaks
    Returns (jobs, csv_state) where csv_state is used for --mark-printed updates.
    """
    jobs: list[LabelJob] = []
    if batch_path == "-":
        lines = sys.stdin.read().splitlines()
        is_csv = False
    else:
        with open(batch_path, "r", encoding="utf-8", newline="") as f:
            lines = f.read().splitlines()
        is_csv = batch_path.lower().endswith(".csv")

    if not is_csv:
        for line in lines:
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            if "||" in line:
                txt, qr = line.split("||", 1)
                jobs.append(LabelJob(text=txt.strip(), qr_data=qr.strip() or None, copies=default_copies))
            else:
                jobs.append(LabelJob(text=line.strip(), copies=default_copies))
        return jobs, None

    raw_rows = list(csv.reader(lines))
    if not raw_rows:
        return [], None

    header = [h.strip() for h in raw_rows[0]]
    header_lower = [h.lower() for h in header]
    is_rich = any(col in RICH_CSV_COLUMNS for col in header_lower)

    if is_rich:
        data_rows: list[list[str]] = []
        for r in raw_rows[1:]:
            if not any(cell.strip() for cell in r):
                continue
            # Pad short rows to match header length
            padded = r + [""] * max(0, len(header) - len(r))
            data_rows.append(padded)

        csv_state = {
            "path": batch_path,
            "header": header,
            "header_lower": header_lower,
            "rows": data_rows,
        }

        for row_idx, row in enumerate(data_rows):
            row_map = {header_lower[i]: row[i].strip() for i in range(len(header_lower))}
            printed_val = row_map.get("printed", "")
            if only_new and printed_val:
                continue

            val = row_map.get("value", "")
            txt = row_map.get("text", "") or row_map.get("label", "")
            spec = row_map.get("spec", "")
            footprint = row_map.get("footprint", "")
            part_type = row_map.get("type", "")
            sym_raw = row_map.get("symbol", "")
            qr = row_map.get("qr", "") or None
            copies = parse_positive_int(row_map.get("copies"), default_copies)

            # Determine symbol: explicit symbol column wins; else try matching type
            symbol = resolve_symbol_name(sym_raw) or resolve_symbol_name(part_type)
            if sym_raw and not resolve_symbol_name(sym_raw):
                raise ValueError(
                    f"Unknown symbol '{sym_raw}' in CSV row {row_idx + 2}. "
                    f"Available: {', '.join(CANONICAL_SYMBOLS)}"
                )

            primary = val or txt
            if not primary and part_type and not symbol:
                primary = part_type

            sub_parts = [p for p in (spec, footprint) if p]
            subtext = "  ".join(sub_parts)
            # If both text and value were given, treat text as secondary only if spec/footprint empty
            if val and txt and not subtext:
                subtext = txt

            if primary or subtext or symbol or qr:
                jobs.append(
                    LabelJob(
                        text=primary,
                        subtext=subtext,
                        symbol=symbol,
                        qr_data=qr,
                        copies=copies,
                        csv_row_index=row_idx,
                    )
                )
        return jobs, csv_state

    # Simple 1-2 column CSV without header
    for row in raw_rows:
        if not any(cell.strip() for cell in row):
            continue
        txt = row[0].strip() if len(row) >= 1 else ""
        qr = row[1].strip() if len(row) >= 2 and row[1].strip() else None
        if txt or qr:
            jobs.append(LabelJob(text=txt, qr_data=qr, copies=default_copies))
    return jobs, None


def mark_csv_row_printed(csv_state: dict, row_index: int) -> None:
    """Update the 'printed' column of a CSV row with today's ISO date and save."""
    header = csv_state["header"]
    header_lower = csv_state["header_lower"]
    rows = csv_state["rows"]

    if "printed" not in header_lower:
        header.append("printed")
        header_lower.append("printed")
        for r in rows:
            r.append("")

    printed_col = header_lower.index("printed")
    rows[row_index][printed_col] = datetime.date.today().isoformat()

    with open(csv_state["path"], "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Print multi-line text, component symbols, QR codes, or batch labels to a Nada N12 over RFCOMM."
    )
    parser.add_argument("text", nargs="*", help=r"Label text (use \n for explicit line breaks)")
    parser.add_argument("--subtext", default="", help="Smaller secondary line (e.g. '1% 1/4W 0603')")
    parser.add_argument(
        "--symbol",
        default=None,
        help=f"Component symbol on the left ({', '.join(CANONICAL_SYMBOLS)})",
    )
    parser.add_argument("--qr", default=None, help="Data/URL to encode as a QR block on the left")
    parser.add_argument("--batch", default=None, help="Path to a .csv or .txt batch file (or '-' for stdin)")
    parser.add_argument("--only-new", action="store_true", help="Skip CSV rows where 'printed' is non-empty (default behavior)")
    parser.add_argument("--all", dest="print_all", action="store_true", help="Print all CSV rows, including ones already marked 'printed'")
    parser.add_argument("--mark-printed", action="store_true", help="Write today's date to the CSV 'printed' column after printing")
    parser.add_argument("--copies", type=int, default=1, help="Number of copies per label (default: 1)")
    parser.add_argument("--delay", type=float, default=DEFAULT_DELAY, help=f"Seconds to pause between labels (default: {DEFAULT_DELAY})")
    parser.add_argument("--calibrate", action="store_true", help="Print a border calibration pattern")
    parser.add_argument("--port", default=DEFAULT_PORT, help=f"Serial port (default: {DEFAULT_PORT})")
    parser.add_argument(
        "--label",
        choices=sorted(LABEL_PRESETS.keys()),
        default=DEFAULT_LABEL,
        help=f"Label size preset (default: {DEFAULT_LABEL})",
    )
    parser.add_argument("--width", type=int, default=None, help=f"Override printhead width in px, divisible by 8 (preset default: {DEFAULT_WIDTH_PX})")
    parser.add_argument("--length", type=int, default=None, help=f"Override label length in px (preset default: {DEFAULT_LENGTH_PX})")
    parser.add_argument("--font", default=None, help="Path to a .ttf font file")
    parser.add_argument("--size", type=int, default=DEFAULT_FONT_SIZE, help=f"Starting font size in pt (default: {DEFAULT_FONT_SIZE})")
    parser.add_argument("--spec-size", type=int, default=DEFAULT_SPEC_FONT_SIZE, help=f"Starting secondary/spec font size in pt (default: {DEFAULT_SPEC_FONT_SIZE})")
    parser.add_argument("--no-autofit", action="store_true", help="Disable automatic font shrinking for long/multi-line text")
    parser.add_argument("--feed", action="store_true", help="Send a trailing newline feed after printing")
    parser.add_argument("--preview", default=None, help="Save PNG preview (adds index suffix in batch mode)")
    parser.add_argument("--dry-run", action="store_true", help="Do not write to the serial port")

    args = parser.parse_args()

    if args.copies < 1:
        parser.error("--copies must be >= 1")

    preset_w, preset_l = LABEL_PRESETS[args.label]
    width_px = args.width if args.width is not None else preset_w
    length_px = args.length if args.length is not None else preset_l

    if args.symbol and not resolve_symbol_name(args.symbol):
        parser.error(f"Unknown symbol '{args.symbol}'. Available: {', '.join(CANONICAL_SYMBOLS)}")

    if args.calibrate:
        img = render_calibration_label(width_px, length_px)
        if args.preview:
            img.save(args.preview)
            print(f"Saved preview to {args.preview}")
        if not args.dry_run:
            payload = image_to_escpos_raster(img)
            send_to_printer(payload, args.port, feed_after=args.feed)
            print(f"Sent calibration ({len(payload)} bytes) to {args.port}")
        return

    csv_state = None
    jobs: list[LabelJob] = []
    if args.batch:
        only_new = not args.print_all
        try:
            jobs, csv_state = load_batch_jobs(args.batch, only_new=only_new, default_copies=args.copies)
        except ValueError as exc:
            parser.error(str(exc))
        if not jobs:
            print(f"No labels to print from {args.batch}" + (" (all rows already marked printed; use --all to reprint)." if only_new else "."))
            return
    elif args.text or args.subtext or args.symbol or args.qr:
        jobs = [
            LabelJob(
                text=" ".join(args.text),
                subtext=args.subtext,
                symbol=args.symbol,
                qr_data=args.qr,
                copies=args.copies,
            )
        ]
    else:
        parser.error("Provide label text, --symbol, --qr, --batch, or --calibrate.")

    total_prints = sum(j.copies for j in jobs)
    print_num = 0
    rendered_jobs: list[tuple[LabelJob, Image.Image]] = []

    for idx, job in enumerate(jobs, start=1):
        img = render_label(
            text=job.text,
            subtext=job.subtext,
            symbol=job.symbol,
            qr_data=job.qr_data,
            width_px=width_px,
            length_px=length_px,
            font_path=args.font,
            font_size=args.size,
            spec_font_size=args.spec_size,
            auto_fit=not args.no_autofit,
        )

        if args.preview:
            if len(jobs) == 1:
                out_path = args.preview
            else:
                base, ext = os.path.splitext(args.preview)
                out_path = f"{base}_{idx:03d}{ext or '.png'}"
            img.save(out_path)
            print(f"[{idx}/{len(jobs)}] Saved preview to {out_path}")

        rendered_jobs.append((job, img))

    if args.dry_run:
        return

    # Keep the RFCOMM serial port open for the entire batch to avoid reconnect hangs
    with open(args.port, "wb") as port_stream:
        for job, img in rendered_jobs:
            payload = image_to_escpos_raster(img)
            for copy_idx in range(1, job.copies + 1):
                print_num += 1
                send_to_printer_stream(port_stream, payload, feed_after=args.feed)
                copy_tag = f" (copy {copy_idx}/{job.copies})" if job.copies > 1 else ""
                extras = []
                if job.symbol:
                    extras.append(f"sym:{job.symbol}")
                if job.qr_data:
                    extras.append(f"QR:{job.qr_data}")
                extra_str = f" [{', '.join(extras)}]" if extras else ""
                print(f"[{print_num}/{total_prints}] Printed: {job.text!r}{extra_str}{copy_tag}")
                if print_num < total_prints and args.delay > 0:
                    time.sleep(args.delay)

            if args.mark_printed and csv_state is not None and job.csv_row_index is not None:
                mark_csv_row_printed(csv_state, job.csv_row_index)


if __name__ == "__main__":
    main()
