"""Register page-sized batches of existing artwork backups for local display only."""
import hashlib
import logging
import re
import threading
import time
from collections import OrderedDict
from urllib.parse import urlsplit

from sqlalchemy import bindparam, text

from local_image_store import find_source, remember_source
from listing.constants import LISTING_PRODUCT_IMAGES_TABLE
from listing.services.image_local_backup import is_bed_host

logger = logging.getLogger(__name__)
_checked = OrderedDict()
_lock = threading.Lock()


def _urls(value):
    if isinstance(value, str):
        if value.startswith(("http://", "https://")):
            yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _urls(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _urls(item)
    elif hasattr(value, "model_dump"):
        yield from _urls(value.model_dump())


def _skus(value):
    if hasattr(value, "model_dump"):
        value = value.model_dump()
    if isinstance(value, dict):
        if value.get("sku"):
            yield str(value["sku"])
        for item in value.values():
            yield from _skus(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _skus(item)


def register_page(engine, payload):
    """One indexed business-DB read per cold page; no DB access from individual image requests."""
    now = time.monotonic()
    wanted = []
    with _lock:
        for url in dict.fromkeys(_urls(payload)):
            if not is_bed_host(urlsplit(url).hostname) or _checked.get(url, 0) > now:
                continue
            wanted.append(url)
            if len(wanted) == 500:
                break
    if not wanted:
        return
    skus = list(dict.fromkeys(_skus(payload)))[:500]
    if not skus:
        return
    try:
        missing = [url for url in wanted if find_source(url, original_only=True) is None]
        if missing:
            statement = text(
                f"SELECT image_url, source_url, image_md5 FROM {LISTING_PRODUCT_IMAGES_TABLE} "
                "WHERE sku IN :skus AND image_url_hash IN :hashes AND source_url IS NOT NULL"
            ).bindparams(bindparam("skus", expanding=True), bindparam("hashes", expanding=True))
            hashes = [hashlib.md5(url.encode()).hexdigest() for url in missing]
            with engine.connect() as connection:
                rows = connection.execute(statement, {"skus": skus, "hashes": hashes}).all()
            requested = set(missing)
            for url, path, md5 in rows:
                
                
                if url in requested and re.fullmatch(r"[0-9a-fA-F]{32}", md5 or ""):
                    remember_source(url, path, md5=md5.lower())
        with _lock:
            for url in wanted:
                _checked[url] = now + 300
                _checked.move_to_end(url)
            while len(_checked) > 5000:
                _checked.popitem(last=False)
    except Exception:
        
        
        logger.debug("listing.local_image_registration_failed", exc_info=True)
