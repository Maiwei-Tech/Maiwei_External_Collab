"""Read-only resolution of registered public images; never fetch or publish bytes."""
from functools import lru_cache
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

import local_image_store as store

MAX_BATCH_BYTES = store.MAX_BYTES
_CAS_RE = re.compile(r"([a-f0-9]{2})/([a-f0-9]{2})/([a-f0-9]{64})\.(jpg|png|webp|gif)")


class ImageDisplayRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    urls: list[Annotated[str, Field(strict=True, min_length=1, max_length=2048)]] = Field(max_length=100)

    @field_validator("urls")
    @classmethod
    def valid_urls(cls, urls):
        for url in urls:
            try:
                parsed = urlsplit(url)
                host = parsed.hostname
                if (parsed.scheme not in {"http", "https"} or not host
                        or parsed.username is not None or parsed.password is not None
                        or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in url)
                        or "\\" in url or parsed.port == 0):
                    raise ValueError()
                try:
                    address = ipaddress.ip_address(host)
                except ValueError:
                    
                    
                    ascii_host = host.encode("idna").decode("ascii").rstrip(".")
                    if (not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?", ascii_host)
                            or "." not in ascii_host or not any(c.isalpha() for c in ascii_host)
                            or ascii_host.lower().endswith((".localhost", ".local", ".internal"))):
                        raise ValueError()
                else:
                    if not address.is_global:
                        raise ValueError()
            except (ValueError, UnicodeError):
                raise ValueError("图片来源必须是有效的公开 HTTP(S) URL") from None
        return urls


class ImageDisplayResponse(BaseModel):
    resolved: dict[str, str]


def _open_under(root, relative):
    """Keep hash shards and the file free of symlink traversal on Linux."""
    if os.name == "posix":
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in relative.parts[:-1]:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                os.close(directory)
                directory = child
            descriptor = os.open(relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        finally:
            os.close(directory)
        return os.fdopen(descriptor, "rb")
    path = root
    for part in relative.parts:
        path = path / part
        if path.is_symlink():
            raise ValueError("image store symlink")
    return path.open("rb")


def _signature(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("image store requires a regular single-link file")
    return (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size)


@lru_cache(maxsize=256)
def _verified_file(root, relative, signature, digest, extension):
    with _open_under(root, relative) as handle:
        if _signature(os.fstat(handle.fileno())) != signature:
            return None
        sha, md5, total = hashlib.sha256(), hashlib.md5(), 0
        while block := handle.read(min(65536, signature[-1] - total + 1)):
            total += len(block)
            if total > signature[-1]:
                return None
            sha.update(block)
            md5.update(block)
        if total != signature[-1] or sha.hexdigest() != digest:
            return None
        handle.seek(0)
        actual_extension, _, _, _ = store._image_info(handle)
        if actual_extension != extension or _signature(os.fstat(handle.fileno())) != signature:
            return None
        return md5.hexdigest()


def resolve_public_images(urls):
    resolved, remaining = {}, MAX_BATCH_BYTES
    root, index_root = store.IMAGE_ROOT.resolve(), store.INDEX_ROOT.resolve()
    for url in dict.fromkeys(urls):
        try:
            key = hashlib.sha256(url.encode("utf-8")).hexdigest()
            with _open_under(index_root, Path("sources") / key[:2] / f"{key}.json") as handle:
                _signature(os.fstat(handle.fileno()))
                raw = handle.read(4097)
            if len(raw) > 4096:
                continue
            value = json.loads(raw)
            if not isinstance(value, dict) or value.get("kind", "original") not in {"original", "remote_snapshot"}:
                continue
            
            
            source = Path(value["path"])
            relative = source.relative_to(root)
            match = _CAS_RE.fullmatch(relative.as_posix())
            if (not source.is_absolute() or not match
                    or match[1] != match[3][:2] or match[2] != match[3][2:4]):
                continue
            with _open_under(root, relative) as handle:
                signature = _signature(os.fstat(handle.fileno()))
            if not 0 < signature[-1] <= min(store.MAX_BYTES, remaining):
                continue
            remaining -= signature[-1]
            actual_md5 = _verified_file(root, relative, signature, match[3], match[4])
            if actual_md5 is None or (value.get("md5") and value["md5"] != actual_md5):
                continue
            resolved[url] = store.URL_PREFIX + relative.as_posix()
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            
            continue
    return {"resolved": resolved}
