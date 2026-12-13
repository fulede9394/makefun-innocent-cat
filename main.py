"""Paints one flat-color frame: a blameless cat, a trail of red paw prints.

Pure standard library. The picture is drawn with bold shapes on an
oversampled canvas, box-downsampled for smooth edges, and encoded as a
PNG by hand (zlib + struct), then written to the output directory.
"""

import math
import os
import struct
import zlib

SCENE = {
    "size": 1024,
    "oversample": 2,
    "wall": (243, 229, 207),
    "floor": (43, 122, 130),
    "floor_dark": (35, 102, 110),
    "paint": (214, 40, 40),
    "paint_dark": (170, 28, 28),
    "fur": (240, 140, 52),
    "fur_dark": (205, 105, 32),
    "cream": (255, 243, 224),
    "pink": (238, 130, 140),
    "ink": (74, 48, 32),
    "gold": (245, 197, 66),
    "tin": (188, 196, 204),
    "tin_dark": (140, 150, 160),
}


def validate(cfg):
    if cfg["size"] != 1024:
        raise ValueError("entry must be 1024 by 1024")
    if cfg["oversample"] not in (1, 2, 3):
        raise ValueError("oversample must be 1, 2 or 3")
    for name, rgb in cfg.items():
        if isinstance(rgb, tuple) and len(rgb) != 3:
            raise ValueError("colour %s is not an RGB triple" % name)
    return cfg


