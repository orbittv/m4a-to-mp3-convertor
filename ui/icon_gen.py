import struct
import zlib
import math
import os


def _encode_png(width: int, height: int, rgba: bytearray) -> bytes:
    """Encode raw RGBA pixels to PNG bytes using stdlib zlib."""
    raw_rows = bytearray()
    stride = width * 4
    for y in range(height):
        raw_rows.append(0)  # filter type 0
        raw_rows.extend(rgba[y * stride : (y + 1) * stride])

    def _chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(bytes(raw_rows), 9))
        + _chunk(b"IEND", b"")
    )


def _render_icon_rgba(size: int) -> bytearray:
    """Render a crisp dark rounded-square audio waveform icon."""
    buf = bytearray(size * size * 4)
    radius = size * 0.22
    pad = size * 0.04

    # 5 equalizer bars: (x_center_norm, half_height_norm, color_rgb)
    bars = [
        (0.24, 0.16, (124, 106, 247)),  # ACCENT purple
        (0.37, 0.27, (137, 180, 250)),  # BLUE
        (0.50, 0.35, (166, 227, 161)),  # GREEN peak
        (0.63, 0.25, (137, 180, 250)),  # BLUE
        (0.76, 0.15, (124, 106, 247)),  # ACCENT purple
    ]
    bar_half_w = size * 0.046

    for y in range(size):
        for x in range(size):
            # Signed distance to rounded rectangle
            cx = x + 0.5
            cy = y + 0.5
            inner_min = pad + radius
            inner_max = size - pad - radius
            qx = max(inner_min - cx, 0.0, cx - inner_max)
            qy = max(inner_min - cy, 0.0, cy - inner_max)
            dist = math.hypot(qx, qy) - radius

            if dist > 0.75:
                continue  # transparent

            alpha = int(max(0.0, min(1.0, 0.75 - dist)) * 255)

            # Subtle vertical dark gradient (#252538 -> #1a1a28)
            t = y / max(1, size - 1)
            r = int(37 * (1 - t) + 24 * t)
            g = int(37 * (1 - t) + 24 * t)
            b = int(56 * (1 - t) + 38 * t)

            # Thin accent border
            if -size * 0.04 < dist <= 0.0:
                r, g, b = 124, 106, 247

            # Equalizer bars (rounded capsules)
            for bx_norm, bh_norm, (br, bg_c, bb) in bars:
                bx = bx_norm * size
                by_mid = 0.5 * size
                bh = bh_norm * size
                dx = abs(cx - bx)
                dy = max(0.0, abs(cy - by_mid) - max(0.0, bh - bar_half_w))
                bdist = math.hypot(dx, dy) - bar_half_w
                if bdist < 0.75:
                    cov = max(0.0, min(1.0, 0.75 - bdist))
                    r = int(r * (1 - cov) + br * cov)
                    g = int(g * (1 - cov) + bg_c * cov)
                    b = int(b * (1 - cov) + bb * cov)

            idx = (y * size + x) * 4
            buf[idx] = r
            buf[idx + 1] = g
            buf[idx + 2] = b
            buf[idx + 3] = alpha
    return buf


def generate_ico(output_path: str, sizes=(256, 64, 48, 32, 16)) -> str:
    """Create a multi-resolution Windows .ico file containing PNG frames."""
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    png_frames = [_encode_png(s, s, _render_icon_rgba(s)) for s in sizes]

    header = struct.pack("<HHH", 0, 1, len(sizes))
    entries = bytearray()
    offset = 6 + 16 * len(sizes)
    for s, png in zip(sizes, png_frames):
        dim = 0 if s >= 256 else s
        entries.extend(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset))
        offset += len(png)

    with open(output_path, "wb") as f:
        f.write(header)
        f.write(entries)
        for png in png_frames:
            f.write(png)
    return output_path


if __name__ == "__main__":
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    generate_ico(os.path.join(root, "assets", "icon.ico"))
