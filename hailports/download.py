"""Verified downloads for setup. Writes a .part file, then renames it."""

from __future__ import annotations

import errno
import hashlib
import json
import urllib.error
import urllib.request
from pathlib import Path

CHUNK = 64 * 1024


def _disk_full(exc: OSError) -> bool:
    if getattr(exc, "errno", None) in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)):
        return True
    text = str(exc).lower()
    return "no space" in text or "disk full" in text or "not enough space" in text


def _write_chunk(handle, chunk: bytes) -> None:
    try:
        handle.write(chunk)
    except OSError as exc:
        if _disk_full(exc):
            raise RuntimeError("The disk is full. The partial download was kept.") from exc
        raise


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(CHUNK)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _header(resp, name: str) -> str:
    headers = getattr(resp, "headers", None) or {}
    if hasattr(headers, "get"):
        return str(headers.get(name) or headers.get(name.lower()) or "")
    return ""


def _total_size(resp, start: int, fallback: int) -> int:
    content_range = _header(resp, "Content-Range")
    if "/" in content_range:
        total = content_range.rsplit("/", 1)[-1]
        if total.isdigit():
            return int(total)
    length = _header(resp, "Content-Length")
    if length.isdigit():
        return start + int(length) if start and int(getattr(resp, "status", 200) or 200) == 206 else int(length)
    return int(fallback or 0)


def _meta_path(path: Path) -> Path:
    return Path(path).with_name(Path(path).name + ".meta")


def _read_meta(path: Path) -> dict:
    marker = _meta_path(path)
    if not marker.is_file():
        return {}
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_meta(path: Path, url: str, size: int, sha256: str) -> None:
    _meta_path(path).write_text(
        json.dumps({"url": url, "size": int(size or 0), "sha256": (sha256 or "").lower()}) + "\n",
        encoding="utf-8",
    )


def _identity_matches(path: Path, url: str, size: int, sha256: str) -> bool:
    meta = _read_meta(path)
    if not meta:
        return False
    if str(meta.get("url") or "") != url:
        return False
    if size and int(meta.get("size") or 0) != int(size):
        return False
    if sha256 and str(meta.get("sha256") or "").lower() != sha256.lower():
        return False
    return True


def _sidecar_ok(path: Path) -> bool:
    path = Path(path)
    marker = path.with_name(path.name + ".sha256")
    if not path.is_file() or not marker.is_file():
        return False
    want = marker.read_text(encoding="utf-8").strip().split()[0]
    return bool(want) and sha256_file(path) == want


def file_ok(path: Path, expected_size: int = 0, expected_sha256: str = "") -> bool:
    path = Path(path)
    if not path.is_file() or path.stat().st_size <= 0:
        return False
    if expected_size and path.stat().st_size != expected_size:
        return False
    if expected_sha256 and sha256_file(path) != expected_sha256.lower():
        return False
    if not expected_size and not expected_sha256:
        return _sidecar_ok(path)
    return True


def _finish_part(part: Path, dest: Path, url: str, size: int, sha: str) -> Path:
    if size and part.stat().st_size != size:
        raise RuntimeError("download size did not match the expected size")
    if sha and sha256_file(part) != sha:
        part.unlink(missing_ok=True)
        _meta_path(part).unlink(missing_ok=True)
        raise RuntimeError("download checksum did not match")
    part.replace(dest)
    _meta_path(part).unlink(missing_ok=True)
    digest = sha or sha256_file(dest)
    dest.with_name(dest.name + ".sha256").write_text(digest + "\n", encoding="utf-8")
    _write_meta(dest, url, size or dest.stat().st_size, digest)
    return dest


def _restart_part(part: Path) -> None:
    part.unlink(missing_ok=True)
    _meta_path(part).unlink(missing_ok=True)


def verified_download(url: str, dest: Path, expected_sha256: str = "", expected_size: int = 0, opener=None, progress=None) -> Path:
    """Download url to dest. A finished dest is never appended to."""
    if not (url.startswith("https://") or url.startswith("http://127.0.0.1/") or url.startswith("http://127.0.0.1:")):
        raise RuntimeError("download URL must be https, or a loopback test address")
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    sha = (expected_sha256 or "").lower()
    size = int(expected_size or 0)
    if dest.is_file() and _identity_matches(dest, url, size, sha) and file_ok(dest, size, sha):
        return dest
    part = dest.with_name(dest.name + ".part")
    if part.is_file() and not _identity_matches(part, url, size, sha):
        _restart_part(part)
    start = part.stat().st_size if part.is_file() else 0
    _write_meta(part, url, size, sha)
    open_url = opener or urllib.request.urlopen
    headers = {"Range": f"bytes={start}-"} if start else {}
    request = urllib.request.Request(url, headers=headers)
    try:
        resp = open_url(request, timeout=30)
    except urllib.error.HTTPError as exc:
        if exc.code != 416:
            raise
        return _recover_complete_part(url, dest, part, size, sha, exc, open_url, progress)
    with resp:
        status = int(getattr(resp, "status", 200) or 200)
        if status == 416:
            return _recover_complete_part(url, dest, part, size, sha, resp, open_url, progress)
        if start and status != 206:
            start = 0
            part.unlink(missing_ok=True)
            _write_meta(part, url, size, sha)
        content_range = _header(resp, "Content-Range")
        if start and status == 206 and not content_range.startswith(f"bytes {start}-"):
            raise RuntimeError("download resume range did not match the partial file")
        total = _total_size(resp, start, size)
        mode = "ab" if start else "wb"
        written = start
        with part.open(mode) as handle:
            while True:
                chunk = resp.read(CHUNK)
                if not chunk:
                    break
                _write_chunk(handle, chunk)
                written += len(chunk)
                if progress and total:
                    progress(min(1.0, written / total))
    if total and part.stat().st_size != total:
        raise RuntimeError("download size did not match the expected size")
    finished = _finish_part(part, dest, url, size or total, sha)
    if progress:
        progress(1.0)
    return finished


def _recover_complete_part(url, dest, part, size, sha, resp, open_url, progress) -> Path:
    total = size
    content_range = _header(resp, "Content-Range")
    if "/" in content_range:
        tail = content_range.rsplit("/", 1)[-1]
        if tail.isdigit():
            total = int(tail)
    if part.is_file() and total and part.stat().st_size == total and (not sha or sha256_file(part) == sha):
        finished = _finish_part(part, dest, url, total, sha)
        if progress:
            progress(1.0)
        return finished
    _restart_part(part)
    request = urllib.request.Request(url)
    with open_url(request, timeout=30) as fresh:
        with part.open("wb") as handle:
            while True:
                chunk = fresh.read(CHUNK)
                if not chunk:
                    break
                _write_chunk(handle, chunk)
        restarted_total = _total_size(fresh, 0, size)
    if restarted_total and part.stat().st_size != restarted_total:
        raise RuntimeError("download size did not match the expected size")
    finished = _finish_part(part, dest, url, size or restarted_total, sha)
    if progress:
        progress(1.0)
    return finished
