"""Turns a photo file in place.

Where the format allows it only the orientation tag changes: no quality is lost, and
metadata and animations stay. That is JPEG, PNG, WebP, TIFF, and AVIF and HEIC files that
have a rotation already. Other AVIF files and BMP are encoded again.
"""

import struct
import zlib

from gi.repository import GdkPixbuf, Gio

from .image_view import PIXBUF_TURNS

ORIENTATION = 0x0112
CLOCKWISE = {1: 6, 6: 3, 3: 8, 8: 1, 2: 7, 7: 4, 4: 5, 5: 2}  # orientation -> a quarter turn on
EXIF = b"Exif\0\0"
PNG = b"\x89PNG\r\n\x1a\n"
EMPTY_EXIF = b"MM\0*" + struct.pack(">IH", 8, 0) + bytes(4)  # a directory without entries


class CannotRotate(Exception):
    """The file cannot be turned without damaging it. The message is for the user."""


def rotate_file(file, turns):
    """Turn the photo by clockwise quarter turns. Safe to call from a thread."""
    _ok, data, etag = file.load_contents(None)
    try:
        rotated = _rotated(data, turns)
    except (struct.error, IndexError):
        raise CannotRotate("the file is damaged") from None
    # Fails if another app changed the file since it was read. Written in full before it
    # replaces the original.
    file.replace_contents(rotated, etag, False, Gio.FileCreateFlags.NONE, None)


def _rotated(data, turns):
    if data[:2] == b"\xff\xd8":
        return rotated_jpeg(data, turns)
    if data[:8] == PNG:
        return _rotated_png(data, turns)
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return _rotated_webp(data, turns)
    if data[:4] in (b"II*\0", b"MM\0*"):
        return _rotated_exif(data, turns)  # EXIF is a small TIFF file
    if data[4:8] == b"ftyp":
        rotated = _rotated_heif(data, turns)
        if rotated:
            return rotated
    return _reencoded(data, turns)


# --- JPEG

def rotated_jpeg(data, turns):
    insert_at = pos = 2
    while data[pos] == 0xFF and data[pos + 1] not in (0xDA, 0xD9):
        if data[pos + 1] == 0xFF:  # padding
            pos += 1
            continue
        end = pos + 2 + struct.unpack_from(">H", data, pos + 2)[0]
        if data[pos + 1] == 0xE1 and data[pos + 4:pos + 10] == EXIF:
            tiff = _rotated_exif(data[pos + 10:end], turns)
            return data[:pos] + _exif_segment(tiff) + data[end:]
        if data[pos + 1] == 0xE0 and pos == 2:
            insert_at = end  # JFIF wants to be first
        pos = end
    return (data[:insert_at] + _exif_segment(_rotated_exif(EMPTY_EXIF, turns))
            + data[insert_at:])


def _exif_segment(tiff):
    length = 2 + len(EXIF) + len(tiff)
    if length > 0xFFFF:
        raise CannotRotate("its metadata is too large")
    return b"\xff\xe1" + struct.pack(">H", length) + EXIF + tiff


def _directory(tiff):
    """Byte order, and where the entries of the first directory start and end."""
    order = {b"II*\0": "<", b"MM\0*": ">"}.get(tiff[:4])
    if order is None:
        raise CannotRotate("its metadata is damaged")
    start = struct.unpack_from(order + "I", tiff, 4)[0]
    count = struct.unpack_from(order + "H", tiff, start)[0]
    end = start + 2 + 12 * count
    if end + 4 > len(tiff):
        raise CannotRotate("its metadata is damaged")
    return order, start + 2, end


def _rotated_exif(tiff, turns):
    order, start, end = _directory(tiff)
    entries = [tiff[at:at + 12] for at in range(start, end, 12)]
    for index, entry in enumerate(entries):
        if struct.unpack_from(order + "H", entry)[0] == ORIENTATION:
            at = start + 12 * index
            return tiff[:at] + _orientation_entry(
                order, struct.unpack_from(order + "H", entry, 8)[0], turns) + tiff[at + 12:]
    # No tag yet. Offsets count from the start, so a longer copy of the directory goes to the end.
    entries.append(_orientation_entry(order, 1, turns))
    entries.sort(key=lambda entry: struct.unpack_from(order + "H", entry)[0])
    tiff += bytes(len(tiff) % 2)
    return (tiff[:4] + struct.pack(order + "I", len(tiff)) + tiff[8:]
            + struct.pack(order + "H", len(entries)) + b"".join(entries) + tiff[end:end + 4])


def _orientation_entry(order, orientation, turns):
    if orientation not in CLOCKWISE:
        orientation = 1
    for _ in range(turns % 4):
        orientation = CLOCKWISE[orientation]
    return struct.pack(order + "HHIHH", ORIENTATION, 3, 1, orientation, 0)


# --- PNG and WebP: a chunk with EXIF

