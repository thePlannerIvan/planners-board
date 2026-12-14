"""Shared lightweight utilities for planners-board scripts and libraries."""
import base64
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import struct
import sys
import tempfile
from urllib.parse import unquote_to_bytes
import zipfile
from xml.etree import ElementTree as ET

from lib.planners_modules import resolve_module

ALLOWED_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg")


def encode_json(value):
    """Serialize a JSON value deterministically as UTF-8 bytes with trailing newline."""
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def assert_written_artifact(path, fmt):
    """Hard-assert that an output file exists, has size > 0, and has valid magic header / root structure."""
    target = Path(path)
    if not target.is_file():
        raise ValueError(f"Expected {fmt} artifact does not exist on disk: {target}")
    size = target.stat().st_size
    if size <= 0:
        raise ValueError(f"Written {fmt} artifact is empty (0 bytes): {target}")

    kind = str(fmt or "").strip().lower()
    if kind in ("svg", "svg_fragment"):
        raw = target.read_text(encoding="utf-8-sig")
        if not raw.strip() or "\x00" in raw:
            raise ValueError(f"Written {kind} artifact is blank or contains null bytes: {target}")
        try:
            root = ET.fromstring(raw)
        except ET.ParseError as exc:
            raise ValueError(f"Written {kind} artifact is not valid XML ({target}): {exc}") from exc
        local_tag = root.tag.split("}", 1)[-1] if "}" in root.tag else root.tag
        allowed = ("svg",) if kind == "svg" else ("svg", "g")
        if local_tag not in allowed:
            raise ValueError(f"Written {kind} artifact has root <{local_tag}>, expected {allowed}: {target}")
    elif kind == "json":
        raw = target.read_text(encoding="utf-8-sig")
        if not raw.strip():
            raise ValueError(f"Written JSON artifact is whitespace-only: {target}")
        try:
            json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Written JSON artifact is invalid JSON ({target}): {exc}") from exc
    elif kind == "pdf":
        raw = target.read_bytes()
        if raw[:5] != b"%PDF-" or b"%%EOF" not in raw[-4096:]:
            raise ValueError(f"Written PDF artifact lacks valid %PDF- header or %%EOF trailer: {target}")
    elif kind == "pptx":
        with target.open("rb") as fh:
            magic = fh.read(4)
        if magic != b"PK\x03\x04" or not zipfile.is_zipfile(target):
            raise ValueError(f"Written PPTX artifact lacks PK\\x03\\x04 ZIP header or valid archive directory: {target}")
        with zipfile.ZipFile(target, "r") as zf:
            names = set(zf.namelist())
        if "[Content_Types].xml" not in names or "ppt/presentation.xml" not in names:
            raise ValueError(f"Written PPTX archive is missing required OpenXML entries: {target}")
    elif kind == "html":
        raw = target.read_text(encoding="utf-8-sig")
        if (
            not raw.strip()
            or "\x00" in raw
            or not re.search(r"<html[\s>]", raw, re.I)
            or not re.search(r"</body>", raw, re.I)
            or not re.search(r"</html>\s*$", raw, re.I)
        ):
            raise ValueError(f"Written HTML artifact is malformed or missing closing </body></html> tags: {target}")
    elif kind == "png":
        with target.open("rb") as fh:
            magic = fh.read(8)
        if magic != b"\x89PNG\r\n\x1a\n":
            raise ValueError(f"Written PNG artifact lacks valid PNG signature: {target}")
    else:
        raise ValueError(f"Unsupported artifact format for assertion: {fmt}")

    return {"path": str(target.resolve()), "bytes": size}


def atomic_bytes(path, data):
    """Write bytes atomically with file and directory fsync."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=target.parent, prefix="." + target.name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, target)
        dir_fd = os.open(target.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def atomic_copy(source_path, dest_path, *, prefix=None, suffix=""):
    """Copy source_path to dest_path atomically with file and directory fsync."""
    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=prefix or ("." + dest.name + "-"),
        suffix=suffix,
        dir=dest.parent,
    )
    os.close(fd)
    try:
        shutil.copyfile(source_path, tmp_name)
        with open(tmp_name, "rb") as handle:
            os.fsync(handle.fileno())
        os.replace(tmp_name, dest)
        dir_fd = os.open(dest.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def load_json_dict(path, default=None):
    """Load a JSON object file safely, returning default on missing or corrupt files."""
    target = Path(path)
    if not target.is_file():
        return default
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else default
    except (OSError, ValueError):
        return default


def sha256_bytes(data):
    """Return lowercase hexadecimal SHA-256 digest of bytes."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path, *, missing_ok=False):
    """Return lowercase hexadecimal SHA-256 digest of a file (or '' if missing_ok)."""
    target = Path(path)
    if missing_ok and not target.is_file():
        return ""
    return sha256_bytes(target.read_bytes())


