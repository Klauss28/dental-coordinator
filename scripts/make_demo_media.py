"""Makes the made-up X-ray-like pictures in src/dentdesk/demo_media. Standard library only.

They are grey drawings of teeth with the word DEMO on them, so nobody mistakes them for a real
X-ray. Run it from the project root: python scripts/make_demo_media.py"""

import math
import random
import struct
import zlib
from pathlib import Path

WIDTH, HEIGHT = 480, 240
TARGET = Path(__file__).resolve().parent.parent / "src" / "dentdesk" / "demo_media"

# A 5x7 letter shape for each letter of the word, one string per row.
FONT = {
    "D": ["1110.", "1..1.", "1...1", "1...1", "1...1", "1..1.", "1110."],
    "E": ["11111", "1....", "1....", "1111.", "1....", "1....", "11111"],
    "M": ["1...1", "11.11", "1.1.1", "1...1", "1...1", "1...1", "1...1"],
    "O": [".111.", "1...1", "1...1", "1...1", "1...1", "1...1", ".111."],
}


class Canvas:
    def __init__(self, seed: int):
        self.rng = random.Random(seed)  # noqa: S311 - only for picture noise
        self.rows = []
        for y in range(HEIGHT):
            base = 18 + int(26 * math.sin(math.pi * y / HEIGHT))
            self.rows.append([base + self.rng.randint(-5, 5) for _ in range(WIDTH)])

    def plot(self, x: int, y: int, value: int, weight: float = 1.0) -> None:
        if 0 <= x < WIDTH and 0 <= y < HEIGHT:
            old = self.rows[y][x]
            self.rows[y][x] = max(0, min(255, round(old + (value - old) * weight)))

    def ellipse(self, cx: float, cy: float, rx: float, ry: float, value: int, soft: float = 0.9):
        for y in range(int(cy - ry) - 1, int(cy + ry) + 2):
            for x in range(int(cx - rx) - 1, int(cx + rx) + 2):
                distance = ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2
                if distance <= 1:
                    edge = 1 - distance
                    self.plot(x, y, value + self.rng.randint(-4, 4), soft * min(1.0, edge * 3))

    def tooth(self, cx: float, top: float, crown: float, root: float, up: bool, value: int = 205):
        """A tooth: a rounded crown and a tapering root. `up` roots point up (upper jaw)."""
        sign = -1 if up else 1
        self.ellipse(cx, top - sign * crown / 2, 15, crown / 2, value)
        for step in range(int(root)):
            width = 9 - 6 * step / root
            self.ellipse(cx, top + sign * step, width, 2.2, value - 25, 0.8)

    def text(self, word: str, x: int, y: int, scale: int, value: int) -> None:
        for letter in word:
            for row, line in enumerate(FONT[letter]):
                for col, mark in enumerate(line):
                    if mark == "1":
                        for dy in range(scale):
                            for dx in range(scale):
                                self.plot(x + col * scale + dx, y + row * scale + dy, value)
            x += 6 * scale

    def png(self) -> bytes:
        raw = b"".join(b"\x00" + bytes(row) for row in self.rows)

        def chunk(kind: bytes, data: bytes) -> bytes:
            body = kind + data
            return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

        header = struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 0, 0, 0, 0)
        return (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b"")
        )


def panoramic() -> bytes:
    canvas = Canvas(1)
    for index in range(8):
        cx = 60 + index * 52
        canvas.tooth(cx, 112, 34, 46, up=True)
        canvas.tooth(cx + 6, 132, 30, 44, up=False)
    for y in range(95, 150):  # the screw of an implant: a bright post with threads
        canvas.plot(216, y, 250)
        canvas.plot(217, y, 250)
        if y % 4 == 0:
            for x in range(211, 223):
                canvas.plot(x, y, 235)
    canvas.text("DEMO", 18, 12, 4, 240)
    return canvas.png()


def single_tooth() -> bytes:
    canvas = Canvas(2)
    canvas.ellipse(240, 110, 52, 70, 215)
    for step in range(95):
        width = 34 - 22 * step / 95
        canvas.ellipse(240, 168 + step * 0.5, width, 3, 195, 0.85)
    for y in range(120, 232):  # the canal inside the root
        canvas.plot(240 + round(2 * math.sin(y / 9)), y, 60, 0.9)
    canvas.text("DEMO", 18, 12, 4, 240)
    return canvas.png()


def lower_arch() -> bytes:
    canvas = Canvas(3)
    for index in range(7):
        angle = (index - 3) / 3 * 0.9
        cx = 240 + 190 * math.sin(angle)
        top = 70 + 70 * (1 - math.cos(angle))
        canvas.tooth(cx, top, 30, 30, up=False, value=225 if index == 3 else 200)
    canvas.ellipse(240, 70, 14, 12, 252)  # a crown on the middle tooth
    canvas.text("DEMO", 18, 12, 4, 240)
    return canvas.png()


def main() -> None:
    TARGET.mkdir(parents=True, exist_ok=True)
    for name, make in (
        ("demo_xray_panoramic", panoramic),
        ("demo_xray_single_tooth", single_tooth),
        ("demo_xray_lower_arch", lower_arch),
    ):
        data = make()
        (TARGET / f"{name}.png").write_bytes(data)
        print(f"{name}.png: {len(data)} bytes")


if __name__ == "__main__":
    main()
