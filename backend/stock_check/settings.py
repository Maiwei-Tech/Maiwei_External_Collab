"""网站库存模块的私有配置；复用显式传入的网站配置与 Web 环境，不读取审批配置。"""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re


class SettingsError(ValueError):
    pass


RULE_KEYS = {"ph_prefix", "ph_wid", "other_wid", "shipper_wids", "warehouse_names", "detail", "soffice"}


def _required(env, name):
    value = str(env.get(name) or "").strip()
    if not value or value.startswith("REPLACE_ME"):
        raise SettingsError("缺少私有配置 " + name)
    return value


def _path(env, name):
    path = Path(_required(env, name))
    if not path.is_absolute():
        raise SettingsError(name + " 必须是绝对路径")
    return path.resolve()


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and "\ufffd" not in value and "?" not in value


def _optional(source, name):
    value = str(source.get(name) or "").strip()
    return value if value and not value.startswith("REPLACE_ME") else ""


def _lingxing_credentials(env, portal_config):
    groups = ((env, "LINGXING_APP_ID", "LINGXING_APP_SECRET"),
              (env, "LX_APP_ID", "LX_APP_SECRET"),
              ((portal_config or {}).get("lingxing_openapi") or {}, "app_id", "app_secret"))
    for source, id_key, secret_key in groups:
        app_id, app_secret = _optional(source, id_key), _optional(source, secret_key)
        if bool(app_id) != bool(app_secret):
            raise SettingsError("领星 AppID 与 AppSecret 须在同一配置来源成对提供")
        if app_id:
            return app_id, app_secret
    raise SettingsError("缺少网站现有领星应用配置")


def _purchase_config(env, portal_config):
    fields = {"host": "HOST", "port": "PORT", "database": "DATABASE", "username": "USER", "password": "PASSWORD"}
    names = {key: "STOCK_QUERY_PURCHASE_" + suffix for key, suffix in fields.items()}
    if any(str(env.get(name) or "").strip() for name in names.values()):
        if not all(_optional(env, name) for name in names.values()):
            raise SettingsError("库存采购连接覆盖须完整提供 HOST/PORT/DATABASE/USER/PASSWORD")
        values = {key: _required(env, name) for key, name in names.items()}
    else:
        from db_url import get_board_db_config
        
        website = {key: (portal_config or {}).get(key) or {} for key in ("business_db", "board_db")}
        values = get_board_db_config(website)
        if not all(_optional(values, key) for key in fields):
            raise SettingsError("缺少网站 business_db/board_db 的完整采购连接配置")
    try:
        port = int(values["port"])
        if not 0 < port < 65536:
            raise ValueError()
    except (TypeError, ValueError):
        raise SettingsError("库存采购数据源端口无效") from None
    return {"purchase_host": str(values["host"]).strip(), "purchase_port": port,
            "purchase_database": str(values["database"]).strip(),
            "purchase_user": str(values["username"]).strip(), "purchase_password": str(values["password"])}