class Canvas:
    """An RGB pixel buffer with flat-shape painters, in scene coordinates."""

    def __init__(self, size, scale):
        self.size = size
        self.scale = scale
        self.width = size * scale
        self.pixels = bytearray(self.width * self.width * 3)

    def _span(self, y, x0, x1, rgb):
        y = int(round(y * self.scale))
        if y < 0 or y >= self.width:
            return
        lo = max(0, int(round(x0 * self.scale)))
        hi = min(self.width - 1, int(round(x1 * self.scale)))
        if hi < lo:
            return
        row = y * self.width * 3
        self.pixels[row + lo * 3:row + (hi + 1) * 3] = bytes(rgb) * (hi - lo + 1)

    def rect(self, x0, y0, x1, y1, rgb):
        step = 1.0 / self.scale
        y = y0
        while y < y1:
            self._span(y, x0, x1, rgb)
            y += step

    def ellipse(self, cx, cy, rx, ry, rgb):
        step = 1.0 / self.scale
        y = cy - ry
        while y <= cy + ry:
            t = (y - cy) / ry
            half = rx * math.sqrt(max(0.0, 1.0 - t * t))
            self._span(y, cx - half, cx + half, rgb)
            y += step

    def circle(self, cx, cy, r, rgb):
        self.ellipse(cx, cy, r, r, rgb)

    def polygon(self, points, rgb):
        ys = [p[1] for p in points]
        step = 1.0 / self.scale
        y = min(ys)
        while y <= max(ys):
            hits = []
            for i in range(len(points)):
                x_a, y_a = points[i]
                x_b, y_b = points[(i + 1) % len(points)]
                if (y_a <= y < y_b) or (y_b <= y < y_a):
                    hits.append(x_a + (y - y_a) * (x_b - x_a) / (y_b - y_a))
            hits.sort()
            for i in range(0, len(hits) - 1, 2):
                self._span(y, hits[i], hits[i + 1], rgb)
            y += step

    def capsule(self, x0, y0, x1, y1, width, rgb):
        """A thick round-ended stroke from (x0, y0) to (x1, y1)."""
        r = width / 2.0
        dx, dy = x1 - x0, y1 - y0
        length_sq = dx * dx + dy * dy or 1.0
        step = 1.0 / self.scale
        y = min(y0, y1) - r
        while y <= max(y0, y1) + r:
            x = min(x0, x1) - r
            run_start = None
            while x <= max(x0, x1) + r:
                t = max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / length_sq))
                near_x, near_y = x0 + t * dx, y0 + t * dy
                inside = (x - near_x) ** 2 + (y - near_y) ** 2 <= r * r
                if inside and run_start is None:
                    run_start = x
                if not inside and run_start is not None:
                    self._span(y, run_start, x - step, rgb)
                    run_start = None
                x += step
            if run_start is not None:
                self._span(y, run_start, x - step, rgb)
            y += step

    def arc(self, cx, cy, rx, ry, start_deg, end_deg, width, rgb):
        """A stroked elliptical arc, angles in degrees, 0 at three o'clock."""
        steps = 48
        prev = None
        for i in range(steps + 1):
            ang = math.radians(start_deg + (end_deg - start_deg) * i / steps)
            point = (cx + rx * math.cos(ang), cy + ry * math.sin(ang))
            if prev is not None:
                self.capsule(prev[0], prev[1], point[0], point[1], width, rgb)
            prev = point

    def ring(self, cx, cy, rx, ry, thickness, rgb):
        step = 1.0 / self.scale
        y = cy - ry - thickness
        while y <= cy + ry + thickness:
            t = (y - cy) / ry
            if abs(t) <= 1.0:
                half = rx * math.sqrt(1.0 - t * t)
                inner_t = (y - cy) / max(1.0, ry - thickness)
                if abs(inner_t) < 1.0:
                    inner = (rx - thickness) * math.sqrt(1.0 - inner_t * inner_t)
                    self._span(y, cx - half, cx - inner, rgb)
                    self._span(y, cx + inner, cx + half, rgb)
                else:
                    self._span(y, cx - half, cx + half, rgb)
            y += step

    def downsampled_rows(self):
        """Box-average the oversampled buffer back to scene size, RGB rows."""
        s = self.scale
        rows = []
        for y in range(self.size):
            row = bytearray()
            for x in range(self.size):
                totals = [0, 0, 0]
                for dy in range(s):
                    base = ((y * s + dy) * self.width + x * s) * 3
                    for dx in range(s):
                        off = base + dx * 3
                        totals[0] += self.pixels[off]
                        totals[1] += self.pixels[off + 1]
                        totals[2] += self.pixels[off + 2]
                count = s * s
                row += bytes((totals[0] // count, totals[1] // count,
                              totals[2] // count))
            rows.append(bytes(row))
        return rows


def paw_print(cv, cx, cy, size, rgb, lean):
    """One print: a pad ellipse with three toes fanned ahead of it."""
    cv.ellipse(cx, cy, size * 0.62, size * 0.5, rgb)
    for spread in (-0.55, 0.0, 0.55):
        toe_x = cx + (spread + lean) * size
        toe_y = cy - size * (0.72 - abs(spread) * 0.25)
        cv.ellipse(toe_x, toe_y, size * 0.24, size * 0.3, rgb)


def paint_room(cv, cfg):
    cv.rect(0, 0, 1024, 648, cfg["wall"])
    cv.rect(0, 648, 1024, 1024, cfg["floor"])
    cv.rect(0, 640, 1024, 656, cfg["floor_dark"])
    # A plain rug under the suspect, so the red reads against teal and cream.
    cv.ellipse(690, 945, 330, 78, (250, 240, 218))


def paint_crime_scene(cv, cfg):
    # The tipped tin, mouth toward the cat, label still showing its colour.
    cv.polygon([(96, 742), (218, 700), (262, 786), (140, 830)], cfg["tin"])
    cv.polygon([(140, 770), (240, 736), (262, 786), (162, 822)], cfg["paint"])
    cv.ellipse(238, 744, 30, 46, cfg["tin_dark"])
    cv.ellipse(238, 744, 20, 36, cfg["paint_dark"])
    # The spill it left behind.
    cv.ellipse(300, 806, 118, 34, cfg["paint"])
    cv.ellipse(372, 828, 58, 20, cfg["paint"])
    cv.circle(430, 800, 13, cfg["paint"])
    cv.circle(196, 856, 10, cfg["paint"])
def paint_trail(cv, cfg):
    # Prints in the foreground, where nothing can hide them, ending at the paw.
    for cx, cy, size, lean in [(352, 942, 34, 0.10), (452, 978, 36, -0.08),
                               (552, 946, 35, 0.10), (648, 980, 36, -0.06)]:
        paw_print(cv, cx, cy, size, cfg["paint"], lean)


def paint_cat(cv, cfg):
    fur, dark, cream, ink = cfg["fur"], cfg["fur_dark"], cfg["cream"], cfg["ink"]
    # Tail curled neatly around the base, tip tucked in like a full stop.
    cv.arc(712, 856, 238, 104, 8, 168, 54, fur)
    cv.arc(712, 856, 238, 104, 128, 146, 56, dark)
    cv.arc(712, 856, 238, 104, 88, 102, 56, dark)
    # Haunches and chest: a tall, composed sit.
    cv.ellipse(712, 758, 196, 218, fur)
    cv.ellipse(712, 796, 118, 168, cream)
    # Front legs planted side by side, paws together, on best behaviour.
    cv.capsule(660, 800, 656, 918, 62, fur)
    cv.capsule(756, 800, 760, 918, 62, fur)
    cv.ellipse(654, 934, 48, 30, cream)
    # One paw is still wearing the evidence.
    cv.ellipse(762, 934, 48, 30, cfg["paint"])
    cv.ellipse(742, 918, 16, 12, cfg["paint_dark"])
    # Ears up, unbothered.
    cv.polygon([(574, 368), (556, 196), (682, 292)], fur)
    cv.polygon([(850, 368), (868, 196), (742, 292)], fur)
    cv.polygon([(590, 336), (580, 238), (656, 300)], cfg["pink"])
    cv.polygon([(834, 336), (844, 238), (768, 300)], cfg["pink"])
    # Head held high.
    cv.circle(712, 440, 172, fur)
    for offset in (-64, 0, 64):
        cv.capsule(712 + offset, 292, 712 + offset, 338, 17, dark)
    cv.ellipse(712, 512, 104, 74, cream)
    # Eyes serenely shut; the mouth is a small, satisfied curve.
    cv.arc(644, 438, 40, 30, 18, 162, 13, ink)
    cv.arc(780, 438, 40, 30, 18, 162, 13, ink)
    cv.polygon([(692, 488), (732, 488), (712, 512)], cfg["pink"])
    cv.arc(690, 512, 24, 20, 8, 118, 9, ink)
    cv.arc(734, 512, 24, 20, 62, 172, 9, ink)
    # Whiskers level, not a tremor among them.
    for side in (-1, 1):
        for lift in (-26, 0, 26):
            cv.capsule(712 + side * 86, 498 + lift // 2,
                       712 + side * 196, 486 + lift, 6, ink)
    # Cheek stripes, worn like a clean record.
    cv.capsule(556, 470, 606, 484, 15, dark)
    cv.capsule(868, 470, 818, 484, 15, dark)
    # The halo, sitting just slightly crooked.
    cv.ring(712, 232, 104, 30, 17, cfg["gold"])


def encode_png(rows, size):
    def chunk(tag, data):
        body = tag + data
        return (struct.pack(">I", len(data)) + body
                + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF))

    raw = b"".join(b"\x00" + row for row in rows)
    header = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def main():
    cfg = validate(SCENE)
    cv = Canvas(cfg["size"], cfg["oversample"])
    paint_room(cv, cfg)
    paint_crime_scene(cv, cfg)
    paint_cat(cv, cfg)
    paint_trail(cv, cfg)
    png = encode_png(cv.downsampled_rows(), cfg["size"])
    if len(png) > 1024 * 1024:
        raise ValueError("entry.png exceeds 1 MiB")
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "entry.png"), "wb") as handle:
        handle.write(png)


if __name__ == "__main__":
    main()
