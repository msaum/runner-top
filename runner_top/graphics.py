import base64
import io
import os
import re
import select
import sys
import tempfile
import termios
import time
import tty
from functools import lru_cache
from pathlib import Path

from rich.text import Text

from .metrics import SERIES, axis_label, metric_value, series, window

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    Image = None


def graphs(history, width, depth):
    gutter = 18 if width >= 60 else 13
    span = max(1, min(720, width - 4 - gutter))
    data, cadence = window(history, span)
    step = 12 if span <= 120 else 24 if span <= 240 else 60
    axis = [" "] * span
    for age in range(0, span, step):
        label = axis_label(age, cadence)
        end = span - age
        if end >= len(label):
            axis[end - len(label) : end] = label
    lines = []
    for i, (label, unit, color) in enumerate(SERIES):
        samples = series(data, i)
        peak = max((v for v, _ in samples if v is not None), default=None)

        def fmt(v):
            return metric_value(i, v)

        current = history[-1][1][0][i]
        marker = data[-1][1]
        heading = f"{label} {fmt(current)}{unit if current is not None else ''}"
        heading += marker
        for row in range(1, depth + 1):
            caption = heading if row == 1 else f"peak {fmt(peak)}" if row == 2 else ""
            line = Text(
                caption[: gutter - 1].ljust(gutter - 1),
                "bold " + color if row == 1 else "dim",
            )
            if depth == 1 and peak is not None:
                now, high = fmt(current) + marker, fmt(peak)
                choices = [
                    (f"{name} {now}", " ↑" + high)
                    for name in (label, ("Run", "Q", "Age")[i], label[0])
                ]
                choices.append((label[0] + " " + now, "↑" + high))
                if i == 2:

                    def short_age(value):
                        if value is None:
                            return "—"
                        minutes = int(value)
                        return (
                            f"{minutes // 60}h{minutes % 60:02}m"
                            if minutes >= 60
                            else f"{minutes}m"
                        )

                    choices.append(
                        ("O " + short_age(current) + marker, "↑" + short_age(peak))
                    )
                for base, suffix in choices:
                    if len(base + suffix) < gutter:
                        line = Text(base, "bold " + color) + Text(
                            suffix.ljust(gutter - 1 - len(base)), "dim"
                        )
                        break
            line.append("│", "dim")
            for col in range(span):
                age = span - 1 - col
                grid = "┊" if age and age % step == 0 else " "
                if age >= len(samples):
                    line.append(grid, "bright_black")
                    continue
                value, missing = samples[-1 - age]
                level = max(1, round(value * 8 * depth / peak)) if value else 0
                block = " ▁▂▃▄▅▆▇█"[max(0, min(8, level - 8 * (depth - row)))]
                if row == depth and not value:
                    block = "·" if value is None else "─"
                if row == depth and missing in ("!", "*"):
                    block = missing
                if block == " ":
                    line.append(grid, "bright_black")
                else:
                    line.append(
                        block,
                        "dim " + color
                        if missing == "held"
                        else "yellow"
                        if missing
                        else color,
                    )
            lines.append(line)
    lines.append(
        Text(f"{cadence}s/grid".ljust(gutter - 1) + "└" + "".join(axis), "dim")
    )
    return lines


@lru_cache(None)
def font(size):
    path = Path(__file__).with_name("fonts") / "DejaVuSansMono.ttf"
    return ImageFont.truetype(str(path), size)