def load_config(env=None, *, portal_config=None):
    """环境可显式覆盖；网站配置由调用方传入，不导入全局 config。"""
    if os.name != "posix":
        raise SettingsError("网站库存模块仅支持 Linux")
    env = os.environ if env is None else env
    rules_path = _path(env, "STOCK_QUERY_RULES_FILE")
    try:
        cfg = json.loads(rules_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, ValueError):
        raise SettingsError("库存仓库规则文件无法读取为 UTF-8 JSON") from None
    if not isinstance(cfg, dict) or set(cfg) != RULE_KEYS:
        raise SettingsError("库存仓库规则字段不完整或包含未知字段")
    names, special = cfg["warehouse_names"], cfg["shipper_wids"]
    valid_wid = lambda value: isinstance(value, str) and value.isdigit() and int(value) > 0
    if (not isinstance(names, dict) or not names or not isinstance(special, dict)
            or not all(valid_wid(wid) and _text(name) for wid, name in names.items())
            or not all(_text(name) and valid_wid(wid) and wid in names for name, wid in special.items())
            or not _text(cfg["ph_prefix"]) or not valid_wid(cfg["ph_wid"])
            or not valid_wid(cfg["other_wid"]) or cfg["ph_wid"] not in names or cfg["other_wid"] not in names
            or cfg["detail"] not in ("short", "all", "none") or not _text(cfg["soffice"])):
        raise SettingsError("库存仓库规则无效；请核对 UTF-8 中文、仓库编号和明细方式")
    token = _required(env, "STOCK_ENGINE_TOKEN")
    phone = _required(env, "STOCK_QUERY_TRACE_PHONE")
    fingerprint = _required(env, "STOCK_QUERY_TRACE_PHONE_FINGERPRINT").lower()
    if not phone.isascii() or not phone.isdigit() or len(phone) not in (4, 11):
        raise SettingsError("库存物流手机号须为现有尾号或完整号码")
    actual = hmac.new(token.encode("utf-8"), phone.encode("utf-8"), hashlib.sha256).hexdigest()[:16]
    if not re.fullmatch(r"[0-9a-f]{16}", fingerprint) or not hmac.compare_digest(actual, fingerprint):
        raise SettingsError("物流手机号指纹与迁移前记录不一致")
    data_dir = _path(env, "STOCK_QUERY_DATA_DIR")
    limit_dir = _path(env, "STOCK_LINGXING_LIMIT_DIR")
    if data_dir.is_relative_to(Path("/service/feishu_app1").resolve()):
        raise SettingsError("网站缓存必须使用独立目录")
    if not data_dir.is_dir() or not os.access(data_dir, os.W_OK | os.X_OK):
        raise SettingsError("网站物流缓存目录不存在或不可写")
    if data_dir.stat().st_uid != os.geteuid() or data_dir.stat().st_mode & 0o077:
        raise SettingsError("网站物流缓存目录须归运行用户所有且权限为 0700")
    if (data_dir / "trace.sqlite3").is_symlink():
        raise SettingsError("网站物流缓存不可链接到其他数据库")
    if not limit_dir.is_dir() or not os.access(limit_dir, os.R_OK | os.W_OK | os.X_OK):
        raise SettingsError("共用领星限流目录不存在或不可读写")
    if not limit_dir.stat().st_mode & 0o2000 or limit_dir.stat().st_mode & 0o007:
        raise SettingsError("领星限流目录须为 Linux 私有 setgid 目录")
    app_id, app_secret = _lingxing_credentials(env, portal_config)
    apispace_token = _optional(env, "PURCHASE_EXPRESS_APISPACE_TOKEN") or _optional(env, "APISPACE_TOKEN")
    if not apispace_token:
        raise SettingsError("缺少网站现有采购物流 APISPACE Token")
    cfg.update(trace_phone=phone, data_dir=str(data_dir), cache_path=str(data_dir / "trace.sqlite3"),
               lingxing_app_id=app_id, lingxing_app_secret=app_secret,
               socks_proxy=_required(env, "LINGXING_SOCKS_PROXY"),
               expected_egress=_required(env, "STOCK_QUERY_EXPECTED_EGRESS"), apispace_token=apispace_token)
    cfg.update(_purchase_config(env, portal_config))
    if not cfg["socks_proxy"].startswith(("socks5h://", "socks5://")):
        raise SettingsError("库存领星查询必须使用现有 SOCKS 出口")
    mapping_path = str(env.get("STOCK_QUERY_CARRIER_MAP") or "").strip()
    cfg["carrier_map"] = str(_path(env, "STOCK_QUERY_CARRIER_MAP")) if mapping_path else ""
    if cfg["carrier_map"] and not Path(cfg["carrier_map"]).is_file():
        raise SettingsError("已指定的物流别名文件不存在")
    return cfg
