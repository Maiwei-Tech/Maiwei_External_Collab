"""Product synchronization needs no logistics, phone or warehouse settings."""
from dataclasses import dataclass, field
from ipaddress import IPv4Address
import os
from pathlib import Path


class ProductInfoSettingsError(ValueError):
    pass


@dataclass(frozen=True)
class ClientSettings:
    app_id: str = field(repr=False)
    app_secret: str = field(repr=False)
    proxy: str = field(repr=False)
    expected_egress: str
    limit_directory: str


@dataclass(frozen=True)
class SyncOptions:
    batch_size: int = 100
    max_candidates: int = 100000


def _bounded_integer(value, minimum, maximum):
    if isinstance(value, bool):
        raise ProductInfoSettingsError("产品详情同步参数无效")
    try:
        number = int(value)
    except (ValueError, TypeError, OverflowError):
        raise ProductInfoSettingsError("产品详情同步参数无效") from None
    if str(value).strip() != str(number) or not minimum <= number <= maximum:
        raise ProductInfoSettingsError("产品详情同步参数无效")
    return number


def load_options(portal_config):
    section = (portal_config or {}).get("erp_product_info") or {}
    if not isinstance(section, dict):
        raise ProductInfoSettingsError("产品详情同步配置无效")
    return SyncOptions(
        batch_size=_bounded_integer(section.get("batch_size", 100), 1, 100),
        max_candidates=_bounded_integer(section.get("max_candidates", 100000), 1, 100000),
    )


def load_client_settings(env=None, *, portal_config=None):
    if os.name != "posix":
        raise ProductInfoSettingsError("产品详情同步仅支持 Linux")
    env = os.environ if env is None else env
    section = (portal_config or {}).get("erp_product_info") or {}
    if not isinstance(section, dict):
        raise ProductInfoSettingsError("产品详情同步配置无效")
    
    from stock_check.settings import SettingsError, _lingxing_credentials

    try:
        app_id, app_secret = _lingxing_credentials(env, portal_config)
    except SettingsError:
        raise ProductInfoSettingsError("缺少网站现有领星完整应用配置") from None
    proxy = str(env.get("LINGXING_SOCKS_PROXY") or section.get("socks_proxy")
                or "socks5h://127.0.0.1:1080").strip()
    if not proxy.startswith(("socks5h://", "socks5://")):
        raise ProductInfoSettingsError("产品详情同步必须使用现有 SOCKS 出口")
    egress = str(env.get("STOCK_QUERY_EXPECTED_EGRESS") or section.get("expected_egress")
                 or "192.0.2.1").strip()
    try:
        IPv4Address(egress)
    except ValueError:
        raise ProductInfoSettingsError("产品详情同步出口配置无效") from None
    directory = Path(str(env.get("STOCK_LINGXING_LIMIT_DIR")
                         or section.get("lingxing_limit_dir") or "/run/portal-stock-limits").strip())
    if not directory.is_absolute() or directory.is_symlink():
        raise ProductInfoSettingsError("产品详情同步限流目录须为绝对路径且不可链接")
    try:
        valid = (directory.is_dir() and os.access(directory, os.R_OK | os.W_OK | os.X_OK)
                 and directory.stat().st_mode & 0o2000 and not directory.stat().st_mode & 0o007)
    except OSError:
        valid = False
    if not valid:
        raise ProductInfoSettingsError("产品详情同步需要可读写的 Linux 私有 setgid 限流目录")
    return ClientSettings(app_id, app_secret, proxy, egress, str(directory))


def build_client(portal_config):
    from stock_check.core.stock_lingxing import Lingxing

    settings = load_client_settings(portal_config=portal_config)
    return Lingxing(settings.app_id, settings.app_secret, settings.proxy,
                    settings.expected_egress, limit_directory=settings.limit_directory)