def chart(history, cols, rows):
    width, height = cols * 12, rows * 24
    img = Image.new("RGB", (width, height), "#091422")
    d = ImageDraw.Draw(img)
    margin = 142 if cols >= 60 else 90
    right = width - 24
    count = min(720, max(12, (right - margin) // 8))
    data, cadence = window(history, count)
    count = max(12, len(data))

    def x(age):
        return right - round(age * (right - margin) / (count - 1))

    band = (height - 22) // 3
    ticks = next(
        n for n in [12, 24, 36, 60, 120] if n * (right - margin) / (count - 1) >= 76
    )
    ink = "#e2efff"
    muted = "#819bb6"
    amber = "#ffbf57"
    for i, (label, unit, color) in enumerate(SERIES):
        y = i * band
        top = y + 8
        base = y + band - 8
        rgb = bytes.fromhex(color[1:])
        current = history[-1][1][0]
        marker = data[-1][1]
        vals = [v for v, _ in series(data, i)]
        peak = max((v for v in vals if v is not None), default=None)

        def fmt(v):
            return metric_value(i, v)

        d.rectangle((0, y + 4, 3, y + band - 4), fill=color)
        label_size = 14
        peak_text = fmt(peak)
        if i == 2 and cols < 60 and peak is not None and peak >= 60:
            hours, minutes = divmod(int(peak), 60)
            peak_text = f"{hours}h{minutes:02}m"
        if band < 62 and peak is not None:
            suffix = "↑" + peak_text
            if margin < 120:
                label = ("Run", "Q", "Age")[i]
            label_size = next(
                (
                    size
                    for size in range(14, 8, -1)
                    if font(size).getlength(label + " " + suffix) <= margin - 17
                ),
                9,
            )
            if font(label_size).getlength(label + " " + suffix) <= margin - 17:
                d.text(
                    (margin - 5, y + 3),
                    suffix,
                    font=font(label_size),
                    fill=muted,
                    anchor="ra",
                )
        d.text((12, y + 3), label, font=font(label_size), fill=color)
        size = 20 if margin > 100 and band >= 60 else 14
        d.text(
            (11, y + max(28, band // 2)),
            fmt(current[i]) + marker,
            font=font(size),
            fill=ink,
            anchor="lm",
        )
        if unit:
            d.text(
                (margin - 10, y + 3),
                unit.strip(),
                font=font(12),
                fill=muted,
                anchor="rt",
            )
        if band >= 62:
            prefix = "↑" if cols < 60 else "peak "
            d.text((12, base - 8), prefix + peak_text, font=font(13), fill=muted)
        for j in range(3):
            gy = top + (base - top) * j // 2
            d.line((margin, gy, right, gy), fill="#192f44")
        for age in range(0, count, ticks):
            px = x(age)
            d.line((px, top, px, base), fill="#284159")
            if i == 2:
                d.text(
                    (px, height - 12),
                    axis_label(age, cadence),
                    anchor="mm",
                    font=font(13),
                    fill=muted,
                )
        mask = Image.new("L", img.size)
        m = ImageDraw.Draw(mask)
        segments = []
        prev = None
        for idx, v in enumerate(vals):
            if data[idx][1] == "!":
                prev = None
            if v is None:
                prev = None
                continue
            point = (
                x(len(vals) - 1 - idx),
                base - round(v / (peak or 1) * (base - top)),
            )
            if prev:
                m.polygon([prev, point, (point[0], base), (prev[0], base)], fill=255)
                segments.append(
                    (
                        prev,
                        point,
                        muted
                        if data[idx][1] == "held"
                        else amber
                        if data[idx][1]
                        else color,
                    )
                )
            else:
                d.ellipse(
                    (point[0] - 2, point[1] - 2, point[0] + 2, point[1] + 2),
                    fill=amber if data[idx][1] else color,
                )
            if not prev:
                m.rectangle((point[0] - 4, point[1], point[0], base), fill=255)
            prev = None if data[idx][1] == "!" else point
        tint = Image.new("RGB", img.size)
        brush = ImageDraw.Draw(tint)
        for py in range(top, base + 1):
            alpha = 0.06 + 0.48 * (base - py) / (base - top)
            brush.line(
                (margin, py, right, py),
                fill=tuple(
                    round(a * alpha + b * (1 - alpha)) for a, b in zip(rgb, (9, 20, 34))
                ),
            )
        img.paste(tint, mask=mask)
        for p, q, c in segments:
            d.line((p, q), fill=c, width=3)
        if prev:
            px, py = prev
            d.ellipse((px - 5, py - 5, px + 5, py + 5), fill=amber if marker else color)
            d.ellipse((px - 2, py - 2, px + 2, py + 2), fill=ink)
        # Keep annotation glyphs above the fills and point markers.
        for idx, (_, flagged) in enumerate(data):
            px = x(len(data) - 1 - idx)
            if flagged in ("!", "*"):
                d.text(
                    (px, top),
                    flagged,
                    font=font(14),
                    fill=amber,
                    anchor="mt",
                    stroke_width=1,
                    stroke_fill="#091422",
                )
            elif vals[idx] is None:
                d.ellipse((px - 1, base - 1, px + 1, base + 1), fill=muted)
    return img.resize((width * 3 // 4, height * 3 // 4), Image.Resampling.LANCZOS)


def save_png(image, path):
    """Publish a private, complete PNG without following the final path entry."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=Path(path).parent, prefix=".runner-top-", delete=False
        ) as output:
            temporary = Path(output.name)
            image.save(output, "PNG")
        os.replace(temporary, path)
        temporary = None
    except OSError as exc:
        raise OSError(f"Cannot save {path}: {exc.strerror or exc}") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class Graphics:
    def __init__(self):
        self.key = None
        self.payload = ""
        self.ident = os.getpid()

    def prepare(self, history, width, rows, path, top):
        cols = max(20, width - 4)
        self.top = top
        key = (cols, rows, top, tuple(history))
        if key != self.key:
            self.key = key
            img = chart(history, cols, rows)
            if path:
                save_png(img, path)
                return [Text("Charts saved to " + path)]
            buf = io.BytesIO()
            img.save(buf, format="PNG", compress_level=2)
            encoded = base64.b64encode(buf.getvalue()).decode()
            frames = []
            for j in range(0, len(encoded), 4096):
                header = (
                    f"a=T,f=100,i={self.ident},p=1,c={cols},r={rows},C=1,q=2,"
                    if j == 0
                    else "q=2,"
                )
                frames.append(
                    f"\033_G{header}m={int(j + 4096 < len(encoded))};{encoded[j : j + 4096]}\033\\"
                )
            self.payload = "".join(frames)
            self.pending = True
        return [Text("") for _ in range(rows)]

    def show(self):
        if self.payload and self.pending:
            self.pending = False
            sys.stdout.write(f"\0337\033[{self.top};3H" + self.payload + "\0338")
            sys.stdout.flush()

    def clear(self):
        self.key = None
        self.payload = ""
        sys.stdout.write(f"\033_Ga=d,d=I,i={self.ident},q=2;\033\\")
        sys.stdout.flush()


def supports_kitty():
    """Ask the active terminal, including any multiplexer, for direct RGB support."""
    old = termios.tcgetattr(sys.stdin)
    try:
        tty.setcbreak(sys.stdin, termios.TCSANOW)
        sys.stdout.write("\033_Gi=31,s=1,v=1,a=q,t=d,f=24;AAAA\033\\\033[c")
        sys.stdout.flush()
        deadline = time.monotonic() + 0.45
        reply = b""
        while len(reply) < 4096:
            wait = deadline - time.monotonic()
            if wait <= 0 or not select.select([sys.stdin], [], [], wait)[0]:
                break
            chunk = os.read(0, 512)
            if not chunk:
                break
            reply += chunk
            if re.search(rb"\x1b\[\?[0-9;]*c", reply):
                break
        return bool(re.search(rb"\x1b_Gi=31(?:,[^;]*)?;OK\x1b\\", reply))
    finally:
        termios.tcsetattr(sys.stdin, termios.TCSANOW, old)
