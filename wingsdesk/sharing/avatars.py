"""Validate canvas-generated 128px RGB/RGBA PNGs. Discard ancillary metadata."""
from hashlib import sha256
import struct
import zlib

from fastapi import HTTPException, Response


def clean_png(data):
    def invalid():
        raise HTTPException(422, "Choose a 128 × 128 PNG up to 64 KB")

    if len(data) > 65536 or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        invalid()
    output = bytearray(data[:8])
    compressed = bytearray()
    offset, stride = 8, 0
    while offset + 12 <= len(data):
        length, tag = struct.unpack_from(">I4s", data, offset)
        end = offset + 12 + length
        if end > len(data):
            invalid()
        body = data[offset+8:end-4]
        if zlib.crc32(tag + body) != int.from_bytes(data[end-4:end], "big"):
            invalid()
        if tag == b"IHDR":
            if offset != 8 or len(body) != 13:
                invalid()
            width, height, depth, mode, compression, filtering, interlace = struct.unpack(">IIBBBBB", body)
            if (width, height, depth, compression, filtering, interlace) != (128, 128, 8, 0, 0, 0) or mode not in (2, 6):
                invalid()
            stride = 1 + 128 * (4 if mode == 6 else 3)
        elif tag == b"IDAT":
            compressed.extend(body)
        elif tag == b"IEND":
            if length or end != len(data) or not stride:
                invalid()
            decoder = zlib.decompressobj()
            try:
                pixels = decoder.decompress(compressed, 128 * stride + 1)
            except zlib.error:
                invalid()
            if not decoder.eof or decoder.unused_data or len(pixels) != 128 * stride or max(pixels[::stride]) > 4:
                invalid()
            return bytes(output) + data[offset:end]
        elif not tag[0] & 32:
            invalid()
        else:
            offset = end
            continue
        output.extend(data[offset:end])
        offset = end
    invalid()


def revision(image):
    return sha256(image).hexdigest()[:16] if image else None


def picture(image):
    if not image:
        raise HTTPException(404, "No picture")
    return Response(image, media_type="image/png", headers={
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
