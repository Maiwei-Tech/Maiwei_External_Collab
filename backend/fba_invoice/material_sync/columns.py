from ..online_source import _columns, _header
from .merge import SyncError


def columns(headers):
    result = _columns(headers)
    hits = [n for n, text in enumerate(headers) if _header(text) == _header("中文名称（领星）")]
    if len(hits) > 1:
        raise SyncError("领星中文名称列重复")
    if hits:
        result["erp_name"] = hits[0]
    return result
