"""Read a complete UTF-8 character or terminal control sequence."""

import os
import select


def read_key():
    data = os.read(0, 1)
    if not data:
        return None
    if data == b"\x1b":
        if not select.select([0], [], [], 0.05)[0]:
            return "\x1b"
        data += os.read(0, 1)
        if data[1:] not in (b"[", b"O"):
            return ""
        while len(data) < 32 and select.select([0], [], [], 0.05)[0]:
            byte = os.read(0, 1)
            if not byte:
                break
            data += byte
            if 64 <= byte[0] <= 126:
                break
        return data.decode("ascii", "ignore").replace("\x1bO", "\x1b[")
    if data[0] >= 192:
        for _ in range(1 + (data[0] >= 224) + (data[0] >= 240)):
            if select.select([0], [], [], 0.05)[0]:
                data += os.read(0, 1)
    return data.decode("utf-8", "replace")
