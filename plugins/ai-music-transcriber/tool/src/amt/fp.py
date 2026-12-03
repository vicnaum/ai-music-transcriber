"""Content identity of a file (size + SHA-1 of the whole content, streamed), for cache keys."""
import hashlib
from pathlib import Path


def content_id(path):
    p = Path(path)
    h = hashlib.sha1()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return f"{p.stat().st_size}:{h.hexdigest()}"