def fingerprint_files(base_dir, rel_paths):
    """Compute a deterministic SHA-256 fingerprint across an ordered set of relative source files."""
    root = Path(base_dir)
    payload = {}
    for rel in rel_paths:
        target = root / rel
        payload[rel] = sha256_file(target) if target.is_file() else None
    return sha256_bytes(json.dumps(payload, sort_keys=True).encode("utf-8"))


def decode_data_uri(uri):
    """Decode an RFC 2397 data: URI into (mime_type, raw_bytes), raising ValueError if invalid."""
    text = str(uri or "").strip()
    if not text.lower().startswith("data:") or "," not in text:
        raise ValueError("Malformed data URI")
    header, payload = text[5:].split(",", 1)
    tokens = [part.strip().lower() for part in header.split(";") if part.strip()]
    is_base64 = "base64" in tokens
    mime_type = tokens[0] if (tokens and "/" in tokens[0]) else ""
    if is_base64:
        cleaned = re.sub(r"\s+", "", payload)
        try:
            data = base64.b64decode(cleaned, validate=True)
        except Exception as exc:
            raise ValueError(f"Invalid base64 data URI payload: {exc}") from exc
    else:
        data = unquote_to_bytes(payload)
    if not data:
        raise ValueError("Empty data URI payload")
    return mime_type, data


def image_dimensions(data, suffix=""):
    """Measure pixel width and height for raster images (with EXIF orientation) or SVG."""
    if not data:
        return None, None
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
            if image.getexif().get(274) in {5, 6, 7, 8}:
                width, height = height, width
            if width > 0 and height > 0:
                return int(width), int(height)
    except (ImportError, OSError, ValueError):
        pass

    ext = str(suffix or "").lower()
    try:
        if (ext == ".png" or data[:8] == b"\x89PNG\r\n\x1a\n") and data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
            w, h = struct.unpack(">II", data[16:24])
            return (int(w), int(h)) if (w > 0 and h > 0) else (None, None)
        if (ext == ".gif" or data[:6] in {b"GIF87a", b"GIF89a"}) and data[:6] in {b"GIF87a", b"GIF89a"} and len(data) >= 10:
            w, h = struct.unpack("<HH", data[6:10])
            return (int(w), int(h)) if (w > 0 and h > 0) else (None, None)
        if (ext in {".jpg", ".jpeg"} or data[:2] == b"\xff\xd8") and data[:2] == b"\xff\xd8":
            index = 2
            while index + 9 < len(data):
                if data[index] != 0xFF:
                    index += 1
                    continue
                marker = data[index + 1]
                index += 2
                if marker in {0xD8, 0xD9}:
                    continue
                length = struct.unpack(">H", data[index : index + 2])[0]
                if marker in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}:
                    h, w = struct.unpack(">HH", data[index + 3 : index + 7])
                    return (int(w), int(h)) if (w > 0 and h > 0) else (None, None)
                index += length
    except (IndexError, struct.error, ValueError):
        pass

    if ext == ".svg" or b"<svg" in data[:1024].lower():
        try:
            nested = ET.fromstring(data)
            if nested.tag.split("}")[-1].lower() == "svg":
                raw_w, raw_h = nested.get("width"), nested.get("height")
                if raw_w and raw_h:
                    mw = re.fullmatch(r"\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(?:px)?\s*", str(raw_w))
                    mh = re.fullmatch(r"\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(?:px)?\s*", str(raw_h))
                    if mw and mh:
                        w, h = float(mw.group(1)), float(mh.group(1))
                        if math.isfinite(w) and math.isfinite(h) and w > 0 and h > 0:
                            return (int(w) if w.is_integer() else w), (int(h) if h.is_integer() else h)
                box = [float(x) for x in re.split(r"[ ,]+", (nested.get("viewBox") or "").strip()) if x]
                if len(box) == 4 and all(math.isfinite(x) for x in box) and box[2] > 0 and box[3] > 0:
                    return (int(box[2]) if box[2].is_integer() else box[2]), (int(box[3]) if box[3].is_integer() else box[3])
        except (ET.ParseError, ValueError):
            pass
    return None, None


def node_binary():
    """Locate a working Node.js executable via PATH, planners-review-core, or nvm."""
    found = shutil.which("node")
    if found:
        return found
    try:
        review_core = resolve_module("planners-review-core")
        lib_dir = str(review_core / "scripts" / "lib")
        if lib_dir not in sys.path:
            sys.path.insert(0, lib_dir)
        import review_host  # noqa: E402

        return review_host.node_binary()
    except Exception:
        nvm_dir = Path.home() / ".nvm" / "versions" / "node"
        if nvm_dir.is_dir():
            for candidate in sorted(nvm_dir.glob("*/bin/node"), reverse=True):
                if os.access(candidate, os.X_OK):
                    return str(candidate)
        raise FileNotFoundError("Node.js binary not found on PATH or nvm")