def _rotated_png(data, turns):
    pos = insert_at = 8
    end = None
    tiff = EMPTY_EXIF
    while pos < len(data):
        length, kind = struct.unpack_from(">I4s", data, pos)
        after = pos + 12 + length
        if kind == b"IHDR":
            insert_at = end = after
        elif kind == b"eXIf":
            insert_at, end, tiff = pos, after, data[pos + 8:pos + 8 + length]
            break
        pos = after
    if end is None:
        raise CannotRotate("the file is damaged")
    body = b"eXIf" + _rotated_exif(tiff, turns)
    chunk = struct.pack(">I", len(body) - 4) + body + struct.pack(">I", zlib.crc32(body))
    return data[:insert_at] + chunk + data[end:]


def _rotated_webp(data, turns):
    chunks = []
    pos, end = 12, 8 + struct.unpack_from("<I", data, 4)[0]
    while pos + 8 <= min(end, len(data)):
        kind, length = struct.unpack_from("<4sI", data, pos)
        chunks.append((kind, data[pos + 8:pos + 8 + length]))
        pos += 8 + length + length % 2
    kinds = [kind for kind, _body in chunks]
    if b"VP8X" not in kinds:
        chunks.insert(0, (b"VP8X", _webp_header(*chunks[0])))
    else:
        chunks.insert(0, chunks.pop(kinds.index(b"VP8X")))
    header = chunks[0][1]
    chunks[0] = (b"VP8X", bytes([header[0] | 0x08]) + header[1:])  # "has EXIF"
    tiff = next((body for kind, body in chunks if kind == b"EXIF"), EMPTY_EXIF)
    tiff = _rotated_exif(tiff.removeprefix(EXIF), turns)
    chunks = [chunk for chunk in chunks if chunk[0] != b"EXIF"]
    at = next((i for i, chunk in enumerate(chunks) if chunk[0] == b"XMP "), len(chunks))
    chunks.insert(at, (b"EXIF", tiff))
    body = b"WEBP" + b"".join(
        kind + struct.pack("<I", len(body)) + body + bytes(len(body) % 2) for kind, body in chunks)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def _webp_header(kind, body):
    """The extended header that a simple WebP file does without."""
    if kind == b"VP8L":
        bits = struct.unpack_from("<I", body, 1)[0]
        width, height, alpha = bits & 0x3FFF, bits >> 14 & 0x3FFF, bits >> 28 & 1  # sizes less 1
    elif kind == b"VP8 ":
        width, height = (size & 0x3FFF for size in struct.unpack_from("<HH", body, 6))
        width, height, alpha = width - 1, height - 1, 0
    else:
        raise CannotRotate("the file is damaged")
    return (bytes([alpha << 4, 0, 0, 0])
            + width.to_bytes(3, "little") + height.to_bytes(3, "little"))


# --- AVIF and HEIC

def _boxes(data, start, end):
    """Yields kind, start and end of the content."""
    while start + 8 <= end:
        size, kind = struct.unpack_from(">I4s", data, start)
        content = start + 8
        if size == 1:
            size = struct.unpack_from(">Q", data, content)[0]
            content += 8
        stop = start + size if size else end
        if stop < content or stop > end:
            raise CannotRotate("the file is damaged")
        yield kind, content, stop
        start = stop


def _rotated_heif(data, turns):
    """Changes the rotation the file has. None if it has none, or mirrors the image too."""
    ranges = [(0, len(data))]
    for wanted, skip in ((b"meta", 4), (b"iprp", 0), (b"ipco", 0)):
        ranges = [(start + skip, end) for outer in ranges
                  for kind, start, end in _boxes(data, *outer) if kind == wanted]
    boxes = [box for outer in ranges for box in _boxes(data, *outer)]
    rotations = [start for kind, start, _end in boxes if kind == b"irot"]
    if len(rotations) != 1 or any(kind == b"imir" for kind, _start, _end in boxes):
        return None
    at = rotations[0]
    angle = (data[at] - turns) % 4  # counted counterclockwise
    return data[:at] + bytes([data[at] & 0xFC | angle]) + data[at + 1:]


# --- formats without a tag

def _reencoded(data, turns):
    loader = GdkPixbuf.PixbufLoader()
    try:
        loader.write(data)
    finally:
        loader.close()
    kind = loader.get_format().get_name()
    if kind not in ("avif", "bmp"):
        raise CannotRotate(f"{kind.upper()} files cannot be changed")
    if not loader.get_animation().is_static_image():
        raise CannotRotate("it is an animation")
    options = {"quality": "100"} if kind == "avif" else {}
    pixbuf = loader.get_pixbuf().apply_embedded_orientation()
    _ok, rotated = pixbuf.rotate_simple(PIXBUF_TURNS[turns % 4]).save_to_bufferv(
        kind, list(options), list(options.values()))
    return rotated
