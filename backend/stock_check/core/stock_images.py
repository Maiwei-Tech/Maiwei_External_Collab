"""同步商品图地址的纯校验，不下载图片、连接数据库或调用领星。"""
from urllib.parse import urlsplit


def display_image_url(value):
    """仅接受无凭据的绝对 HTTP(S) 地址，保持原始查询串和图片版本信息。"""
    if (not isinstance(value, str) or "\\" in value
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        return None
    url = value.strip()
    try:
        parsed = urlsplit(url)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname
                or any(char.isspace() for char in parsed.netloc)
                or parsed.username is not None or parsed.password is not None):
            return None
        parsed.port  
    except ValueError:
        return None
    return url
