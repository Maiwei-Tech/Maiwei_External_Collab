"""See the collaboration README for environment and data scope."""
from typing import Any, Dict, Optional


def build_main_db_url(
    cfg: Optional[Dict[str, Any]] = None,
    *,
    charset: bool = True,
) -> str:
    """根据 config['database'] 构造 SQLAlchemy URL。

    Args:
        cfg: 配置 dict(`config['database']` 一段);不传则从全局 config 自动加载
        charset: True 时 MySQL 追加 `?charset=utf8mb4`(seed / migration 脚本要),
                 PG 不需要(连接编码走 client_encoding,默认 utf8);
                 主库初始化时传 False,种子脚本传 True

    Returns:
        `mysql+pymysql://user:pwd@host:port/db[?charset=utf8mb4]` 或
        `postgresql+psycopg2://user:pwd@host:port/db`

    Raises:
        ValueError: 不支持的 driver
    """
    if cfg is None:
        from config import config
        cfg = config["database"]

    driver = (cfg.get("driver") or "mysql").lower()
    user, pwd = cfg["username"], cfg["password"]
    host, port, db = cfg["host"], cfg["port"], cfg["database"]

    if driver in ("postgresql", "postgres", "pg"):
        return f"postgresql+psycopg2://{user}:{pwd}@{host}:{port}/{db}"
    if driver == "mysql":
        suffix = "?charset=utf8mb4" if charset else ""
        return f"mysql+pymysql://{user}:{pwd}@{host}:{port}/{db}{suffix}"
    raise ValueError(
        f"不支持的 database.driver: {driver!r}(只支持 'mysql' / 'postgresql')"
    )


def is_postgresql() -> bool:
    """主库当前 driver 是否 PostgreSQL。

    用法:写跨方言 SQL 时,if is_postgresql() 走 `ON CONFLICT DO NOTHING`,
    else 走 `INSERT IGNORE`。
    """
    from config import config
    driver = (config.get("database", {}).get("driver") or "mysql").lower()
    return driver in ("postgresql", "postgres", "pg")


def get_board_db_config(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """BI 看板(仓库BI / 发货 / 补货)专用库配置 = business_db + board_db 覆盖(host/port)。

    `board_db` 是覆盖层,未配置的字段沿用 `business_db`(账号 / 密码 / 库名)。
    镜像 listing.db.get_listing_db_config 的覆盖语义。
    """
    if cfg is None:
        from config import config as _c
        cfg = _c
    base = dict(cfg.get("business_db") or cfg.get("database", {}))
    override = cfg.get("board_db") or {}
    for key in ("host", "port", "username", "password", "database"):
        value = override.get(key)
        if value not in (None, ""):
            base[key] = value
    return base


def build_board_db_url(*, charset: bool = False) -> str:
    """三看板 MySQL 连接串。charset=True 追加 ?charset=utf8mb4(restock_board 沿用)。"""
    c = get_board_db_config()
    suffix = "?charset=utf8mb4" if charset else ""
    return (
        f"mysql+pymysql://{c['username']}:{c['password']}"
        f"@{c['host']}:{c['port']}/{c['database']}{suffix}"
    )


def build_db_url_from_dict(
    *,
    driver: str = "mysql",
    host: str,
    port: int,
    username: str,
    password: str,
    database: str,
) -> str:
    """根据散字段构造 URL(admin 测试连接端点用,不依赖全局 config)。"""
    return build_main_db_url(
        {
            "driver": driver,
            "host": host,
            "port": port,
            "username": username,
            "password": password,
            "database": database,
        },
        charset=False,
    )
